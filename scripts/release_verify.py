"""Phase 4B release verification: preset/asset validation, leak scanning & Godot 4 PCK v2 parser.

Strictly zero ``os.environ`` usage.
"""

from __future__ import annotations

import configparser
import fnmatch
import re
import struct
from dataclasses import dataclass
from pathlib import Path

import msgspec
from onelife_schema import (
    CLIENT_ANIMATIONS_SCHEMA_VERSION,
    CLIENT_CATALOG_SCHEMA_VERSION,
    ClientAnimationsBundle,
    ClientCatalogBundle,
)

PRESET_PLATFORMS: dict[str, str] = {
    "Linux/X11": "Linux",
    "Windows Desktop": "Windows Desktop",
}
REQUIRED_INCLUDES: tuple[str, ...] = (
    "*.msgpack",
    "*.png",
    "*.svg",
    "*.wav",
    "*.ogg",
    "*.ttc",
    "*.ttf",
    "*.otf",
    "assets/manifest.json",
    "assets/client_endpoint.txt",
    "assets/client_config.json",
)
REQUIRED_EXCLUDES: tuple[str, ...] = (
    "addons/onelife_tools/*",
    "tests/*",
    "*server_world*",
    "*.md",
    "*.py",
    "*.sqlite*",
    "*.tsv",
    ".env",
    ".env.*",
    "*.db",
)
_ABS_PATH_RE = re.compile(r"(/home/|/Users/|(?<![A-Za-z0-9_])[A-Za-z]:[/\\])")
_PCK_MAGIC = b"GDPC"
_PCK_V2_FIXED_HEADER_FMT = "<IIIIIIQ16II"
_PCK_V2_FIXED_HEADER_SIZE = struct.calcsize(_PCK_V2_FIXED_HEADER_FMT)
_PCK_ENTRY_META_FMT = "<QQ16sI"
_PCK_ENTRY_META_SIZE = struct.calcsize(_PCK_ENTRY_META_FMT)
_SECRET_EXTS: tuple[str, ...] = (".pem", ".key", ".token", ".p12", ".pfx")
_FONT_EXTS: tuple[str, ...] = (".ttf", ".otf", ".ttc")


@dataclass(frozen=True)
class AssetSummary:
    """Validated metadata extracted from client_catalog & client_animations."""

    data_version: int
    catalog_schema_version: int
    animations_schema_version: int
    atlas_page_count: int
    ground_texture_count: int
    sound_count: int
    base_object_count: int
    music_count: int = 0


def _parse_filter_tokens(raw: str) -> set[str]:
    cleaned = raw.strip().strip('"')
    return {tok.strip() for tok in cleaned.split(",") if tok.strip()}


