"""Helper routines for bundle_writer.py: SQLite catalog, artifact scanning & i18n enrichment."""

from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path

from onelife_schema.assets import (
    I18nBundle,
    ObjectDef,
    SoundAsset,
    TransitionRule,
)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(65536):
            h.update(chunk)
    return h.hexdigest()


def write_sqlite_catalog(
    sqlite_path: Path,
    objects: dict[int, ObjectDef],
    transitions: tuple[TransitionRule, ...],
    i18n: I18nBundle,
) -> None:
    for candidate in (
        sqlite_path,
        Path(f"{sqlite_path}-wal"),
        Path(f"{sqlite_path}-shm"),
    ):
        if candidate.exists():
            candidate.unlink()

    conn = sqlite3.connect(sqlite_path)
    try:
        conn.executescript(
            """
            CREATE TABLE objects (
                id INTEGER PRIMARY KEY,
                base_name TEXT NOT NULL,
                zh_name TEXT NOT NULL,
                food_value INTEGER NOT NULL,
                heat_value INTEGER NOT NULL,
                num_slots INTEGER NOT NULL,
                num_uses INTEGER NOT NULL,
                is_use_dummy INTEGER NOT NULL,
                is_variable_dummy INTEGER NOT NULL,
                raw_description TEXT NOT NULL
            );
            CREATE TABLE transitions (
                actor INTEGER NOT NULL,
                target INTEGER NOT NULL,
                last_use_actor INTEGER NOT NULL,
                last_use_target INTEGER NOT NULL,
                new_actor INTEGER NOT NULL,
                new_target INTEGER NOT NULL,
                auto_decay_seconds INTEGER NOT NULL,
                reverse_use_actor INTEGER NOT NULL,
                reverse_use_target INTEGER NOT NULL,
                source_kind TEXT NOT NULL,
                PRIMARY KEY (actor, target, last_use_actor, last_use_target)
            );
            CREATE INDEX idx_transitions_target ON transitions(target);
            CREATE INDEX idx_transitions_new ON transitions(new_actor, new_target);
            """
        )
        conn.executemany(
            "INSERT INTO objects VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    o.id,
                    o.tags.base_name,
                    i18n.objects_chinese.get(o.id, o.tags.base_name),
                    o.food_value,
                    o.heat_value,
                    o.num_slots,
                    o.num_uses,
                    1 if o.is_use_dummy else 0,
                    1 if o.is_variable_dummy else 0,
                    o.tags.raw_description,
                )
                for _, o in sorted(objects.items())
            ],
        )
        conn.executemany(
            "INSERT INTO transitions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    t.actor,
                    t.target,
                    1 if t.last_use_actor else 0,
                    1 if t.last_use_target else 0,
                    t.new_actor,
                    t.new_target,
                    t.auto_decay_seconds,
                    1 if t.reverse_use_actor else 0,
                    1 if t.reverse_use_target else 0,
                    t.source_kind,
                )
                for t in transitions
            ],
        )
        conn.commit()
        conn.execute("VACUUM")
    finally:
        conn.close()


def collect_built_artifact_rels(
    out_dir: Path,
    atlas_pages: tuple[str, ...],
    ground_textures: dict[str, str],
    sounds: dict[int, SoundAsset],
) -> list[str]:
    rels: set[str] = {
        "server_world.msgpack",
        "client_catalog.msgpack",
        "client_animations.msgpack",
        "world_data.sqlite",
    }
    rels.update(atlas_pages)
    rels.update(ground_textures.values())
    rels.update(s.rel_path for s in sounds.values() if s.rel_path)

    for sub in ("audio/music", "ui"):
        sub_dir = out_dir / sub
        if sub_dir.is_dir():
            for p in sub_dir.rglob("*"):
                if p.is_file():
                    rels.add(p.relative_to(out_dir).as_posix())

    return sorted(rel for rel in rels if (out_dir / rel).is_file())


def enrich_dummy_chinese_names(
    objects: dict[int, ObjectDef],
    base_zh: dict[int, str],
) -> dict[int, str]:
    """Propagate parent Chinese names to synthesized useDummy and variableDummy objects."""
    enriched: dict[int, str] = dict(base_zh)
    for oid, obj in sorted(objects.items()):
        if oid in enriched:
            continue
        if obj.is_use_dummy and obj.use_dummy_parent > 0:
            parent_zh = enriched.get(obj.use_dummy_parent)
            if parent_zh:
                enriched[oid] = parent_zh
        elif obj.is_variable_dummy and obj.variable_dummy_parent > 0:
            parent_zh = enriched.get(obj.variable_dummy_parent)
            if not parent_zh:
                continue
            if obj.tags.is_variable_hidden:
                enriched[oid] = parent_zh
            else:
                parent_obj = objects.get(obj.variable_dummy_parent)
                suffix = ""
                if parent_obj is not None:
                    # Extract the substituted label (e.g. "- A" or "- 01") if present
                    parent_base = parent_obj.tags.base_name
                    child_base = obj.tags.base_name
                    if " - " in child_base:
                        candidate = child_base[child_base.rfind(" - ") :]
                        if " - " not in parent_base:
                            suffix = candidate
                        else:
                            parent_tail = parent_base[parent_base.rfind(" - ") :]
                            if candidate != parent_tail and child_base != parent_base:
                                suffix = candidate
                enriched[oid] = f"{parent_zh}{suffix}" if suffix else parent_zh
    return dict(sorted(enriched.items()))
