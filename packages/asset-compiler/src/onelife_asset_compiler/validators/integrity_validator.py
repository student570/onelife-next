"""Asset integrity validator distinguishing upstream quirks from fatal errors."""

from __future__ import annotations

import csv
import tomllib
from dataclasses import dataclass
from pathlib import Path

import polars as pl
from onelife_schema.assets import (
    AnimationDef,
    CategoryDef,
    I18nBundle,
    ObjectDef,
    SpriteMeta,
    TransitionRule,
)
from PIL import Image


@dataclass(frozen=True)
class QuirksAllowlist:
    unused_sprites: frozenset[int]
    unused_sounds: frozenset[int]


@dataclass(frozen=True)
class ValidationReport:
    fatal_errors: tuple[str, ...]
    quirks_applied: tuple[str, ...]
    warnings: tuple[str, ...]
    stats: dict[str, int]


def load_quirks_allowlist(path: Path | None) -> QuirksAllowlist:
    if path is None or not path.is_file():
        return QuirksAllowlist(unused_sprites=frozenset(), unused_sounds=frozenset())
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    spr_tbl = raw.get("unused_sprites", {})
    snd_tbl = raw.get("unused_sounds", {})
    spr_ids = frozenset(int(x) for x in spr_tbl.get("ids", []))
    snd_ids = frozenset(int(x) for x in snd_tbl.get("ids", []))
    return QuirksAllowlist(unused_sprites=spr_ids, unused_sounds=snd_ids)


def _extract_sound_ids(spec: str) -> list[int]:
    if not spec:
        return []
    out: list[int] = []
    for part in spec.split("#"):
        sid_s = part.split(":", 1)[0]
        if sid_s.lstrip("-").isdigit():
            sid = int(sid_s)
            if sid > 0:
                out.append(sid)
    return out


