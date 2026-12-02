"""Strictly read-only SQLite query layer (file:<db_path>?mode=ro + PRAGMA query_only=ON)."""

from __future__ import annotations

import json
import logging
import math
import sqlite3
import threading
import time
from pathlib import Path
from typing import cast
from urllib.parse import quote

import msgspec

MAX_LEADERBOARD_LIMIT: int = 100
MAX_HISTORY_PAGE_SIZE: int = 100
MAX_AUDIT_LIMIT: int = 200

logger = logging.getLogger(__name__)


def _as_int(val: object, default: int = 0) -> int:
    if isinstance(val, bool):
        return int(val)
    if isinstance(val, int):
        return val
    if isinstance(val, float):
        return int(val) if math.isfinite(val) else default
    if isinstance(val, str):
        try:
            return int(val)
        except ValueError:
            return default
    return default


class ReadOnlyPortalDB:
    """Queries game SQLite WAL database strictly in read-only URI mode."""

    def __init__(self, db_path: Path, *, backup_status_path: Path | None = None) -> None:
        self._db_path = db_path
        self._backup_status_path = backup_status_path
        self._lb_lock = threading.Lock()
        self._lb_snapshot: tuple[float, dict[str, object]] | None = None

    def connect_ro(self) -> sqlite3.Connection | None:
        if not self._db_path.is_file():
            return None
        encoded_path = quote(self._db_path.resolve().as_posix(), safe="/:")
        uri = f"file:{encoded_path}?mode=ro"
        conn: sqlite3.Connection | None = None
        try:
            conn = sqlite3.connect(uri, uri=True, timeout=2.0)
            conn.execute("PRAGMA query_only = ON;")
            conn.execute("PRAGMA busy_timeout = 2000;")
            return conn
        except sqlite3.Error as exc:
            logger.warning("Failed to open read-only SQLite DB %s: %s", self._db_path, exc)
            if conn is not None:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
            return None

    def _read_events(
        self, event_type: str, *, limit: int | None = None
    ) -> list[tuple[int, int, dict[str, object]]]:
        conn = self.connect_ro()
        if conn is None:
            return []
        try:
            if limit is not None:
                rows = conn.execute(
                    "SELECT seq, ts_ms, payload FROM append_events "
                    "WHERE event_type = ? ORDER BY seq DESC LIMIT ?",
                    (event_type, max(0, limit)),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT seq, ts_ms, payload FROM append_events "
                    "WHERE event_type = ? ORDER BY seq DESC",
                    (event_type,),
                ).fetchall()
        except sqlite3.Error as exc:
            logger.warning("Failed to query append_events (%s): %s", event_type, exc)
            return []
        finally:
            conn.close()

        out: list[tuple[int, int, dict[str, object]]] = []
        for seq, ts_ms, payload in rows:
            try:
                decoded: object = msgspec.msgpack.decode(bytes(payload))
            except msgspec.DecodeError as exc:
                logger.warning("Skipping corrupt %s event payload seq=%s: %s", event_type, seq, exc)
                continue
            if isinstance(decoded, dict):
                raw_map = cast(dict[object, object], decoded)
                out.append((int(seq), int(ts_ms), {str(k): v for k, v in raw_map.items()}))
        return out

    def _count_events(self, event_type: str) -> int:
        conn = self.connect_ro()
        if conn is None:
            return 0
        try:
            row = conn.execute(
                "SELECT COUNT(*) FROM append_events WHERE event_type = ?",
                (event_type,),
            ).fetchone()
            return int(row[0]) if row is not None else 0
        except sqlite3.Error as exc:
            logger.warning("Failed to count append_events (%s): %s", event_type, exc)
            return 0
        finally:
            conn.close()

    def _slice_leaderboard_snapshot(
        self, snapshot: dict[str, object], capped: int
    ) -> dict[str, object]:
        longevity = cast(list[dict[str, object]], snapshot["longevity"])
        evergreen = cast(list[dict[str, object]], snapshot["evergreen"])
        bonds = cast(list[dict[str, object]], snapshot["bonds"])
        summary = cast(dict[str, object], snapshot["summary"])
        return {
            "longevity": longevity[:capped],
            "evergreen": evergreen[:capped],
            "bonds": bonds[:capped],
            "summary": dict(summary),
        }

    def get_leaderboards(self, *, limit: int = 20, cache_ttl_sec: float = 5.0) -> dict[str, object]:
        capped = max(1, min(limit, MAX_LEADERBOARD_LIMIT))
        now_m = time.monotonic()
        with self._lb_lock:
            if (
                cache_ttl_sec > 0.0
                and self._lb_snapshot is not None
                and (now_m - self._lb_snapshot[0]) < cache_ttl_sec
            ):
                return self._slice_leaderboard_snapshot(self._lb_snapshot[1], capped)

        life_rows = self._read_events("life_history")
        rel_rows = self._read_events("relation_history")

        soul_life: dict[str, dict[str, object]] = {}
        for _seq, _ts_ms, rec in life_rows:
            soul_id = rec.get("soul_id")
            if not isinstance(soul_id, str) or not soul_id.strip():
                continue
            soul_key = soul_id.strip().lower()
            age = _as_int(rec.get("age_years"))
            is_eve = bool(rec.get("is_eve", False))
            char_name = str(rec.get("character_name", ""))
            ts_val = _as_int(rec.get("ts_ms"))
            eve_id = _as_int(rec.get("lineage_eve_id"))
            agg = soul_life.get(soul_key)
            if agg is None:
                soul_life[soul_key] = {
                    "soulId": soul_id.strip(),
                    "bestAge": age,
                    "bestLifeChar": char_name,
                    "bestLifeTs": ts_val,
                    "lineageEveId": eve_id,
                    "totalLives": 1,
                    "totalYears": age,
                    "eveCount": 1 if is_eve else 0,
                }
            else:
                agg["totalLives"] = _as_int(agg["totalLives"]) + 1
                agg["totalYears"] = _as_int(agg["totalYears"]) + age
                if is_eve:
                    agg["eveCount"] = _as_int(agg["eveCount"]) + 1
                if age > _as_int(agg["bestAge"]):
                    agg["bestAge"] = age
                    agg["bestLifeChar"] = char_name
                    agg["bestLifeTs"] = ts_val
                    agg["lineageEveId"] = eve_id

        longevity = sorted(
            soul_life.values(),
            key=lambda x: (-_as_int(x["bestAge"]), -_as_int(x["totalLives"]), str(x["soulId"])),
        )[:MAX_LEADERBOARD_LIMIT]
        evergreen = sorted(
            soul_life.values(),
            key=lambda x: (
                -_as_int(x["totalYears"]),
                -_as_int(x["totalLives"]),
                str(x["soulId"]),
            ),
        )[:MAX_LEADERBOARD_LIMIT]

        bond_stats: dict[str, dict[str, object]] = {}
        partners_by_soul: dict[str, set[str]] = {}
        for _seq, _ts_ms, rec in rel_rows:
            soul_a = rec.get("soul_a")
            soul_b = rec.get("soul_b")
            a_norm = soul_a.strip().lower() if isinstance(soul_a, str) and soul_a.strip() else ""
            b_norm = soul_b.strip().lower() if isinstance(soul_b, str) and soul_b.strip() else ""
            # Skip self-referential relation records to prevent double-counting.
            if a_norm and a_norm == b_norm:
                continue
            btype = str(rec.get("bond_type", ""))
            event = str(rec.get("event", ""))
            for me, other in ((soul_a, soul_b), (soul_b, soul_a)):
                if not isinstance(me, str) or not me.strip():
                    continue
                me_key = me.strip().lower()
                entry = bond_stats.setdefault(
                    me_key,
                    {
                        "soulId": me.strip(),
                        "formedCount": 0,
                        "loverCount": 0,
                        "bestieCount": 0,
                        "broCount": 0,
                        "familyCount": 0,
                        "goldenCoupleCount": 0,
                        "uniquePartners": 0,
                    },
                )
                if event == "formed":
                    entry["formedCount"] = _as_int(entry["formedCount"]) + 1
                    key_map = {
                        "lover": "loverCount",
                        "bestie": "bestieCount",
                        "bro": "broCount",
                        "family": "familyCount",
                    }
                    if btype in key_map:
                        k = key_map[btype]
                        entry[k] = _as_int(entry[k]) + 1
                elif event == "golden_couple":
                    entry["goldenCoupleCount"] = _as_int(entry["goldenCoupleCount"]) + 1
                if isinstance(other, str) and other.strip():
                    other_key = other.strip().lower()
                    if other_key != me_key:
                        partners_by_soul.setdefault(me_key, set()).add(other_key)
        for sid, pset in partners_by_soul.items():
            if sid in bond_stats:
                bond_stats[sid]["uniquePartners"] = len(pset)

        bonds = sorted(
            bond_stats.values(),
            key=lambda x: (
                -_as_int(x["formedCount"]),
                -_as_int(x["goldenCoupleCount"]),
                str(x["soulId"]),
            ),
        )[:MAX_LEADERBOARD_LIMIT]

        snapshot: dict[str, object] = {
            "longevity": longevity,
            "evergreen": evergreen,
            "bonds": bonds,
            "summary": {
                "totalLives": len(life_rows),
                "totalSouls": len(soul_life),
                "totalRelations": len(rel_rows),
            },
        }
        with self._lb_lock:
            self._lb_snapshot = (time.monotonic(), snapshot)
        return self._slice_leaderboard_snapshot(snapshot, capped)

    def are_souls_bonded(self, soul_a: str, soul_b: str) -> bool:
        """Return True if soul_a and soul_b share any recorded relation_history event."""
        a_low = soul_a.strip().lower()
        b_low = soul_b.strip().lower()
        if not a_low or not b_low:
            return False
        if a_low == b_low:
            return True
        for _seq, _ts_ms, rec in self._read_events("relation_history"):
            sa = rec.get("soul_a")
            sb = rec.get("soul_b")
            sa_low = sa.strip().lower() if isinstance(sa, str) else ""
            sb_low = sb.strip().lower() if isinstance(sb, str) else ""
            if (sa_low == a_low and sb_low == b_low) or (sa_low == b_low and sb_low == a_low):
                return True
        return False

    def query_history(
        self,
        *,
        soul_id: str | None = None,
        relations_soul_id: str | None = None,
        q: str = "",
        min_age: int = 0,
        eve_only: bool = False,
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, object]:
        safe_page = max(1, page)
        safe_size = max(1, min(page_size, MAX_HISTORY_PAGE_SIZE))
        q_low = q.strip().lower()
        soul_low = soul_id.strip().lower() if soul_id else ""

        filtered_items: list[dict[str, object]] = []
        for seq, _ts_ms, rec in self._read_events("life_history"):
            rec_soul = rec.get("soul_id")
            rec_soul_str = rec_soul.strip() if isinstance(rec_soul, str) else ""
            char_name = str(rec.get("character_name", ""))
            age = _as_int(rec.get("age_years"))
            is_eve = bool(rec.get("is_eve", False))
            if soul_low and rec_soul_str.lower() != soul_low:
                continue
            if age < min_age:
                continue
            if eve_only and not is_eve:
                continue
            if q_low and q_low not in rec_soul_str.lower() and q_low not in char_name.lower():
                continue
            filtered_items.append(
                {
                    "lifeId": seq,
                    "soulId": rec.get("soul_id"),
                    "characterName": char_name,
                    "isEve": is_eve,
                    "age": age,
                    "deathTs": _as_int(rec.get("ts_ms")),
                    "deathX": _as_int(rec.get("death_x")),
                    "deathY": _as_int(rec.get("death_y")),
                    "cause": str(rec.get("cause", "")),
                    "lineageEveId": _as_int(rec.get("lineage_eve_id")),
                }
            )

        total = len(filtered_items)
        start = (safe_page - 1) * safe_size
        page_items = filtered_items[start : start + safe_size]

        rel_soul_low = relations_soul_id.strip().lower() if relations_soul_id else ""
        filtered_rels: list[dict[str, object]] = []
        for _seq, _ts_ms, rec in self._read_events("relation_history"):
            sa = rec.get("soul_a")
            sb = rec.get("soul_b")
            sa_low = sa.strip().lower() if isinstance(sa, str) else ""
            sb_low = sb.strip().lower() if isinstance(sb, str) else ""
            if soul_low and soul_low not in (sa_low, sb_low):
                continue
            if rel_soul_low and rel_soul_low not in (sa_low, sb_low):
                continue
            if q_low and q_low not in sa_low and q_low not in sb_low:
                continue
            filtered_rels.append(
                {
                    "ts": _as_int(rec.get("ts_ms")),
                    "soulA": sa,
                    "soulB": sb,
                    "type": str(rec.get("bond_type", "")),
                    "event": str(rec.get("event", "")),
                }
            )

        return {
            "total": total,
            "relationsTotal": len(filtered_rels),
            "page": safe_page,
            "pageSize": safe_size,
            "items": page_items,
            "relations": filtered_rels[start : start + safe_size],
        }

    def get_player_stats(self, soul_id: str | None) -> dict[str, object]:
        if not soul_id or not soul_id.strip():
            return {"lifeCount": 0, "maxAgeYears": 0, "totalYears": 0, "eveCount": 0}
        low = soul_id.strip().lower()
        lives = 0
        max_age = 0
        total_years = 0
        eves = 0
        for _seq, _ts_ms, rec in self._read_events("life_history"):
            rs = rec.get("soul_id")
            if not isinstance(rs, str) or rs.strip().lower() != low:
                continue
            age = _as_int(rec.get("age_years"))
            lives += 1
            max_age = max(max_age, age)
            total_years += age
            if bool(rec.get("is_eve", False)):
                eves += 1
        return {
            "lifeCount": lives,
            "maxAgeYears": max_age,
            "totalYears": total_years,
            "eveCount": eves,
        }

    def get_overview(self) -> dict[str, object]:
        conn = self.connect_ro()
        chunks_count = 0
        if conn is not None:
            try:
                row = conn.execute("SELECT COUNT(*) FROM chunks").fetchone()
                chunks_count = int(row[0]) if row is not None else 0
            except sqlite3.Error as exc:
                logger.warning("Failed to count chunks in overview: %s", exc)
                chunks_count = 0
            finally:
                conn.close()
        lb = self.get_leaderboards(limit=1)
        audit_count = self._count_events("admin_audit")
        summary = cast(dict[str, object], lb["summary"])
        return {
            "totalChunks": chunks_count,
            "totalLives": summary["totalLives"],
            "totalSouls": summary["totalSouls"],
            "totalRelations": summary["totalRelations"],
            "totalAuditEvents": audit_count,
        }

    def get_audit_log(self, *, limit: int = 50) -> list[dict[str, object]]:
        capped = max(1, min(limit, MAX_AUDIT_LIMIT))
        rows = self._read_events("admin_audit", limit=capped)
        return [{**rec, "seq": seq, "tsMs": ts_ms} for seq, ts_ms, rec in rows]

    def get_backup_status(self) -> dict[str, object]:
        if self._backup_status_path is not None and self._backup_status_path.is_file():
            try:
                data: object = json.loads(self._backup_status_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    raw_map = cast(dict[object, object], data)
                    return {str(k): v for k, v in raw_map.items()}
            except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                logger.warning(
                    "Failed to read backup status file %s: %s", self._backup_status_path, exc
                )
        return {"status": "not_configured", "backups": []}
