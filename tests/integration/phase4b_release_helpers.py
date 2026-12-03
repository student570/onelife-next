"""Shared helpers and fixtures for Phase 4B / 4B.5 release packaging integration tests."""

from __future__ import annotations

import hashlib
import importlib.util
import shutil
import struct
import sys
import zlib
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import cast

import msgspec
from onelife_schema import (
    ANIM_TRACK_FIELD_ORDER,
    ANIM_TRACK_SCHEMA_VERSION,
    ASSET_SCHEMA_VERSION,
    CLIENT_ANIMATIONS_SCHEMA_VERSION,
    AtlasEntry,
    ClientAnimationsBundle,
    ClientBaseObjectDef,
    ClientCatalogBundle,
    I18nBundle,
    ObjectTags,
    SoundAsset,
    SpriteLayer,
    SpriteMeta,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
CLIENT_DIR = REPO_ROOT / "client"
BUILD_SCRIPT = REPO_ROOT / "scripts" / "build_release.py"
VERIFY_SCRIPT = REPO_ROOT / "scripts" / "release_verify.py"


def load_script_module(name: str, path: Path) -> ModuleType:
    """Dynamically load a standalone script from scripts/ as a Python module."""
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


VERIFY_MOD = load_script_module("release_verify", VERIFY_SCRIPT)
BUILD_MOD = load_script_module("build_release", BUILD_SCRIPT)

validate_export_presets = cast(
    Callable[[Path, Path], list[str]], VERIFY_MOD.validate_export_presets
)
verify_pck_contents = cast(Callable[[Path], list[str]], VERIFY_MOD.verify_pck_contents)
stage_client_assets = cast(Callable[[Path, Path], Path], BUILD_MOD.stage_client_assets)


def prepare_export_workspace(
    client_dir: Path,
    assets_dir: Path,
    workspace_dir: Path,
    *,
    default_ws_url: str | None = None,
    update_manifest_url: str | None = None,
    client_version: str | None = None,
) -> Path:
    """Invoke build_release.prepare_export_workspace with explicit typed keyword arguments."""
    fn = cast(Callable[..., Path], BUILD_MOD.prepare_export_workspace)
    return fn(
        client_dir,
        assets_dir,
        workspace_dir,
        default_ws_url=default_ws_url,
        update_manifest_url=update_manifest_url,
        client_version=client_version,
    )


def find_godot() -> str:
    """Locate the local Godot 4 binary."""
    found = shutil.which("godot") or shutil.which("godot4")
    if found:
        return found
    local_bin = Path.home() / ".local" / "bin" / "godot"
    assert local_bin.is_file(), "Godot 4 binary not found"
    return str(local_bin)


def minimal_png() -> bytes:
    """Build a valid minimal 4x4 white RGBA PNG image."""

    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", 4, 4, 8, 6, 0, 0, 0)
    raw = b"".join(b"\x00" + b"\xff\xff\xff\xff" * 4 for _ in range(4))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


def make_pck_v2(entries: dict[str, bytes]) -> bytes:
    """Construct a minimal Godot 4.3 PCK v2 archive from mapping of res:// paths to bytes."""
    header = struct.pack("<4sIIIIIQ16II", b"GDPC", 2, 4, 3, 0, 0, 0, *([0] * 16), len(entries))
    dir_chunks: list[bytes] = []
    payload_chunks: list[bytes] = []
    offset = 0
    for path_str, body in entries.items():
        raw_path = path_str.encode("utf-8") + b"\x00"
        md5 = hashlib.md5(body).digest()  # noqa: S324 - Godot PCK v2 requires MD5 entry checksum
        dir_chunks.append(
            struct.pack("<I", len(raw_path))
            + raw_path
            + struct.pack("<QQ16sI", offset, len(body), md5, 0)
        )
        payload_chunks.append(body)
        offset += len(body)
    return header + b"".join(dir_chunks) + b"".join(payload_chunks)


def create_synthetic_client_assets(assets_dir: Path, *, anim_data_version: int = 441) -> None:
    """Populate a minimal valid client asset bundle directory for release packaging tests."""
    (assets_dir / "atlases").mkdir(parents=True, exist_ok=True)
    (assets_dir / "ground").mkdir(parents=True, exist_ok=True)
    (assets_dir / "audio" / "sounds").mkdir(parents=True, exist_ok=True)
    (assets_dir / "atlases" / "atlas_0.png").write_bytes(minimal_png())
    (assets_dir / "ground" / "g0.png").write_bytes(minimal_png())
    (assets_dir / "audio" / "sounds" / "100.wav").write_bytes(b"RIFF\x00\x00\x00\x00WAVEfmt ")

    catalog = ClientCatalogBundle(
        schema_version=ASSET_SCHEMA_VERSION,
        data_version=441,
        source_commit="phase4b5",
        sprites={
            10: SpriteMeta(
                id=10, tag="s10", multiplicative_blend=False, center_anchor_x=0, center_anchor_y=0
            )
        },
        base_objects={
            10: ClientBaseObjectDef(
                10,
                ObjectTags(raw_description="Rock", base_name="Rock"),
                0.0,
                0,
                1.0,
                0.0,
                0.0,
                "n",
                0.0,
                0.0,
                0,
                1.0,
                (),
                1,
                (
                    SpriteLayer(
                        10,
                        0.0,
                        0.0,
                        0.0,
                        False,
                        1.0,
                        1.0,
                        1.0,
                        -1.0,
                        -1.0,
                        -1,
                        invis_holding=False,
                        invis_worn=0,
                        behind_slots=False,
                        use_vanish=False,
                    ),
                ),
                "",
            )
        },
        dummy_overrides={},
        atlas_entries={10: AtlasEntry(10, 0, 0, 0, 4, 4, 0.0, 0.0, 1.0, 1.0, "png")},
        atlas_pages=("atlases/atlas_0.png",),
        ground_textures={"0": "ground/g0.png"},
        sounds={
            100: SoundAsset(
                sound_id=100, rel_path="audio/sounds/100.wav", format="wav", source_ext="wav"
            )
        },
        i18n=I18nBundle(english_ui={}, chinese_ui={}, objects_chinese={10: "石头"}),
    )
    (assets_dir / "client_catalog.msgpack").write_bytes(msgspec.msgpack.encode(catalog))
    anims = ClientAnimationsBundle(
        schema_version=CLIENT_ANIMATIONS_SCHEMA_VERSION,
        data_version=anim_data_version,
        track_schema_version=ANIM_TRACK_SCHEMA_VERSION,
        track_field_order=ANIM_TRACK_FIELD_ORDER,
        animations=(),
    )
    (assets_dir / "client_animations.msgpack").write_bytes(msgspec.msgpack.encode(anims))