def _has_cjk(text: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" or "\u3400" <= ch <= "\u4dbf" for ch in text)


def _has_enabled_editor_plugins(proj_text: str) -> bool:
    in_section = False
    lines = proj_text.splitlines()
    idx = 0
    while idx < len(lines):
        line = lines[idx].strip()
        idx += 1
        if not line or line.startswith(";"):
            continue
        if line.startswith("[") and line.endswith("]"):
            in_section = line == "[editor_plugins]"
            continue
        if not in_section:
            continue
        key, sep, val = line.partition("=")
        if not sep or key.strip() != "enabled":
            continue
        val = val.strip()
        while val.startswith("PackedStringArray(") and not val.endswith(")") and idx < len(lines):
            val += lines[idx].strip()
            idx += 1
        m = re.match(r"^PackedStringArray\((.*)\)$", val)
        if m is not None:
            if m.group(1).strip():
                return True
        elif val and val not in {"[]", '""', "''"}:
            return True
    return False


def _match_forbidden_entry(
    rel: str,
    name_lower: str,
    parts: list[str],
    *,
    allow_onelife_tools: bool = False,
    forbid_tests: bool = False,
) -> str | None:
    if not allow_onelife_tools and "onelife_tools" in parts:
        return f"forbidden dev plugin path '{rel}'"
    if forbid_tests and (rel.startswith("tests/") or "tests" in parts):
        return f"forbidden test entry '{rel}'"
    if "server_world" in name_lower:
        return f"forbidden server world file '{rel}'"
    if (
        name_lower == "accounts.tsv"
        or name_lower.startswith("accounts.tsv.")
        or name_lower.endswith(".tsv")
    ):
        return f"forbidden TSV/accounts file '{rel}'"
    if ".sqlite" in name_lower or name_lower.endswith(".db"):
        return f"forbidden database file '{rel}'"
    if name_lower == ".env" or name_lower.startswith(".env."):
        return f"forbidden env file '{rel}'"
    if name_lower == "admin.token" or name_lower.endswith(_SECRET_EXTS):
        return f"forbidden secret/token/key file '{rel}'"
    if fnmatch.fnmatch(name_lower, "r2_backup*.json"):
        return f"forbidden R2 backup config/status file '{rel}'"
    return None


def validate_export_presets(presets_path: Path, project_godot_path: Path) -> list[str]:
    """Validate export_presets.cfg & project.godot against Phase 4B security/asset rules."""
    errors: list[str] = []
    if not presets_path.is_file():
        return [f"Missing export_presets.cfg: {presets_path}"]
    if not project_godot_path.is_file():
        return [f"Missing project.godot: {project_godot_path}"]

    proj_text = project_godot_path.read_text(encoding="utf-8")
    presets_text = presets_path.read_text(encoding="utf-8")
    if "GL Compatibility" not in proj_text:
        errors.append("project.godot must specify GL Compatibility renderer")
    if 'run/main_scene="res://scenes/main.tscn"' not in proj_text:
        errors.append("project.godot must point run/main_scene to res://scenes/main.tscn")
    if _has_enabled_editor_plugins(proj_text):
        errors.append("project.godot must not enable editor_plugins as a hard dependency")
    for label, text in (("project.godot", proj_text), ("export_presets.cfg", presets_text)):
        if _ABS_PATH_RE.search(text):
            errors.append(f"{label} must not contain local absolute paths")

    cp = configparser.ConfigParser(interpolation=None)
    try:
        cp.read_string(presets_text)
    except configparser.Error as exc:
        errors.append(f"Malformed export_presets.cfg: {exc}")
        return errors
    found: dict[str, dict[str, str]] = {}
    for sec in cp.sections():
        if sec.startswith("preset.") and not sec.endswith(".options"):
            name = cp.get(sec, "name", fallback="").strip('"')
            if name:
                opts_sec = f"{sec}.options"
                found[name] = {
                    "platform": cp.get(sec, "platform", fallback="").strip('"'),
                    "include_filter": cp.get(sec, "include_filter", fallback=""),
                    "exclude_filter": cp.get(sec, "exclude_filter", fallback=""),
                    "runnable": cp.get(sec, "runnable", fallback="false"),
                    "arch": cp.get(opts_sec, "binary_format/architecture", fallback="").strip('"'),
                }

    for req_name, req_plat in PRESET_PLATFORMS.items():
        if req_name not in found:
            errors.append(f"Missing required export preset: {req_name}")
            continue
        pdata = found[req_name]
        if pdata["platform"] != req_plat:
            errors.append(f"Preset {req_name} platform {pdata['platform']!r} != {req_plat!r}")
        if pdata["runnable"].lower() != "true":
            errors.append(f"Preset {req_name} must have runnable=true")
        if pdata["arch"] != "x86_64":
            errors.append(f"Preset {req_name} must target architecture x86_64")
        inc = _parse_filter_tokens(pdata["include_filter"])
        for pat in REQUIRED_INCLUDES:
            if pat not in inc:
                errors.append(f"Preset {req_name} include_filter missing {pat}")
        exc = _parse_filter_tokens(pdata["exclude_filter"])
        for pat in REQUIRED_EXCLUDES:
            if pat not in exc:
                errors.append(f"Preset {req_name} exclude_filter missing {pat}")
    return errors


def scan_forbidden_files(root: Path, *, label: str, allow_onelife_tools: bool = False) -> list[str]:
    """Scan a directory tree for forbidden server/dev/secret files."""
    if not root.exists():
        return []
    hits: list[str] = []
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root).as_posix()
        parts = rel.split("/")
        name_lower = path.name.lower()
        reason = _match_forbidden_entry(
            rel, name_lower, parts, allow_onelife_tools=allow_onelife_tools
        )
        if reason is not None:
            hits.append(f"{label}: {reason}")
    return hits


def _resolve_safe_asset_path(assets_root: Path, rel: str, kind: str) -> Path:
    rel_path = Path(rel)
    if rel_path.is_absolute() or ".." in rel_path.parts:
        raise ValueError(f"Unsafe {kind} path traversal: {rel!r}")
    candidate = (assets_root / rel_path).resolve()
    if not candidate.is_relative_to(assets_root):
        raise ValueError(f"Asset {kind} path escapes assets_dir: {rel!r}")
    return candidate


