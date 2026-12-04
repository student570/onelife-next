"""Asset integrity validator distinguishing upstream quirks from fatal errors."""

from __future__ import annotations

import csv
import importlib.resources
import math
import tomllib
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from onelife_schema.assets import (
    AnimationDef,
    CategoryDef,
    I18nBundle,
    ObjectDef,
    SpriteMeta,
    TransitionRule,
)
from PIL import Image, ImageChops

from onelife_asset_compiler._overlay_helpers import (
    resolve_redraw_manifest_path,
    resolve_sprite_hd_path,
)


@dataclass(frozen=True)
class QuirksAllowlist:
    unused_sprites: frozenset[int]
    unused_sounds: frozenset[int]
    truncated_slot_parent_objects: frozenset[int] = frozenset()
    legacy_last_use_single_use_transitions: frozenset[tuple[int, int]] = frozenset()
    animation_sprite_track_mismatches: frozenset[tuple[int, int]] = frozenset()
    animation_slot_track_mismatches: frozenset[tuple[int, int]] = frozenset()
    source_commit: str | None = None
    data_version: int | None = None
    compatible_data_versions: frozenset[int] = frozenset()


@dataclass(frozen=True)
class ValidationReport:
    fatal_errors: tuple[str, ...]
    quirks_applied: tuple[str, ...]
    warnings: tuple[str, ...]
    stats: dict[str, int]


def _parse_quirks_allowlist_toml(text: str) -> QuirksAllowlist:
    raw = tomllib.loads(text)

    def _get_table(section: str) -> dict[str, object]:
        val: object = raw.get(section, {})
        if not isinstance(val, dict):
            raise ValueError(f"Allowlist section [{section}] must be a TOML table")
        return cast(dict[str, object], val)

    def _get_int_list(raw_val: object, label: str) -> frozenset[int]:
        if not isinstance(raw_val, list):
            raise ValueError(f"Allowlist {label} must be a list of integers")
        out: list[int] = []
        for item in cast(list[object], raw_val):
            if isinstance(item, bool) or not isinstance(item, int):
                raise ValueError(f"Allowlist {label} entry must be int, got {item!r}")
            out.append(item)
        return frozenset(out)

    meta = _get_table("metadata")
    spr_tbl = _get_table("unused_sprites")
    snd_tbl = _get_table("unused_sounds")
    trunc_tbl = _get_table("truncated_slot_parent_objects")

    def _get_pair_list(raw_val: object, label: str) -> frozenset[tuple[int, int]]:
        if not isinstance(raw_val, list):
            raise ValueError(f"Allowlist {label} must be a list")
        out: list[tuple[int, int]] = []
        for raw_pair in cast(list[object], raw_val):
            if not isinstance(raw_pair, list):
                raise ValueError(f"Allowlist {label} entry must be [int, int], got {raw_pair!r}")
            pair_items = cast(list[object], raw_pair)
            if len(pair_items) != 2:
                raise ValueError(f"Allowlist {label} entry must be [int, int], got {raw_pair!r}")
            a_val, t_val = pair_items[0], pair_items[1]
            if (
                isinstance(a_val, bool)
                or not isinstance(a_val, int)
                or isinstance(t_val, bool)
                or not isinstance(t_val, int)
            ):
                raise ValueError(f"Allowlist {label} entry must be [int, int], got {raw_pair!r}")
            out.append((a_val, t_val))
        return frozenset(out)

    legacy_lu_tbl = _get_table("legacy_last_use_single_use_transitions")
    anim_spr_tbl = _get_table("animation_sprite_track_mismatches")
    anim_slot_tbl = _get_table("animation_slot_track_mismatches")

    spr_ids = _get_int_list(spr_tbl.get("ids", []), "unused_sprites.ids")
    snd_ids = _get_int_list(snd_tbl.get("ids", []), "unused_sounds.ids")
    trunc_ids = _get_int_list(trunc_tbl.get("ids", []), "truncated_slot_parent_objects.ids")
    legacy_lu_pairs = _get_pair_list(
        legacy_lu_tbl.get("pairs", []), "legacy_last_use_single_use_transitions.pairs"
    )
    anim_spr_pairs = _get_pair_list(
        anim_spr_tbl.get("pairs", []), "animation_sprite_track_mismatches.pairs"
    )
    anim_slot_pairs = _get_pair_list(
        anim_slot_tbl.get("pairs", []), "animation_slot_track_mismatches.pairs"
    )

    raw_commit = meta.get("source_commit")
    if raw_commit is not None and not isinstance(raw_commit, str):
        raise ValueError(f"Allowlist metadata.source_commit must be a string, got {raw_commit!r}")
    source_commit = raw_commit.strip() if raw_commit is not None else None
    raw_ver = meta.get("data_version")
    if raw_ver is not None and (isinstance(raw_ver, bool) or not isinstance(raw_ver, int)):
        raise ValueError(f"Allowlist metadata.data_version must be an integer, got {raw_ver!r}")
    data_version = raw_ver
    compat_versions = _get_int_list(
        meta.get("compatible_data_versions", []), "metadata.compatible_data_versions"
    )

    return QuirksAllowlist(
        unused_sprites=spr_ids,
        unused_sounds=snd_ids,
        truncated_slot_parent_objects=trunc_ids,
        legacy_last_use_single_use_transitions=legacy_lu_pairs,
        animation_sprite_track_mismatches=anim_spr_pairs,
        animation_slot_track_mismatches=anim_slot_pairs,
        source_commit=source_commit or None,
        data_version=data_version,
        compatible_data_versions=compat_versions,
    )


