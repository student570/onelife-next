"""CLI entrypoint `onelife-compile-assets` for Phase 1.5 split asset compilation."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any, cast

from onelife_schema.assets import I18nBundle

from onelife_asset_compiler.expanders.object_expander import expand_objects
from onelife_asset_compiler.expanders.transition_expander import expand_transitions
from onelife_asset_compiler.packers.atlas_packer import PADDING, pack_texture_atlases
from onelife_asset_compiler.packers.audio_transcoder import (
    inventory_sound_ids,
    transcode_audio_assets,
)
from onelife_asset_compiler.packers.bundle_writer import write_compiled_bundle
from onelife_asset_compiler.parsers.animations_parser import load_all_animations
from onelife_asset_compiler.parsers.categories_parser import load_all_categories
from onelife_asset_compiler.parsers.i18n_parser import load_i18n_bundle
from onelife_asset_compiler.parsers.objects_parser import (
    load_all_objects,
    load_content_settings,
)
from onelife_asset_compiler.parsers.sprites_parser import load_all_sprites
from onelife_asset_compiler.parsers.transitions_parser import load_all_transitions
from onelife_asset_compiler.parsers.tutorial_maps_parser import load_tutorial_maps
from onelife_asset_compiler.validators.integrity_validator import (
    load_quirks_allowlist,
    validate_assets,
)


def _resolve_git_dir(repo_dir: Path) -> Path | None:
    dot_git = repo_dir / ".git"
    if dot_git.is_dir():
        return dot_git
    if dot_git.is_file():
        text = dot_git.read_text(encoding="utf-8").strip()
        if text.startswith("gitdir:"):
            raw_target = text[len("gitdir:") :].strip()
            target = Path(raw_target)
            if not target.is_absolute():
                target = (repo_dir / target).resolve()
            if target.is_dir():
                return target
    return None


def _resolve_git_commondir(git_dir: Path) -> Path:
    commondir_file = git_dir / "commondir"
    if commondir_file.is_file():
        raw_common = commondir_file.read_text(encoding="utf-8").strip()
        if raw_common:
            common = Path(raw_common)
            if not common.is_absolute():
                common = (git_dir / common).resolve()
            if common.is_dir():
                return common
    return git_dir


def _read_git_commit(repo_dir: Path) -> str:
    try:
        git_dir = _resolve_git_dir(repo_dir)
        if git_dir is None:
            return "unknown"
        head_file = git_dir / "HEAD"
        if not head_file.is_file():
            return "unknown"
        head_text = head_file.read_text(encoding="utf-8").strip()
        if head_text.startswith("ref: "):
            target_ref = head_text[5:].strip()
            common_dir = _resolve_git_commondir(git_dir)
            for base_dir in (git_dir, common_dir):
                ref_path = base_dir / target_ref
                if ref_path.is_file():
                    return ref_path.read_text(encoding="utf-8").strip() or "unknown"
            for base_dir in (git_dir, common_dir):
                packed = base_dir / "packed-refs"
                if packed.is_file():
                    for line in packed.read_text(encoding="utf-8").splitlines():
                        if not line.startswith("#") and not line.startswith("^") and " " in line:
                            sha, ref = line.split(" ", 1)
                            if ref.strip() == target_ref:
                                return sha.strip() or "unknown"
            return "unknown"
        return head_text or "unknown"
    except (OSError, UnicodeDecodeError):
        return "unknown"


def _read_data_version(data_dir: Path) -> int:
    ver_file = data_dir / "dataVersionNumber.txt"
    if not ver_file.is_file():
        raise ValueError(f"Missing required dataVersionNumber.txt: {ver_file}")
    raw = ver_file.read_text(encoding="utf-8").strip()
    try:
        ver = int(raw)
    except ValueError as exc:
        raise ValueError(
            f"Invalid dataVersionNumber.txt value {raw!r}: must be positive int"
        ) from exc
    if ver <= 0:
        raise ValueError(f"Invalid dataVersionNumber.txt value {ver}: must be > 0")
    return ver


def _contains_cjk(text: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" or "\u3400" <= ch <= "\u4dbf" for ch in text)


def _compute_zh_coverage(objects_chinese: dict[int, str]) -> tuple[int, int, float]:
    total = len(objects_chinese)
    if total == 0:
        return 0, 0, 0.0
    cjk_count = sum(1 for name in objects_chinese.values() if _contains_cjk(name))
    pct = round((cjk_count / total) * 100.0, 2)
    return cjk_count, total, pct


def _print_truncated(prefix: str, items: list[str] | tuple[str, ...], limit: int) -> None:
    for item in items[:limit]:
        print(f"[{prefix}] {item}", file=sys.stderr)
    total = len(items)
    if total > limit:
        omitted = total - limit
        print(f"[{prefix}] ... ({omitted} more omitted, {total} total)", file=sys.stderr)


def _atomic_swap_dir(staging_dir: Path, out_dir: Path) -> None:
    backup_dir: Path | None = None
    if out_dir.exists() or out_dir.is_symlink():
        backup_dir = Path(tempfile.mkdtemp(prefix=f".{out_dir.name}.backup.", dir=out_dir.parent))
        backup_dir.rmdir()
        os.replace(out_dir, backup_dir)
    try:
        os.replace(staging_dir, out_dir)
    except Exception:
        if (
            backup_dir is not None
            and (backup_dir.exists() or backup_dir.is_symlink())
            and not (out_dir.exists() or out_dir.is_symlink())
        ):
            os.replace(backup_dir, out_dir)
        raise
    if backup_dir is not None and (backup_dir.exists() or backup_dir.is_symlink()):
        if backup_dir.is_dir() and not backup_dir.is_symlink():
            shutil.rmtree(backup_dir, ignore_errors=True)
        else:
            backup_dir.unlink(missing_ok=True)


def _validate_provenance_file(
    provenance_path: Path, data_version: int, source_commit: str
) -> str | None:
    if not provenance_path.is_file():
        return f"Provenance file not found: {provenance_path}"
    try:
        prov_data: Any = json.loads(provenance_path.read_text(encoding="utf-8"))
    except (ValueError, OSError, UnicodeDecodeError) as exc:
        return f"Failed to parse provenance file {provenance_path}: {exc}"
    if not isinstance(prov_data, dict):
        return f"Provenance file {provenance_path} must be a JSON object"
    prov_obj = cast(dict[str, Any], prov_data)
    prov_ver = prov_obj.get("data_version_number")
    if prov_ver is not None:
        if isinstance(prov_ver, bool) or not isinstance(prov_ver, int):
            return f"Provenance data_version_number={prov_ver!r} must be an integer"
        if prov_ver != data_version:
            return f"Provenance data_version_number={prov_ver} != version {data_version}"
    legacy_repos = prov_obj.get("legacy_repositories")
    if legacy_repos is not None:
        if not isinstance(legacy_repos, dict):
            return "Provenance legacy_repositories must be a JSON object"
        data7_meta = cast(dict[str, Any], legacy_repos).get("OneLifeData7")
        if data7_meta is not None:
            if not isinstance(data7_meta, dict):
                return "Provenance legacy_repositories.OneLifeData7 must be a JSON object"
            prov_commit = cast(dict[str, Any], data7_meta).get("commit")
            if prov_commit is not None:
                if not isinstance(prov_commit, str) or not prov_commit.strip():
                    return (
                        f"Provenance OneLifeData7 commit={prov_commit!r} must be a non-empty string"
                    )
                if source_commit != "unknown" and prov_commit.strip() != source_commit:
                    return (
                        f"Provenance OneLifeData7 commit={prov_commit.strip()} "
                        f"!= data_dir commit {source_commit}"
                    )
    return None


def compile_assets(
    *,
    data_dir: Path,
    lang_dir: Path | None,
    ui_dir: Path | None,
    out_dir: Path,
    allowlist_path: Path | None,
    strict: bool,
    skip_media: bool = False,
    provenance_path: Path | None = None,
    audio_encoder: str = "auto",
    no_allowlist: bool = False,
    allow_missing_i18n: bool = False,
    art_overlay_dir: Path | None = None,
    sprites_hd_dir: Path | None = None,
    atlas_size: int | None = None,
    atlas_padding: int = PADDING,
    optimize_png: bool = False,
    ignore_allowlist_metadata: bool = False,
    require_full_redraw_manifest: bool = False,
) -> int:
    try:
        if no_allowlist:
            allowlist = load_quirks_allowlist(None)
        elif allowlist_path is not None:
            allowlist = load_quirks_allowlist(allowlist_path)
        else:
            allowlist = load_quirks_allowlist(None, use_bundled_default=True)
    except (FileNotFoundError, ValueError, OSError) as exc:
        print(f"[FATAL] {exc}", file=sys.stderr)
        return 2

    try:
        data_version = _read_data_version(data_dir)
    except (ValueError, OSError, UnicodeDecodeError) as exc:
        print(f"[FATAL] {exc}", file=sys.stderr)
        return 2

    source_commit = _read_git_commit(data_dir)
    if provenance_path is not None:
        prov_err = _validate_provenance_file(provenance_path, data_version, source_commit)
        if prov_err is not None:
            print(f"[FATAL] {prov_err}", file=sys.stderr)
            return 2

    sprites, spr_err = load_all_sprites(
        data_dir, art_overlay_dir=art_overlay_dir, sprites_hd_dir=sprites_hd_dir
    )
    obj_result = load_all_objects(data_dir)
    authored_objs, ground_heat, obj_err = obj_result
    categories, rev_cats, cat_err = load_all_categories(data_dir)
    authored_trans, tr_err = load_all_transitions(data_dir)
    animations, anim_err = load_all_animations(data_dir)
    i18n, i18n_err = load_i18n_bundle(lang_dir, allow_missing=allow_missing_i18n)
    content_settings, cs_err = load_content_settings(data_dir)

    parse_errors = spr_err + obj_err + cat_err + tr_err + anim_err + i18n_err + cs_err
    if parse_errors:
        _print_truncated("PARSE ERROR", parse_errors, 20)
        return 1

    try:
        sound_ids_present = inventory_sound_ids(data_dir)
        tutorial_maps = load_tutorial_maps(data_dir)
    except (FileNotFoundError, ValueError, OSError) as exc:
        print(f"[PARSE ERROR] {exc}", file=sys.stderr)
        return 1

    expanded_objs = expand_objects(authored_objs)
    trans_bank = expand_transitions(
        authored_trans,
        expanded_objs,
        categories,
        rev_cats,
        allowed_legacy_last_use=allowlist.legacy_last_use_single_use_transitions,
    )
    expanded_trans = tuple(trans_bank.compact())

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
        authored_transitions=authored_trans,
        truncated_slot_parent_ids=obj_result.truncated_slot_parent_ids,
        data_version=data_version,
        source_commit=source_commit,
        allow_missing_i18n=allow_missing_i18n,
        art_overlay_dir=art_overlay_dir,
        sprites_hd_dir=sprites_hd_dir,
        ignore_allowlist_metadata=ignore_allowlist_metadata,
        require_full_redraw_manifest=require_full_redraw_manifest,
    )

    if report.fatal_errors:
        _print_truncated("FATAL", report.fatal_errors, 30)
        return 2

    if strict and report.warnings:
        _print_truncated("STRICT WARN", report.warnings, 30)
        return 3

    effective_i18n = i18n
    if allow_missing_i18n:
        filled_zh = dict(i18n.objects_chinese)
        for oid, obj in authored_objs.items():
            if oid not in filled_zh:
                filled_zh[oid] = obj.tags.base_name
        effective_i18n = I18nBundle(
            english_ui=i18n.english_ui,
            chinese_ui=i18n.chinese_ui,
            objects_chinese=filled_zh,
        )
    zh_cjk_count, zh_total_count, zh_coverage_pct = _compute_zh_coverage(
        effective_i18n.objects_chinese
    )
    if allow_missing_i18n and zh_coverage_pct == 0.0:
        print(
            "[WARN] --allow-missing-i18n enabled with 0.0% Chinese (CJK) coverage "
            f"(0/{zh_total_count} objects); object names fell back to English base_name.",
            file=sys.stderr,
        )

    out_resolved = out_dir.resolve()
    out_resolved.parent.mkdir(parents=True, exist_ok=True)
    staging_dir = Path(
        tempfile.mkdtemp(prefix=f".{out_resolved.name}.staging.", dir=out_resolved.parent)
    )
    try:
        sound_assets, _, music_assets = transcode_audio_assets(
            data_dir,
            staging_dir,
            skip_transcode=skip_media,
            audio_encoder=audio_encoder,
            art_overlay_dir=art_overlay_dir,
        )
        if skip_media:
            atlas_entries = {}
            atlas_pages: tuple[str, ...] = ()
            ground_textures: dict[str, str] = {}
        else:
            atlas_entries, atlas_pages, ground_textures = pack_texture_atlases(
                data_dir,
                sprites,
                staging_dir,
                ui_dir=ui_dir,
                art_overlay_dir=art_overlay_dir,
                sprites_hd_dir=sprites_hd_dir,
                atlas_size=atlas_size,
                padding=atlas_padding,
                optimize_png=optimize_png,
            )

        manifest = write_compiled_bundle(
            staging_dir,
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
            i18n=effective_i18n,
            quirks_applied=len(report.quirks_applied),
            content_settings=content_settings,
            music=music_assets,
            tutorial_maps=tutorial_maps,
        )

        stats_payload: dict[str, Any] = dict(report.stats)
        stats_payload["zh_coverage_pct"] = zh_coverage_pct
        stats_payload["zh_cjk_objects"] = zh_cjk_count
        stats_payload["zh_total_objects"] = zh_total_count
        report_payload = {
            "data_version": manifest.data_version,
            "source_commit": manifest.source_commit,
            "counts": manifest.counts,
            "zh_coverage_pct": zh_coverage_pct,
            "stats": stats_payload,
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
        (staging_dir / "compile_report.json").write_text(
            json.dumps(report_payload, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        _atomic_swap_dir(staging_dir, out_resolved)
    except Exception:
        shutil.rmtree(staging_dir, ignore_errors=True)
        raise

    print(
        f"[OK] Compiled v{manifest.data_version}: "
        f"{manifest.counts['authored_objects']}->{manifest.counts['expanded_objects']} objs, "
        f"{manifest.counts['authored_transitions']}->"
        f"{manifest.counts['expanded_transitions']} trans, "
        f"{manifest.counts['atlas_pages']} atlases, "
        f"{manifest.counts['ground_textures']} ground PNGs, "
        f"{manifest.counts['sounds']} sounds, {manifest.counts['music']} music, "
        f"{manifest.quirks_applied} allowlisted quirks."
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="OneLifeData7 offline asset compiler")
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--art-overlay-dir", type=Path, default=None)
    parser.add_argument("--sprites-hd-dir", type=Path, default=None)
    parser.add_argument("--lang-dir", type=Path, default=None)
    parser.add_argument("--ui-dir", type=Path, default=None)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--allowlist", type=Path, default=None)
    parser.add_argument("--no-allowlist", action="store_true")
    parser.add_argument("--ignore-allowlist-metadata", action="store_true")
    parser.add_argument("--require-full-redraw-manifest", action="store_true")
    parser.add_argument("--allow-missing-i18n", action="store_true")
    parser.add_argument("--provenance", type=Path, default=None)
    parser.add_argument(
        "--audio-encoder",
        choices=("auto", "oggenc", "ffmpeg", "wav"),
        default="auto",
    )
    parser.add_argument("--atlas-size", type=int, default=None)
    parser.add_argument("--atlas-padding", type=int, default=PADDING)
    parser.add_argument("--optimize-png", action="store_true")
    parser.add_argument("--strict", action="store_true")
    parser.add_argument("--skip-media", action="store_true")
    args = parser.parse_args(argv)
    if args.lang_dir is None and not args.allow_missing_i18n:
        parser.error("--lang-dir is required unless --allow-missing-i18n is set")
    return compile_assets(
        data_dir=args.data_dir,
        lang_dir=args.lang_dir,
        ui_dir=args.ui_dir,
        out_dir=args.out,
        allowlist_path=args.allowlist,
        strict=args.strict,
        skip_media=args.skip_media,
        provenance_path=args.provenance,
        audio_encoder=args.audio_encoder,
        no_allowlist=args.no_allowlist,
        allow_missing_i18n=args.allow_missing_i18n,
        art_overlay_dir=args.art_overlay_dir,
        sprites_hd_dir=args.sprites_hd_dir,
        atlas_size=args.atlas_size,
        atlas_padding=args.atlas_padding,
        optimize_png=args.optimize_png,
        ignore_allowlist_metadata=args.ignore_allowlist_metadata,
        require_full_redraw_manifest=args.require_full_redraw_manifest,
    )


if __name__ == "__main__":
    raise SystemExit(main())