def validate_client_assets(assets_dir: Path) -> AssetSummary:
    """Verify required client msgpack bundles and referenced PNG/audio assets exist."""
    assets_root = assets_dir.resolve()
    if not assets_root.is_dir():
        raise FileNotFoundError(f"Client assets directory not found: {assets_root}")

    cat_path = assets_root / "client_catalog.msgpack"
    anim_path = assets_root / "client_animations.msgpack"
    if not cat_path.is_file():
        raise FileNotFoundError(f"Missing required bundle: {cat_path}")
    if not anim_path.is_file():
        raise FileNotFoundError(f"Missing required bundle: {anim_path}")

    cat_bytes = cat_path.read_bytes()
    anim_bytes = anim_path.read_bytes()
    if not cat_bytes:
        raise ValueError("client_catalog.msgpack is empty")
    if not anim_bytes:
        raise ValueError("client_animations.msgpack is empty")

    cat = msgspec.msgpack.decode(cat_bytes, type=ClientCatalogBundle)
    anim = msgspec.msgpack.decode(anim_bytes, type=ClientAnimationsBundle)
    if cat.schema_version != CLIENT_CATALOG_SCHEMA_VERSION:
        raise ValueError(
            f"Catalog schema_version {cat.schema_version} != {CLIENT_CATALOG_SCHEMA_VERSION}"
        )
    if anim.schema_version != CLIENT_ANIMATIONS_SCHEMA_VERSION:
        raise ValueError(
            f"Animations schema_version {anim.schema_version} != {CLIENT_ANIMATIONS_SCHEMA_VERSION}"
        )
    if anim.data_version != cat.data_version:
        raise ValueError(
            f"Animations data_version {anim.data_version} != catalog {cat.data_version}"
        )
    if not cat.atlas_pages:
        raise ValueError("client_catalog.msgpack has no atlas_pages")

    for page in cat.atlas_pages:
        page_path = _resolve_safe_asset_path(assets_root, page, "atlas_page")
        if not page_path.is_file():
            raise FileNotFoundError(f"Missing atlas page PNG: {page_path}")
    for rel in cat.ground_textures.values():
        g_path = _resolve_safe_asset_path(assets_root, rel, "ground_texture")
        if not g_path.is_file():
            raise FileNotFoundError(f"Missing ground texture PNG: {g_path}")
    for meta in cat.sounds.values():
        if meta.rel_path:
            s_path = _resolve_safe_asset_path(assets_root, meta.rel_path, "sound")
            if not s_path.is_file():
                raise FileNotFoundError(f"Missing sound file: {s_path}")
    for track_name, rel in cat.music.items():
        if not rel:
            raise ValueError(f"Music track {track_name!r} has empty rel_path")
        m_path = _resolve_safe_asset_path(assets_root, rel, "music")
        if not m_path.is_file():
            raise FileNotFoundError(f"Missing music file for {track_name!r}: {m_path}")

    if cat.base_objects:
        cjk_obj_count = sum(
            1 for oid in cat.base_objects if _has_cjk(cat.i18n.objects_chinese.get(oid, ""))
        )
        cjk_ratio = cjk_obj_count / len(cat.base_objects)
        if cjk_ratio < 0.90:
            raise ValueError(
                f"Chinese i18n CJK coverage too low for base_objects: "
                f"{cjk_obj_count}/{len(cat.base_objects)} ({cjk_ratio:.1%} < 90.0%)"
            )
    if cat.i18n.english_ui and not cat.i18n.chinese_ui:
        raise ValueError("client_catalog.msgpack chinese_ui is empty while english_ui is non-empty")
    if cat.i18n.chinese_ui:
        cjk_ui_count = sum(1 for text in cat.i18n.chinese_ui.values() if _has_cjk(text))
        if cjk_ui_count == 0:
            raise ValueError("client_catalog.msgpack chinese_ui contains no CJK characters")

    i18n_dir = assets_root / "i18n"
    if i18n_dir.exists():
        resolved_i18n = _resolve_safe_asset_path(assets_root, "i18n", "i18n_dir")
        if not resolved_i18n.is_dir():
            raise ValueError(f"i18n asset entry is not a directory: {resolved_i18n}")
        i18n_files = [p for p in sorted(resolved_i18n.rglob("*")) if p.is_file()]
        if not i18n_files:
            raise ValueError(f"i18n directory has no files: {resolved_i18n}")
        has_cjk_file = False
        for i18n_file in i18n_files:
            _resolve_safe_asset_path(
                assets_root, i18n_file.relative_to(assets_root).as_posix(), "i18n_asset"
            )
            content = i18n_file.read_text(encoding="utf-8")
            if _has_cjk(content):
                has_cjk_file = True
        if not has_cjk_file:
            raise ValueError(
                f"assets/i18n files contain no Chinese CJK characters: {resolved_i18n}"
            )

    ui_dir = assets_root / "ui"
    if ui_dir.exists():
        resolved_ui = _resolve_safe_asset_path(assets_root, "ui", "ui_dir")
        if not resolved_ui.is_dir():
            raise ValueError(f"UI asset entry is not a directory: {resolved_ui}")
        for ui_item in sorted(resolved_ui.rglob("*")):
            if ui_item.is_file():
                _resolve_safe_asset_path(
                    assets_root, ui_item.relative_to(assets_root).as_posix(), "ui_asset"
                )
        fonts_dir = _resolve_safe_asset_path(assets_root, "ui/fonts", "ui_fonts")
        if not fonts_dir.is_dir():
            raise FileNotFoundError(f"Missing UI fonts directory: {fonts_dir}")
        if not any(
            p.is_file() and p.suffix.lower() in _FONT_EXTS for p in sorted(fonts_dir.iterdir())
        ):
            raise ValueError(f"UI fonts directory has no font files: {fonts_dir}")

    return AssetSummary(
        data_version=cat.data_version,
        catalog_schema_version=cat.schema_version,
        animations_schema_version=anim.schema_version,
        atlas_page_count=len(cat.atlas_pages),
        ground_texture_count=len(cat.ground_textures),
        sound_count=len(cat.sounds),
        base_object_count=len(cat.base_objects),
        music_count=len(cat.music),
    )