def load_bundled_quirks_allowlist() -> QuirksAllowlist:
    """Load packaged quirks_allowlist.toml via importlib.resources or repo-relative path."""
    try:
        pkg_res = importlib.resources.files("onelife_asset_compiler").joinpath(
            "quirks_allowlist.toml"
        )
        if pkg_res.is_file():
            return _parse_quirks_allowlist_toml(pkg_res.read_text(encoding="utf-8"))
    except (FileNotFoundError, ModuleNotFoundError, OSError):
        pass

    repo_fallback = Path(__file__).resolve().parents[3] / "quirks_allowlist.toml"
    if repo_fallback.is_file():
        return _parse_quirks_allowlist_toml(repo_fallback.read_text(encoding="utf-8"))

    return QuirksAllowlist(unused_sprites=frozenset(), unused_sounds=frozenset())


def load_quirks_allowlist(
    path: Path | None,
    *,
    use_bundled_default: bool = False,
) -> QuirksAllowlist:
    if path is None:
        if use_bundled_default:
            return load_bundled_quirks_allowlist()
        return QuirksAllowlist(unused_sprites=frozenset(), unused_sounds=frozenset())
    if not path.is_file():
        raise FileNotFoundError(f"Quirks allowlist file not found: {path}")
    return _parse_quirks_allowlist_toml(path.read_text(encoding="utf-8"))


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


def _check_layer_parent_hierarchy(obj: ObjectDef, fatal: list[str]) -> None:
    num_layers = len(obj.layers)
    for idx, layer in enumerate(obj.layers):
        parent = layer.parent
        if parent == -1:
            continue
        if parent < 0 or parent >= num_layers:
            fatal.append(
                f"Object {obj.id} layer {idx} has out-of-range parent {parent} "
                f"(num_layers={num_layers})"
            )
            continue
        seen: set[int] = {idx}
        cur = parent
        while cur != -1:
            if cur in seen:
                fatal.append(f"Object {obj.id} layer {idx} forms a parent cycle at layer {cur}")
                break
            if cur < 0 or cur >= num_layers:
                break
            seen.add(cur)
            cur = obj.layers[cur].parent


