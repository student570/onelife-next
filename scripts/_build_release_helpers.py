"""Cohesive helpers for build_release.py: validation, Godot templates, archives & manifests.

Strictly zero ``os.environ`` usage; all configuration is passed via explicit arguments.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from onelife_schema import ASSET_SCHEMA_VERSION, PROTOCOL_VERSION

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from release_verify import AssetSummary  # noqa: E402

CLIENT_STAGE_ITEMS: tuple[str, ...] = (
    "client_catalog.msgpack",
    "client_animations.msgpack",
    "manifest.json",
    "atlases",
    "audio",
    "ground",
    "ui",
)
REQUIRED_STAGE_ITEMS: tuple[str, ...] = (
    "client_catalog.msgpack",
    "client_animations.msgpack",
)
PLATFORM_SLUGS: dict[str, str] = {
    "Linux/X11": "linux-x86_64",
    "Windows Desktop": "windows-x86_64",
}
KEEP_IMPORT_EXTS: frozenset[str] = frozenset(
    {".png", ".svg", ".wav", ".ogg", ".ttf", ".ttc", ".otf"}
)
KEEP_IMPORT_SIDECAR: str = '[remap]\n\nimporter="keep"\n'
_REPRODUCIBLE_ZIP_DATE: tuple[int, int, int, int, int, int] = (1980, 1, 1, 0, 0, 0)
_SAFE_VERSION_RE = re.compile(r"^[A-Za-z0-9._-]+$")


def default_templates_dir() -> Path:
    if sys.platform == "win32":
        return Path.home() / "AppData" / "Roaming" / "Godot" / "export_templates"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Godot" / "export_templates"
    return Path.home() / ".local" / "share" / "godot" / "export_templates"


def validate_version(version: str) -> str:
    cleaned = version.strip()
    if not cleaned or cleaned == "." or ".." in cleaned or not _SAFE_VERSION_RE.match(cleaned):
        raise ValueError(
            f"Invalid --version {version!r}: must match ^[A-Za-z0-9._-]+$ without '..'"
        )
    return cleaned


def validate_ws_url(url: str) -> str:
    cleaned = url.strip()
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"ws", "wss"} or not parsed.netloc:
        raise ValueError(
            f"Invalid --default-ws-url {url!r}: must be a ws:// or wss:// URL with host"
        )
    return cleaned


def paths_overlap(path_a: Path, path_b: Path) -> bool:
    a = path_a.resolve()
    b = path_b.resolve()
    return a == b or a in b.parents or b in a.parents


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def find_godot_bin(explicit: Path | None) -> Path:
    if explicit is not None:
        resolved = explicit.resolve()
        if not resolved.is_file():
            raise FileNotFoundError(f"Godot binary not found: {resolved}")
        return resolved

    candidates = (
        ("godot.exe", "godot4.exe", "godot", "godot4")
        if sys.platform == "win32"
        else ("godot", "godot4")
    )
    for name in candidates:
        found = shutil.which(name)
        if found:
            return Path(found).resolve()

    extra_paths: list[Path] = [Path.home() / ".local" / "bin" / "godot"]
    if sys.platform == "darwin":
        extra_paths.insert(0, Path("/Applications/Godot.app/Contents/MacOS/Godot"))
    elif sys.platform == "win32":
        extra_paths.append(Path.home() / "scoop" / "shims" / "godot.exe")

    for candidate in extra_paths:
        resolved = candidate.resolve()
        if resolved.is_file():
            return resolved
    raise FileNotFoundError("Godot 4 binary not found in PATH or standard install locations")


def godot_template_tag(godot_bin: Path) -> str:
    proc = subprocess.run(  # noqa: S603
        [str(godot_bin), "--version"], capture_output=True, text=True, timeout=15
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Godot --version failed (rc={proc.returncode}): {proc.stderr.strip()}")
    raw = proc.stdout.strip()
    m = re.match(r"^(\d+\.\d+(?:\.\d+)?\.(?:stable|rc\d*|beta\d*|alpha\d*))", raw)
    if m is None:
        raise ValueError(f"Unrecognized Godot version string: {raw!r}")
    return m.group(1)


def check_export_template(preset: str, godot_bin: Path, templates_root: Path) -> Path:
    """Verify the Godot export template required for preset exists."""
    tag = godot_template_tag(godot_bin)
    template_dir = templates_root.resolve() / tag
    filename = "linux_release.x86_64" if preset == "Linux/X11" else "windows_release_x86_64.exe"
    tpl = template_dir / filename
    if not tpl.is_file():
        raise FileNotFoundError(
            f"Missing Godot export template '{tpl}' for preset '{preset}'. "
            f"Install Godot {tag} Export Templates into '{template_dir}' "
            f"(Editor -> Manage Export Templates -> Download and Install)."
        )
    return tpl


def normalize_tarinfo(info: tarfile.TarInfo) -> tarfile.TarInfo:
    info.uid = 0
    info.gid = 0
    info.uname = ""
    info.gname = ""
    info.mtime = 0
    if info.isfile():
        info.mode = 0o755 if (info.mode & 0o111) else 0o644
    elif info.isdir():
        info.mode = 0o755
    return info


def archive_paths(
    files_with_arcnames: list[tuple[Path, str]], archive_path: Path, preset: str
) -> Path:
    """Write a deterministic .zip or .tar.gz archive (sorted entries, zeroed metadata)."""
    archive_path.parent.mkdir(parents=True, exist_ok=True)
    ordered = sorted(files_with_arcnames, key=lambda item: item[1])
    if preset == "Windows Desktop" or archive_path.suffix == ".zip":
        with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for src, arcname in ordered:
                mode = 0o755 if os.access(src, os.X_OK) else 0o644
                zi = zipfile.ZipInfo(filename=arcname, date_time=_REPRODUCIBLE_ZIP_DATE)
                zi.compress_type = zipfile.ZIP_DEFLATED
                zi.external_attr = (stat.S_IFREG | mode) << 16
                zf.writestr(zi, src.read_bytes())
    else:
        with (
            archive_path.open("wb") as raw_fh,
            gzip.GzipFile(filename="", mode="wb", fileobj=raw_fh, mtime=0) as gz_fh,
            tarfile.open(fileobj=gz_fh, mode="w") as tf,
        ):
            for src, arcname in ordered:
                tf.add(src, arcname=arcname, filter=normalize_tarinfo)
    return archive_path


def write_manifest_and_sums(
    output_dir: Path,
    *,
    version: str,
    preset: str,
    mode: str,
    r2_prefix: str,
    summary: AssetSummary,
    artifact_paths: list[Path],
) -> tuple[Path, Path]:
    """Write release_manifest.json and SHA256SUMS.txt for Cloudflare R2 distribution."""
    output_dir.mkdir(parents=True, exist_ok=True)
    artifacts: list[dict[str, Any]] = []
    sum_lines: list[str] = []
    for path in artifact_paths:
        digest = sha256_file(path)
        rel_name = path.relative_to(output_dir).as_posix()
        artifacts.append(
            {
                "filename": rel_name,
                "bytes": path.stat().st_size,
                "sha256": digest,
                "r2_key": f"{r2_prefix}/{rel_name}",
            }
        )
        sum_lines.append(f"{digest}  {rel_name}")

    manifest = {
        "release_version": version,
        "protocol_version": PROTOCOL_VERSION,
        "asset_schema_version": ASSET_SCHEMA_VERSION,
        "data_version": summary.data_version,
        "preset": preset,
        "mode": mode,
        "r2_prefix": r2_prefix,
        "assets_summary": {
            "base_objects": summary.base_object_count,
            "atlas_pages": summary.atlas_page_count,
            "ground_textures": summary.ground_texture_count,
            "sounds": summary.sound_count,
        },
        "artifacts": artifacts,
    }
    manifest_path = output_dir / "release_manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    sums_path = output_dir / "SHA256SUMS.txt"
    sums_path.write_text("\n".join(sum_lines) + ("\n" if sum_lines else ""), encoding="utf-8")
    return manifest_path, sums_path


def write_update_manifest(
    output_dir: Path,
    *,
    version: str,
    min_compatible_version: str,
    engine_version: str,
    preset: str,
    r2_prefix: str,
    r2_public_base_url: str,
    summary: AssetSummary,
    assets_dir: Path,
    pck_path: Path | None = None,
    full_package_filename: str = "",
    changelog: list[str] | None = None,
) -> Path:
    """Write Cloudflare R2 incremental update_manifest.json with per-file SHA-256 hashes."""
    output_dir.mkdir(parents=True, exist_ok=True)
    base_url = r2_public_base_url.rstrip("/")
    platform_key = "windows" if preset == "Windows Desktop" else "linux"

    def _join_url(r2_key: str) -> str:
        return f"{base_url}/{r2_key}" if base_url else r2_key

    platform_entry: dict[str, Any] = {}
    if pck_path is not None and pck_path.is_file():
        pck_rel = pck_path.relative_to(output_dir).as_posix()
        pck_key = f"{r2_prefix}/{pck_rel}"
        platform_entry["pck"] = {
            "path": "OneLifeNext.pck",
            "filename": pck_rel,
            "size": pck_path.stat().st_size,
            "sha256": sha256_file(pck_path),
            "r2_key": pck_key,
            "url": _join_url(pck_key),
        }
    if full_package_filename:
        full_key = f"{r2_prefix}/{full_package_filename}"
        platform_entry["full_package_url"] = _join_url(full_key)

    asset_files: list[Path] = []
    for stage_item in CLIENT_STAGE_ITEMS:
        candidate = assets_dir / stage_item
        if candidate.is_file():
            asset_files.append(candidate)
        elif candidate.is_dir():
            asset_files.extend(p for p in candidate.rglob("*") if p.is_file())
    asset_files.sort(key=lambda p: p.relative_to(assets_dir).as_posix())

    asset_entries: list[dict[str, Any]] = []
    for asset_file in asset_files:
        rel = asset_file.relative_to(assets_dir).as_posix()
        digest = sha256_file(asset_file)
        r2_key = f"assets/blobs/{digest[:2]}/{digest}"
        asset_entries.append(
            {
                "path": rel,
                "size": asset_file.stat().st_size,
                "sha256": digest,
                "r2_key": r2_key,
                "url": _join_url(r2_key),
            }
        )

    update_manifest = {
        "schema_version": 1,
        "client_version": version,
        "min_compatible_version": min_compatible_version,
        "protocol_version": PROTOCOL_VERSION,
        "asset_schema_version": ASSET_SCHEMA_VERSION,
        "data_version": summary.data_version,
        "engine_version": engine_version,
        "r2_public_base_url": base_url,
        "changelog": list(changelog or []),
        "platforms": {platform_key: platform_entry},
        "assets": asset_entries,
    }
    out_path = output_dir / "update_manifest.json"
    out_path.write_text(
        json.dumps(update_manifest, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return out_path
