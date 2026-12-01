"""CLI entrypoint `onelife-compile-assets` for Phase 1.5 split asset compilation."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from onelife_asset_compiler.expanders.object_expander import expand_objects
from onelife_asset_compiler.expanders.transition_expander import expand_transitions
from onelife_asset_compiler.packers.atlas_packer import pack_texture_atlases
from onelife_asset_compiler.packers.audio_transcoder import transcode_audio_assets
from onelife_asset_compiler.packers.bundle_writer import write_compiled_bundle
from onelife_asset_compiler.parsers.animations_parser import load_all_animations
from onelife_asset_compiler.parsers.categories_parser import load_all_categories
from onelife_asset_compiler.parsers.i18n_parser import load_i18n_bundle
from onelife_asset_compiler.parsers.objects_parser import load_all_objects
from onelife_asset_compiler.parsers.sprites_parser import load_all_sprites
from onelife_asset_compiler.parsers.transitions_parser import load_all_transitions
from onelife_asset_compiler.validators.integrity_validator import (
    load_quirks_allowlist,
    validate_assets,
)


def _read_git_commit(repo_dir: Path) -> str:
    git_dir = repo_dir / ".git"
    head_file = git_dir / "HEAD"
    if not head_file.is_file():
        return "unknown"
    head_text = head_file.read_text(encoding="utf-8").strip()
    if head_text.startswith("ref: "):
        ref_path = git_dir / head_text[5:].strip()
        if ref_path.is_file():
            return ref_path.read_text(encoding="utf-8").strip()
        packed = git_dir / "packed-refs"
        if packed.is_file():
            target_ref = head_text[5:].strip()
            for line in packed.read_text(encoding="utf-8").splitlines():
                if not line.startswith("#") and " " in line:
                    sha, ref = line.split(" ", 1)
                    if ref.strip() == target_ref:
                        return sha.strip()
        return "unknown"
    return head_text or "unknown"


def compile_assets(
    *,
    data_dir: Path,
    lang_dir: Path,
    ui_dir: Path | None,
    out_dir: Path,
    allowlist_path: Path | None,
    strict: bool,
    skip_media: bool = False,
) -> int:
    sprites, spr_err = load_all_sprites(data_dir)
    authored_objs, ground_heat, obj_err = load_all_objects(data_dir)
    categories, rev_cats, cat_err = load_all_categories(data_dir)
    authored_trans, tr_err = load_all_transitions(data_dir)
    animations, anim_err = load_all_animations(data_dir)
    i18n, i18n_err = load_i18n_bundle(lang_dir)

    parse_errors = spr_err + obj_err + cat_err + tr_err + anim_err + i18n_err
    if parse_errors:
        for err in parse_errors[:20]:
            print(f"[PARSE ERROR] {err}", file=sys.stderr)
        return 1

    expanded_objs = expand_objects(authored_objs)
    trans_bank = expand_transitions(authored_trans, expanded_objs, categories, rev_cats)
    expanded_trans = tuple(trans_bank.compact())

    sound_assets, sound_ids_present = transcode_audio_assets(
        data_dir, out_dir, skip_transcode=skip_media
    )

    allowlist = load_quirks_allowlist(allowlist_path)
    report = validate_assets(
        data_dir=data_dir,
        sprites=sprites,
        authored_objects=authored_objs,
        expanded_objects=expanded_objs,
        categories=categories,
        expanded_transitions=expanded_trans,
        animations=animations,
        sound_ids_present=sound_ids_present,
        i18n=i18n,
        allowlist=allowlist,
    )

    if report.fatal_errors:
        for err in report.fatal_errors[:30]:
            print(f"[FATAL] {err}", file=sys.stderr)
        return 2

    if strict and report.warnings:
        for warn in report.warnings[:30]:
            print(f"[STRICT WARN] {warn}", file=sys.stderr)
        return 3

    if skip_media:
        atlas_entries = {}
        atlas_pages: tuple[str, ...] = ()
        ground_textures: dict[str, str] = {}
    else:
        atlas_entries, atlas_pages, ground_textures = pack_texture_atlases(
            data_dir, sprites, out_dir, ui_dir=ui_dir
        )

    ver_file = data_dir / "dataVersionNumber.txt"
    data_version = int(ver_file.read_text(encoding="utf-8").strip()) if ver_file.is_file() else 0
    source_commit = _read_git_commit(data_dir)

    manifest = write_compiled_bundle(
        out_dir,
        data_version=data_version,
        source_commit=source_commit,
        sprites=sprites,
        authored_object_count=len(authored_objs),
        objects=expanded_objs,
        categories=categories,
        authored_transition_count=len(authored_trans),
        transitions=expanded_trans,
        animations=tuple(animations),
        atlas_entries=atlas_entries,
        atlas_pages=atlas_pages,
        ground_textures=ground_textures,
        ground_heat=ground_heat,
        sounds=sound_assets,
        i18n=i18n,
        quirks_applied=len(report.quirks_applied),
    )

    report_payload = {
        "data_version": manifest.data_version,
        "source_commit": manifest.source_commit,
        "counts": manifest.counts,
        "stats": report.stats,
        "split_bundle_bytes": {
            name: manifest.artifacts[name].size_bytes
            for name in (
                "server_world.msgpack",
                "client_catalog.msgpack",
                "client_animations.msgpack",
                "world_data.sqlite",
            )
            if name in manifest.artifacts
        },
        "quirks_applied_count": len(report.quirks_applied),
        "quirks_applied": list(report.quirks_applied),
        "warnings": list(report.warnings),
    }
    (out_dir / "compile_report.json").write_text(
        json.dumps(report_payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print(
        f"[OK] Compiled v{manifest.data_version}: "
        f"{manifest.counts['authored_objects']}->{manifest.counts['expanded_objects']} objs, "
        f"{manifest.counts['authored_transitions']}->"
        f"{manifest.counts['expanded_transitions']} trans, "
        f"{manifest.counts['atlas_pages']} atlases, "
        f"{manifest.counts['ground_textures']} ground PNGs, "
        f"{manifest.counts['sounds']} sounds, {manifest.quirks_applied} allowlisted quirks."
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="OneLifeData7 offline asset compiler")
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--lang-dir", type=Path, required=True)
    parser.add_argument("--ui-dir", type=Path, default=None)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--allowlist", type=Path, default=None)
    parser.add_argument("--strict", action="store_true")
    parser.add_argument("--skip-media", action="store_true")
    args = parser.parse_args(argv)
    return compile_assets(
        data_dir=args.data_dir,
        lang_dir=args.lang_dir,
        ui_dir=args.ui_dir,
        out_dir=args.out,
        allowlist_path=args.allowlist,
        strict=args.strict,
        skip_media=args.skip_media,
    )


if __name__ == "__main__":
    raise SystemExit(main())