def _violates_transparent_white_rgb(hd_path: Path) -> bool:
    """Return True if any pixel with alpha < 24 has RGB != (255, 255, 255)."""
    with Image.open(hd_path) as raw_im:
        im = raw_im.convert("RGBA")
    try:
        r, g, b, a = im.split()
        transparent_lut = [255 if i < 24 else 0 for i in range(256)]
        non_white_lut = [255 if i < 255 else 0 for i in range(256)]
        transparent_mask = a.point(transparent_lut)  # pyright: ignore[reportUnknownMemberType]
        min_rgb = ImageChops.darker(ImageChops.darker(r, g), b)
        non_white_mask = min_rgb.point(non_white_lut)  # pyright: ignore[reportUnknownMemberType]
        violation = ImageChops.darker(transparent_mask, non_white_mask)
        return violation.getbbox() is not None
    finally:
        im.close()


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
    *,
    authored_transitions: Sequence[TransitionRule] = (),
    truncated_slot_parent_ids: set[int] | frozenset[int] = frozenset(),
    data_version: int | None = None,
    source_commit: str | None = None,
    allow_missing_i18n: bool = False,
    art_overlay_dir: Path | None = None,
    sprites_hd_dir: Path | None = None,
    ignore_allowlist_metadata: bool = False,
    require_full_redraw_manifest: bool = False,
) -> ValidationReport:
    """Validate referential integrity, multiplicativeBlend cleanliness, manifest, and i18n."""
    fatal: list[str] = []
    quirks: list[str] = []
    warnings: list[str] = []

    # 0. Allowlist metadata & truncated slot parent checks
    if not ignore_allowlist_metadata:
        ver_matches_primary = (
            allowlist.data_version is None
            or data_version is None
            or allowlist.data_version == data_version
        )
        ver_in_compat = (
            data_version is not None and data_version in allowlist.compatible_data_versions
        )
        if not ver_matches_primary and not ver_in_compat:
            warnings.append(
                f"Allowlist metadata data_version={allowlist.data_version} "
                f"differs from compiled data_version={data_version}"
            )
        if (
            ver_matches_primary
            and allowlist.source_commit
            and source_commit
            and source_commit != "unknown"
            and allowlist.source_commit != source_commit
        ):
            warnings.append(
                f"Allowlist metadata source_commit={allowlist.source_commit} "
                f"differs from data_dir commit={source_commit}"
            )
    for oid in sorted(truncated_slot_parent_ids):
        if oid in allowlist.truncated_slot_parent_objects:
            quirks.append(f"truncated_slot_parent:{oid}")
        else:
            warnings.append(f"Unallowlisted truncated slot parent in object {oid}")

    # 1. Object -> Sprite, layer parent, and yum/road parent references
    used_sprites: set[int] = set()
    for obj in authored_objects.values():
        _check_layer_parent_hierarchy(obj, fatal)
        if obj.tags.yum_parent_id > 0 and obj.tags.yum_parent_id not in authored_objects:
            fatal.append(
                f"Object {obj.id} references missing yum_parent_id {obj.tags.yum_parent_id}"
            )
        if obj.tags.road_parent_id > 0 and obj.tags.road_parent_id not in authored_objects:
            fatal.append(
                f"Object {obj.id} references missing road_parent_id {obj.tags.road_parent_id}"
            )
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

    # 3. Category -> Object references & probSet weight invariants
    for cat in categories.values():
        for oid in cat.object_ids:
            if oid == 0 and (cat.is_pattern or cat.is_probability_set):
                continue
            if oid not in authored_objects and oid not in categories:
                fatal.append(f"Category {cat.parent_id} references missing object {oid}")
        if cat.is_probability_set:
            if len(cat.object_ids) != len(cat.object_weights):
                fatal.append(f"probSet category {cat.parent_id} object_ids/weights length mismatch")
            else:
                invalid_w = False
                for oid, w in zip(cat.object_ids, cat.object_weights, strict=True):
                    if not math.isfinite(w) or w < 0.0:
                        fatal.append(
                            f"probSet category {cat.parent_id} object {oid} has invalid weight {w}"
                        )
                        invalid_w = True
                if not invalid_w:
                    total_w = sum(cat.object_weights)
                    if total_w <= 0.0:
                        warnings.append(
                            f"probSet category {cat.parent_id} non-positive total weight {total_w}"
                        )
                    elif total_w > 1.0 + 1e-3:
                        warnings.append(
                            f"probSet category {cat.parent_id} weight sum {total_w:.6f} exceeds 1.0"
                        )

    # 4. Expanded transition -> Object/Category references
    for rule in expanded_transitions:
        for role, ref_id in (
            ("actor", rule.actor),
            ("target", rule.target),
            ("new_actor", rule.new_actor),
            ("new_target", rule.new_target),
            ("new_actor_no_change", rule.new_actor_no_change),
            ("new_target_no_change", rule.new_target_no_change),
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
        anim_obj = authored_objects.get(anim.object_id)
        if anim_obj is None:
            fatal.append(f"Animation references missing object {anim.object_id}")
        else:
            if len(anim.sprite_tracks) != len(anim_obj.layers):
                if (anim.object_id, anim.anim_type) in allowlist.animation_sprite_track_mismatches:
                    quirks.append(
                        f"animation_sprite_track_mismatch:{anim.object_id}:{anim.anim_type}"
                    )
                else:
                    warnings.append(
                        f"Animation ({anim.object_id}, type={anim.anim_type}) has "
                        f"{len(anim.sprite_tracks)} sprite_tracks != {len(anim_obj.layers)} layers"
                    )
            if len(anim.slot_tracks) != len(anim_obj.slots):
                if (anim.object_id, anim.anim_type) in allowlist.animation_slot_track_mismatches:
                    quirks.append(
                        f"animation_slot_track_mismatch:{anim.object_id}:{anim.anim_type}"
                    )
                else:
                    warnings.append(
                        f"Animation ({anim.object_id}, type={anim.anim_type}) has "
                        f"{len(anim.slot_tracks)} slot_tracks != {len(anim_obj.slots)} slots"
                    )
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
    manifest_csv = resolve_redraw_manifest_path(data_dir, art_overlay_dir=art_overlay_dir)
    manifest_entries_count = 0
    manifest_missing_count = len(sprites)
    if manifest_csv is not None:
        manifest_ids: set[int] = set()
        try:
            with manifest_csv.open(newline="", encoding="utf-8") as fh:
                for row in csv.DictReader(fh):
                    manifest_ids.add(int(row["sprite_id"]))
        except (KeyError, ValueError, TypeError, csv.Error, OSError, UnicodeDecodeError) as exc:
            fatal.append(f"Failed to parse redraw_manifest.csv: {exc}")
        else:
            manifest_entries_count = len(manifest_ids)
            missing_manifest = sorted(set(sprites) - manifest_ids)
            manifest_missing_count = len(missing_manifest)
            if missing_manifest and require_full_redraw_manifest:
                fatal.append(f"redraw_manifest.csv missing sprites: {missing_manifest[:10]}")
    elif require_full_redraw_manifest:
        fatal.append(f"Missing required redraw_manifest.csv under {data_dir / 'art'}")

    for sid, sm in sprites.items():
        if not sm.multiplicative_blend:
            continue
        hd_path = resolve_sprite_hd_path(
            data_dir,
            sid,
            art_overlay_dir=art_overlay_dir,
            sprites_hd_dir=sprites_hd_dir,
        )
        if hd_path is None:
            tga_path = data_dir / "sprites" / f"{sid}.tga"
            if tga_path.is_file():
                continue
            fatal.append(
                f"multiplicativeBlend sprite {sid} missing sprites_hd/{sid}.png "
                f"and sprites/{sid}.tga"
            )
            continue
        try:
            violates = _violates_transparent_white_rgb(hd_path)
        except OSError as exc:
            fatal.append(f"Failed to inspect multiplicativeBlend sprite {sid}: {exc}")
            continue
        if violates:
            fatal.append(
                f"multiplicativeBlend sprite {sid} violates transparent white-RGB invariant"
            )

    # 7. Chinese object dictionary coverage, non-blank names & orphan IDs
    missing_zh = sorted(set(authored_objects) - set(i18n.objects_chinese))
    if missing_zh:
        msg = f"objects_Chinese.txt missing {len(missing_zh)} objects: {missing_zh[:10]}"
        if allow_missing_i18n:
            warnings.append(msg)
        else:
            fatal.append(msg)
    orphan_zh = sorted(set(i18n.objects_chinese) - set(authored_objects))
    if orphan_zh:
        warnings.append(
            f"objects_Chinese.txt has {len(orphan_zh)} orphan object IDs: {orphan_zh[:10]}"
        )
    for oid, zh_name in sorted(i18n.objects_chinese.items()):
        if not zh_name.strip():
            fatal.append(f"objects_Chinese.txt has blank name for object {oid}")

    # 8. Standard-library Counter transition graph summary
    kind_counts = Counter(r.source_kind for r in expanded_transitions)
    auto_decay_count = sum(1 for r in expanded_transitions if r.actor == -1)
    last_use_count = sum(1 for r in authored_transitions if r.last_use_actor or r.last_use_target)

    stats: dict[str, int] = {
        "sprites_total": len(sprites),
        "sprites_hd_count": sum(1 for s in sprites.values() if s.has_hd_png),
        "sprites_mult_blend": sum(1 for s in sprites.values() if s.multiplicative_blend),
        "redraw_manifest_entries": manifest_entries_count,
        "redraw_manifest_missing": manifest_missing_count,
        "authored_objects": len(authored_objects),
        "expanded_objects": len(expanded_objects),
        "categories": len(categories),
        "expanded_transitions": len(expanded_transitions),
        "auto_decay_transitions": auto_decay_count,
        "last_use_transitions": last_use_count,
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
