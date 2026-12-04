"""Leaderboard aggregation and snapshot helpers for ReadOnlyPortalDB."""

from __future__ import annotations

import math
from collections.abc import Iterable
from typing import cast


def as_int(val: object, default: int = 0) -> int:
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


def slice_leaderboard_snapshot(snapshot: dict[str, object], capped: int) -> dict[str, object]:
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


def build_leaderboard_snapshot(
    life_events: Iterable[tuple[int, int, dict[str, object]]],
    relation_events: Iterable[tuple[int, int, dict[str, object]]],
    *,
    max_limit: int,
) -> dict[str, object]:
    soul_life: dict[str, dict[str, object]] = {}
    life_count = 0
    for _seq, _ts_ms, rec in life_events:
        life_count += 1
        soul_id = rec.get("soul_id")
        if not isinstance(soul_id, str) or not soul_id.strip():
            continue
        soul_key = soul_id.strip().lower()
        age = as_int(rec.get("age_years"))
        is_eve = bool(rec.get("is_eve", False))
        char_name = str(rec.get("character_name", ""))
        ts_val = as_int(rec.get("ts_ms"))
        eve_id = as_int(rec.get("lineage_eve_id"))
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
            agg["totalLives"] = as_int(agg["totalLives"]) + 1
            agg["totalYears"] = as_int(agg["totalYears"]) + age
            if is_eve:
                agg["eveCount"] = as_int(agg["eveCount"]) + 1
            if age > as_int(agg["bestAge"]):
                agg["bestAge"] = age
                agg["bestLifeChar"] = char_name
                agg["bestLifeTs"] = ts_val
                agg["lineageEveId"] = eve_id

    longevity = sorted(
        soul_life.values(),
        key=lambda x: (-as_int(x["bestAge"]), -as_int(x["totalLives"]), str(x["soulId"])),
    )[:max_limit]
    evergreen = sorted(
        soul_life.values(),
        key=lambda x: (
            -as_int(x["totalYears"]),
            -as_int(x["totalLives"]),
            str(x["soulId"]),
        ),
    )[:max_limit]

    bond_stats: dict[str, dict[str, object]] = {}
    partners_by_soul: dict[str, set[str]] = {}
    rel_count = 0
    for _seq, _ts_ms, rec in relation_events:
        rel_count += 1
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
                entry["formedCount"] = as_int(entry["formedCount"]) + 1
                key_map = {
                    "lover": "loverCount",
                    "bestie": "bestieCount",
                    "bro": "broCount",
                    "family": "familyCount",
                }
                if btype in key_map:
                    k = key_map[btype]
                    entry[k] = as_int(entry[k]) + 1
            elif event == "golden_couple":
                entry["goldenCoupleCount"] = as_int(entry["goldenCoupleCount"]) + 1
            if event == "formed" and isinstance(other, str) and other.strip():
                other_key = other.strip().lower()
                if other_key != me_key:
                    partners_by_soul.setdefault(me_key, set()).add(other_key)
    for sid, pset in partners_by_soul.items():
        if sid in bond_stats:
            bond_stats[sid]["uniquePartners"] = len(pset)

    bonds = sorted(
        bond_stats.values(),
        key=lambda x: (
            -as_int(x["formedCount"]),
            -as_int(x["goldenCoupleCount"]),
            str(x["soulId"]),
        ),
    )[:max_limit]

    return {
        "longevity": longevity,
        "evergreen": evergreen,
        "bonds": bonds,
        "summary": {
            "totalLives": life_count,
            "totalSouls": len(soul_life),
            "totalRelations": rel_count,
        },
    }