def validate_assets(
    data_dir: Path,
    sprites: dict[int, SpriteMeta],
    authored_objects: dict[int, ObjectDef],
    expanded_objects: dict[int, ObjectDef],
    categories: dict[int, CategoryDef],
    expanded_transitions: tuple[TransitionRule, ...],
    animations: list[AnimationDef],
    sound_ids_present: set[int],
    i18n: I18nBundle,
    allowlist: QuirksAllowlist,
) -> ValidationReport:
    """Validate referential integrity, multiplicativeBlend cleanliness, manifest, and i18n."""
    fatal: list[str] = []
    quirks: list[str] = []
    warnings: list[str] = []

    # 1. Object -> Sprite references
    used_sprites: set[int] = set()
    for obj in authored_objects.values():
        for layer in obj.layers:
            used_sprites.add(layer.sprite_id)
            if layer.sprite_id not in sprites:
                fatal.append(f"Object {obj.id} references missing sprite {layer.sprite_id}")

    # 2. Unused sprites vs allowlist
    unused_spr = sorted(set(sprites) - used_sprites)
    for sid in unused_spr:
        if sid in allowlist.unused_sprites:
            quirks.append(f"unused_sprite:{sid}")
        else:
            warnings.append(f"Unallowlisted unused sprite {sid}")

    # 3. Category -> Object references
    for cat in categories.values():
        for oid in cat.object_ids:
            if oid not in authored_objects and oid not in categories:
                fatal.append(f"Category {cat.parent_id} references missing object {oid}")

    # 4. Expanded transition -> Object/Category references
    for rule in expanded_transitions:
        for role, ref_id in (
            ("actor", rule.actor),
            ("target", rule.target),
            ("new_actor", rule.new_actor),
            ("new_target", rule.new_target),
        ):
            if ref_id > 0 and ref_id not in expanded_objects and ref_id not in categories:
                fatal.append(f"Transition ({rule.actor}, {rule.target}) {role}={ref_id} not found")

    # 5. Sound references & unused sounds vs allowlist
    used_sounds: set[int] = set()
    for obj in authored_objects.values():
        for spec in (obj.creation_sound, obj.using_sound, obj.eating_sound, obj.decay_sound):
            for sid in _extract_sound_ids(spec):
                used_sounds.add(sid)
                if sid not in sound_ids_present:
                    fatal.append(f"Object {obj.id} references missing sound {sid}")

    for anim in animations:
        if anim.object_id not in authored_objects:
            fatal.append(f"Animation references missing object {anim.object_id}")
        for snd in anim.sounds:
            for sid in _extract_sound_ids(snd.sound_spec):
                used_sounds.add(sid)
                if sid not in sound_ids_present:
                    fatal.append(f"Animation obj {anim.object_id} references missing sound {sid}")

    for sid in sorted(sound_ids_present - used_sounds):
        if sid in allowlist.unused_sounds:
            quirks.append(f"unused_sound:{sid}")
        else:
            warnings.append(f"Unallowlisted unused sound {sid}")

    # 6. redraw_manifest.csv & multiplicativeBlend=1 white-bg invariant
    manifest_csv = data_dir / "art" / "redraw_manifest.csv"
    if manifest_csv.is_file():
        manifest_ids: set[int] = set()
        with manifest_csv.open(newline="", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                manifest_ids.add(int(row["sprite_id"]))
        missing_manifest = sorted(set(sprites) - manifest_ids)
        if missing_manifest:
            fatal.append(f"redraw_manifest.csv missing sprites: {missing_manifest[:10]}")

    for sid, sm in sprites.items():
        if not sm.multiplicative_blend:
            continue
        hd_path = data_dir / "sprites_hd" / f"{sid}.png"
        if not hd_path.is_file():
            fatal.append(f"multiplicativeBlend sprite {sid} missing sprites_hd/{sid}.png")
            continue
        raw = Image.open(hd_path).convert("RGBA").tobytes()
        for i in range(0, len(raw), 4):
            if raw[i + 3] < 24 and (raw[i] != 255 or raw[i + 1] != 255 or raw[i + 2] != 255):
                fatal.append(
                    f"multiplicativeBlend sprite {sid} violates transparent white-RGB invariant"
                )
                break

    # 7. Chinese object dictionary coverage
    missing_zh = sorted(set(authored_objects) - set(i18n.objects_chinese))
    if missing_zh:
        fatal.append(f"objects_Chinese.txt missing {len(missing_zh)} objects: {missing_zh[:10]}")

    # 8. Polars transition graph summary
    trans_df = pl.DataFrame(
        {
            "actor": [r.actor for r in expanded_transitions],
            "target": [r.target for r in expanded_transitions],
            "source_kind": [r.source_kind for r in expanded_transitions],
            "is_auto_decay": [1 if r.actor == -1 else 0 for r in expanded_transitions],
            "is_last_use": [
                1 if (r.last_use_actor or r.last_use_target) else 0 for r in expanded_transitions
            ],
        }
    )
    vc_rows = trans_df.get_column("source_kind").value_counts().to_dicts()
    kind_counts = {str(row["source_kind"]): int(row["count"]) for row in vc_rows}

    stats: dict[str, int] = {
        "sprites_total": len(sprites),
        "sprites_hd_count": sum(1 for s in sprites.values() if s.has_hd_png),
        "sprites_mult_blend": sum(1 for s in sprites.values() if s.multiplicative_blend),
        "authored_objects": len(authored_objects),
        "expanded_objects": len(expanded_objects),
        "categories": len(categories),
        "expanded_transitions": len(expanded_transitions),
        "auto_decay_transitions": int(trans_df.get_column("is_auto_decay").sum()),
        "last_use_transitions": int(trans_df.get_column("is_last_use").sum()),
        "animations": len(animations),
        "sounds_total": len(sound_ids_present),
        "i18n_ui_keys": len(i18n.chinese_ui),
        "i18n_objects_zh": len(i18n.objects_chinese),
        **{f"trans_kind_{k}": v for k, v in sorted(kind_counts.items())},
    }

    return ValidationReport(
        fatal_errors=tuple(fatal),
        quirks_applied=tuple(quirks),
        warnings=tuple(warnings),
        stats=stats,
    )