def _normalize_pck_path(raw: bytes) -> str:
    text = raw.rstrip(b"\x00").decode("utf-8", errors="strict")
    if text.startswith("res://"):
        text = text[6:]
    return text.lstrip("/")


def parse_pck_v2_paths(pck_path: Path) -> list[str]:
    """Stream-parse Godot 4 PCK v2 binary directory table and return normalized file paths."""
    with pck_path.open("rb") as fh:
        header = fh.read(_PCK_V2_FIXED_HEADER_SIZE)
        if len(header) < _PCK_V2_FIXED_HEADER_SIZE or header[:4] != _PCK_MAGIC:
            raise ValueError(f"Invalid PCK magic header in {pck_path}: {header[:4]!r}")
        unpacked = struct.unpack(_PCK_V2_FIXED_HEADER_FMT, header)
        fmt_ver = int(unpacked[1])
        if fmt_ver != 2:
            raise ValueError(f"Unsupported PCK format_version={fmt_ver} in {pck_path} (expected 2)")
        pack_flags = int(unpacked[5])
        if (pack_flags & 1) != 0:
            raise ValueError(
                f"Encrypted PCK directory is not supported (flags={pack_flags}) in {pck_path}"
            )
        file_count = int(unpacked[-1])
        paths: list[str] = []
        for idx in range(file_count):
            len_buf = fh.read(4)
            if len(len_buf) < 4:
                raise ValueError(f"Truncated PCK directory at entry {idx} in {pck_path}")
            (path_len,) = struct.unpack("<I", len_buf)
            if path_len > 65536:
                raise ValueError(
                    f"PCK entry {idx} path_len={path_len} exceeds safety limit in {pck_path}"
                )
            raw_path = fh.read(path_len)
            if len(raw_path) < path_len:
                raise ValueError(f"Truncated PCK entry path at entry {idx} in {pck_path}")
            meta_buf = fh.read(_PCK_ENTRY_META_SIZE)
            if len(meta_buf) < _PCK_ENTRY_META_SIZE:
                raise ValueError(f"Truncated PCK entry metadata at entry {idx} in {pck_path}")
            paths.append(_normalize_pck_path(raw_path))
    return paths


def verify_pck_contents(pck_path: Path) -> list[str]:
    """Verify PCK v2 directory table contains required raw assets and zero leaked files."""
    paths = parse_pck_v2_paths(pck_path)
    path_set = set(paths)
    for req in ("assets/client_catalog.msgpack", "assets/client_animations.msgpack"):
        if req not in path_set:
            raise ValueError(f"PCK {pck_path} missing required entry: {req}")
    if not any(p.startswith("assets/") and p.endswith(".png") for p in paths):
        raise ValueError(f"PCK {pck_path} missing raw .png texture under assets/ (stripped?)")
    if any(p.startswith("assets/ui/") for p in paths):
        if not any(
            p.startswith("assets/ui/fonts/") and p.lower().endswith(_FONT_EXTS) for p in paths
        ):
            raise ValueError(
                f"PCK {pck_path} includes assets/ui/ but is missing font files "
                "under assets/ui/fonts/"
            )
    if any(p.startswith("assets/audio/music/") for p in paths):
        if not any(
            p.startswith("assets/audio/music/") and p.lower().endswith((".ogg", ".wav"))
            for p in paths
        ):
            raise ValueError(
                f"PCK {pck_path} includes assets/audio/music/ but is missing .ogg/.wav music files"
            )

    for p in paths:
        parts = p.split("/")
        name_lower = parts[-1].lower()
        reason = _match_forbidden_entry(
            p, name_lower, parts, allow_onelife_tools=False, forbid_tests=True
        )
        if reason is not None:
            raise ValueError(f"PCK {pck_path} leaked {reason}")
    return paths
