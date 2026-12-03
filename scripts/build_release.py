"""Reproducible Phase 4B client release preflight, isolated export, and manifest generator.

Strictly zero ``os.environ`` usage; all configuration is passed via CLI flags.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import msgspec

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from _build_release_helpers import (  # noqa: E402
    CLIENT_STAGE_ITEMS,
    PLATFORM_SLUGS,
    REQUIRED_STAGE_ITEMS,
    check_export_template,
    write_manifest_and_sums,
    write_update_manifest,
)
from _build_release_helpers import (  # noqa: E402
    KEEP_IMPORT_EXTS as _KEEP_IMPORT_EXTS,
)
from _build_release_helpers import (  # noqa: E402
    KEEP_IMPORT_SIDECAR as _KEEP_IMPORT_SIDECAR,
)
from _build_release_helpers import (  # noqa: E402
    archive_paths as _archive_paths,
)
from _build_release_helpers import (  # noqa: E402
    default_templates_dir as _default_templates_dir,
)
from _build_release_helpers import (  # noqa: E402
    find_godot_bin as _find_godot_bin,
)
from _build_release_helpers import (  # noqa: E402
    godot_template_tag as _godot_template_tag,
)
from _build_release_helpers import (  # noqa: E402
    normalize_tarinfo as _normalize_tarinfo,
)
from _build_release_helpers import (  # noqa: E402
    paths_overlap as _paths_overlap,
)
from _build_release_helpers import (  # noqa: E402
    sha256_file as _sha256_file,
)
from _build_release_helpers import (  # noqa: E402
    validate_version as _validate_version,
)
from _build_release_helpers import (  # noqa: E402
    validate_ws_url as _validate_ws_url,
)
from release_verify import (  # noqa: E402
    PRESET_PLATFORMS,
    scan_forbidden_files,
    validate_client_assets,
    validate_export_presets,
    verify_pck_contents,
)

__all__ = [
    "CLIENT_STAGE_ITEMS",
    "PLATFORM_SLUGS",
    "REQUIRED_STAGE_ITEMS",
    "_archive_paths",
    "_default_templates_dir",
    "_find_godot_bin",
    "_godot_template_tag",
    "_normalize_tarinfo",
    "_paths_overlap",
    "_sha256_file",
    "_validate_version",
    "_validate_ws_url",
    "check_export_template",
    "main",
    "prepare_export_workspace",
    "stage_client_assets",
    "write_manifest_and_sums",
    "write_update_manifest",
]


def stage_client_assets(source_dir: Path, staging_dir: Path) -> Path:
    """Copy only allowlisted client assets from a compiled bundle dir into staging_dir."""
    src_res = source_dir.resolve()
    dst_res = staging_dir.resolve()
    if not src_res.is_dir():
        raise FileNotFoundError(f"Source bundle dir not found: {src_res}")
    if _paths_overlap(src_res, dst_res):
        raise ValueError(
            f"Refusing to stage: source_dir ({src_res}) and staging_dir ({dst_res}) overlap"
        )
    for req in REQUIRED_STAGE_ITEMS:
        if not (src_res / req).is_file():
            raise FileNotFoundError(f"Required client asset missing in {src_res}: {req}")

    if dst_res.exists():
        shutil.rmtree(dst_res)
    dst_res.mkdir(parents=True, exist_ok=True)
    for item in CLIENT_STAGE_ITEMS:
        src = src_res / item
        if not src.exists():
            continue
        dst = dst_res / item
        if src.is_dir():
            shutil.copytree(src, dst)
        else:
            shutil.copy2(src, dst)
    return dst_res


def prepare_export_workspace(
    client_dir: Path,
    assets_dir: Path,
    workspace_dir: Path,
    *,
    default_ws_url: str | None = None,
    update_manifest_url: str | None = None,
    client_version: str | None = None,
) -> Path:
    """Create an isolated Godot export workspace with assets & importer='keep' sidecars."""
    src_client = client_dir.resolve()
    src_assets = assets_dir.resolve()
    ws = workspace_dir.resolve()
    if _paths_overlap(src_client, ws) or _paths_overlap(src_assets, ws):
        raise ValueError(
            f"Refusing to prepare workspace: workspace_dir ({ws}) overlaps client or assets dir"
        )
    validated_ws_url = _validate_ws_url(default_ws_url) if default_ws_url is not None else None
    if ws.exists():
        shutil.rmtree(ws)

    def _ignore_dev(_dir: str, names: list[str]) -> set[str]:
        cur = Path(_dir).resolve()
        ignored: set[str] = {".godot", "__pycache__", ".git"}
        if cur == src_client:
            ignored.update({"tests", "assets"})
        if cur == src_client / "addons":
            ignored.add("onelife_tools")
        return ignored & set(names)

    shutil.copytree(src_client, ws, ignore=_ignore_dev)
    shutil.copytree(src_assets, ws / "assets")
    if validated_ws_url is not None:
        endpoint_file = ws / "assets" / "client_endpoint.txt"
        endpoint_file.write_text(validated_ws_url + "\n", encoding="utf-8")
    cfg_payload: dict[str, str] = {}
    if update_manifest_url is not None and update_manifest_url.strip():
        cfg_payload["update_manifest_url"] = update_manifest_url.strip()
    if client_version is not None and client_version.strip():
        cfg_payload["client_version"] = client_version.strip()
    if cfg_payload:
        cfg_file = ws / "assets" / "client_config.json"
        cfg_file.write_text(
            json.dumps(cfg_payload, indent=2) + "\n",
            encoding="utf-8",
        )
    leaks = scan_forbidden_files(ws, label="export_workspace")
    if leaks:
        raise ValueError("; ".join(leaks))

    for p in sorted((ws / "assets").rglob("*")):
        if p.is_file() and p.suffix.lower() in _KEEP_IMPORT_EXTS:
            sidecar = Path(f"{p}.import")
            sidecar.write_text(_KEEP_IMPORT_SIDECAR, encoding="utf-8")
    return ws


def _run_export(
    args: argparse.Namespace,
    client_dir: Path,
    assets_dir: Path,
    output_dir: Path,
) -> tuple[int, list[Path]]:
    try:
        godot_bin = _find_godot_bin(args.godot_bin)
        check_export_template(args.preset, godot_bin, args.templates_dir)
    except (FileNotFoundError, OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as exc:
        print(f"[EXPORT TEMPLATE ERROR] {exc}")
        return 2, []

    output_dir.mkdir(parents=True, exist_ok=True)
    if args.export_pack_only:
        out_file = (output_dir / f"OneLifeNext-{args.version}.pck").resolve()
        flag = "--export-pack"
    elif args.preset == "Windows Desktop":
        out_file = (output_dir / f"OneLifeNext-{args.version}.exe").resolve()
        flag = "--export-release"
    else:
        out_file = (output_dir / f"OneLifeNext-{args.version}.x86_64").resolve()
        flag = "--export-release"

    with tempfile.TemporaryDirectory(prefix="onelife_export_") as tmp:
        try:
            r2_base = str(getattr(args, "r2_public_url", "") or "").strip().rstrip("/")
            manifest_url = f"{r2_base}/updates/update_manifest.json" if r2_base else None
            ws = prepare_export_workspace(
                client_dir,
                assets_dir,
                Path(tmp) / "client_ws",
                default_ws_url=args.default_ws_url,
                update_manifest_url=manifest_url,
                client_version=args.version,
            )
        except (FileNotFoundError, ValueError, OSError) as exc:
            print(f"[SECURITY ERROR] {exc}")
            return 1, []

        try:
            imp_proc = subprocess.run(  # noqa: S603
                [str(godot_bin), "--headless", "--path", str(ws), "--import"],
                capture_output=True,
                text=True,
                timeout=180,
            )
        except subprocess.TimeoutExpired:
            print("[EXPORT ERROR] Godot --import timed out after 180s")
            return 1, []
        except OSError as exc:
            print(f"[EXPORT ERROR] Failed to launch Godot --import ({godot_bin}): {exc}")
            return 1, []
        if imp_proc.returncode != 0:
            print(f"[EXPORT ERROR] --import failed ({imp_proc.returncode}):\n{imp_proc.stderr}")
            return 1, []

        try:
            proc = subprocess.run(  # noqa: S603
                [str(godot_bin), "--headless", "--path", str(ws), flag, args.preset, str(out_file)],
                capture_output=True,
                text=True,
                timeout=180,
            )
        except subprocess.TimeoutExpired:
            print(f"[EXPORT ERROR] Godot {flag} timed out after 180s")
            return 1, []
        except OSError as exc:
            print(f"[EXPORT ERROR] Failed to launch Godot {flag} ({godot_bin}): {exc}")
            return 1, []
        if proc.returncode != 0 or not out_file.is_file():
            err_msg = f"[EXPORT ERROR] Godot export failed ({proc.returncode}):"
            print(f"{err_msg}\n{proc.stdout}\n{proc.stderr}")
            return 1, []

    pck_candidate = out_file if out_file.suffix == ".pck" else out_file.with_suffix(".pck")
    if not pck_candidate.is_file():
        print(f"[PCK ERROR] Expected .pck not generated: {pck_candidate}")
        return 1, []
    try:
        verify_pck_contents(pck_candidate)
    except ValueError as exc:
        print(f"[PCK ERROR] {exc}")
        return 1, []

    artifacts: list[Path] = [out_file]
    if pck_candidate != out_file:
        artifacts.append(pck_candidate)
    if args.archive:
        ext = "zip" if args.preset == "Windows Desktop" else "tar.gz"
        slug = PLATFORM_SLUGS[args.preset]
        arch_path = output_dir / f"OneLifeNext-{args.version}-{slug}.{ext}"
        pairs = [(p, p.name) for p in artifacts]
        artifacts.append(_archive_paths(pairs, arch_path, args.preset))
    return 0, artifacts


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="OneLife-Next Phase 4B release builder & security gate")
    p.add_argument("--version", default="0.4.0", help="Release version tag")
    p.add_argument("--assets-dir", type=Path, required=True, help="Client-only assets dir")
    p.add_argument("--stage-from", type=Path, default=None, help="Optional compiled dist dir")
    p.add_argument("--output-dir", type=Path, required=True, help="Release output dir")
    p.add_argument(
        "--client-dir", type=Path, default=Path(__file__).resolve().parents[1] / "client"
    )
    p.add_argument("--preset", default="Linux/X11", choices=tuple(PRESET_PLATFORMS))
    p.add_argument("--godot-bin", type=Path, default=None, help="Path to Godot 4.3 binary")
    p.add_argument(
        "--templates-dir",
        type=Path,
        default=_default_templates_dir(),
    )
    p.add_argument("--check-only", action="store_true", help="Preflight & manifest only")
    p.add_argument("--export", action="store_true", help="Run Godot headless release export")
    p.add_argument("--export-pack-only", action="store_true", help="Export .pck via --export-pack")
    p.add_argument("--archive", action="store_true", help="Create .tar.gz/.zip archive")
    p.add_argument(
        "--default-ws-url",
        default=None,
        help="Optional default ws:///wss:// URL written to assets/client_endpoint.txt",
    )
    p.add_argument(
        "--r2-public-url",
        default="",
        help="Public Cloudflare R2 base URL for incremental update_manifest.json",
    )
    p.add_argument(
        "--min-client-version",
        default=None,
        help="Minimum compatible client version (defaults to --version)",
    )
    p.add_argument(
        "--engine-version",
        default="4.3-stable",
        help="Target Godot engine version string for update_manifest.json",
    )
    p.add_argument(
        "--changelog",
        action="append",
        default=[],
        help="Changelog bullet line (repeatable) embedded in update_manifest.json",
    )
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    if args.check_only and (args.export or args.export_pack_only):
        print("[ARG ERROR] --check-only cannot be combined with --export or --export-pack-only")
        return 1

    try:
        args.version = _validate_version(args.version)
    except ValueError as exc:
        print(f"[ARG ERROR] {exc}")
        return 1

    if args.default_ws_url is not None:
        try:
            _validate_ws_url(args.default_ws_url)
        except ValueError as exc:
            print(f"[ARG ERROR] {exc}")
            return 1

    client_dir = args.client_dir.resolve()
    assets_dir = args.assets_dir.resolve()
    output_dir = args.output_dir.resolve()

    if _paths_overlap(assets_dir, output_dir):
        print(
            f"[ASSET ERROR] --assets-dir ({assets_dir}) and --output-dir ({output_dir}) "
            "must not overlap or nest inside each other"
        )
        return 1

    if args.stage_from is not None:
        try:
            stage_client_assets(args.stage_from, assets_dir)
        except (FileNotFoundError, ValueError, OSError) as exc:
            print(f"[STAGE ERROR] {exc}")
            return 1

    preset_errors = validate_export_presets(
        client_dir / "export_presets.cfg",
        client_dir / "project.godot",
    )
    if preset_errors:
        for err in preset_errors:
            print(f"[PRESET ERROR] {err}")
        return 1

    forbidden = scan_forbidden_files(assets_dir, label="assets_dir")
    forbidden.extend(scan_forbidden_files(output_dir, label="output_dir"))
    forbidden.extend(scan_forbidden_files(client_dir, label="client_dir", allow_onelife_tools=True))
    if forbidden:
        for hit in forbidden:
            print(f"[SECURITY ERROR] {hit}")
        return 1

    try:
        summary = validate_client_assets(assets_dir)
    except (FileNotFoundError, ValueError, msgspec.MsgspecError) as exc:
        print(f"[ASSET ERROR] {exc}")
        return 1

    mode = "export" if (args.export or args.export_pack_only) else "check-only"
    artifact_paths: list[Path] = []
    if mode == "export":
        rc, artifact_paths = _run_export(args, client_dir, assets_dir, output_dir)
        if rc != 0:
            return rc
        r2_prefix = f"releases/{args.version}/{PLATFORM_SLUGS[args.preset]}"
    else:
        r2_prefix = f"releases/{args.version}/assets"
        if args.archive:
            ext = "zip" if args.preset == "Windows Desktop" else "tar.gz"
            arch = output_dir / f"onelife-next-client-assets-{args.version}.{ext}"
            pairs = [
                (p, p.relative_to(assets_dir).as_posix())
                for p in sorted(assets_dir.rglob("*"))
                if p.is_file()
            ]
            artifact_paths.append(_archive_paths(pairs, arch, args.preset))
        else:
            output_dir.mkdir(parents=True, exist_ok=True)
            for rel in ("client_catalog.msgpack", "client_animations.msgpack"):
                dst = output_dir / rel
                shutil.copy2(assets_dir / rel, dst)
                artifact_paths.append(dst)

    manifest_path, sums_path = write_manifest_and_sums(
        output_dir,
        version=args.version,
        preset=args.preset,
        mode=mode,
        r2_prefix=r2_prefix,
        summary=summary,
        artifact_paths=artifact_paths,
    )
    pck_found = next((ap for ap in artifact_paths if ap.suffix == ".pck"), None)
    arch_found = next(
        (ap.name for ap in artifact_paths if ap.name.endswith((".zip", ".tar.gz"))),
        "",
    )
    update_manifest_path = write_update_manifest(
        output_dir,
        version=args.version,
        min_compatible_version=args.min_client_version or args.version,
        engine_version=args.engine_version,
        preset=args.preset,
        r2_prefix=r2_prefix,
        r2_public_base_url=args.r2_public_url,
        summary=summary,
        assets_dir=assets_dir,
        pck_path=pck_found,
        full_package_filename=arch_found,
        changelog=list(args.changelog),
    )
    print(
        f"[RELEASE OK] mode={mode} manifest={manifest_path} "
        f"update_manifest={update_manifest_path} sums={sums_path}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
