"""Unit tests for Cloudflare R2 incremental update_manifest.json generation and merging."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any, cast

_SCRIPTS_DIR = Path(__file__).resolve().parents[2] / "scripts"


def _load_script(name: str) -> ModuleType:
    if str(_SCRIPTS_DIR) not in sys.path:
        sys.path.insert(0, str(_SCRIPTS_DIR))
    spec = importlib.util.spec_from_file_location(name, _SCRIPTS_DIR / f"{name}.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_write_update_manifest_and_merge_platforms(tmp_path: Path) -> None:
    release_verify = _load_script("release_verify")
    build_release = _load_script("build_release")
    publish_r2 = _load_script("publish_r2_update")

    assets_dir = tmp_path / "client_assets"
    (assets_dir / "atlases").mkdir(parents=True)
    cat = assets_dir / "client_catalog.msgpack"
    cat.write_bytes(b"catalog-bytes")
    atlas = assets_dir / "atlases" / "page_0.png"
    atlas.write_bytes(b"png-bytes")

    win_dir = tmp_path / "win_out"
    win_dir.mkdir()
    win_pck = win_dir / "OneLifeNext-0.4.1.pck"
    win_pck.write_bytes(b"win-pck-bytes")

    lin_dir = tmp_path / "lin_out"
    lin_dir.mkdir()
    lin_pck = lin_dir / "OneLifeNext-0.4.1.pck"
    lin_pck.write_bytes(b"lin-pck-bytes")

    asset_summary_cls: Any = release_verify.AssetSummary
    write_update_manifest_fn: Any = build_release.write_update_manifest
    merge_fn: Any = publish_r2.merge_update_manifests

    summary = asset_summary_cls(
        data_version=441,
        catalog_schema_version=1,
        animations_schema_version=1,
        base_object_count=10,
        atlas_page_count=1,
        ground_texture_count=0,
        sound_count=0,
    )
    win_manifest_p = cast(
        Path,
        write_update_manifest_fn(
            win_dir,
            version="0.4.1",
            min_compatible_version="0.4.0",
            engine_version="4.3-stable",
            preset="Windows Desktop",
            r2_prefix="releases/0.4.1/windows",
            r2_public_base_url="https://updates.example.com/",
            summary=summary,
            assets_dir=assets_dir,
            pck_path=win_pck,
            full_package_filename="OneLifeNext-0.4.1-windows-x86_64.zip",
            changelog=["Fix HUD dead zone", "Add delta updates"],
        ),
    )
    lin_manifest_p = cast(
        Path,
        write_update_manifest_fn(
            lin_dir,
            version="0.4.1",
            min_compatible_version="0.4.0",
            engine_version="4.3-stable",
            preset="Linux/X11",
            r2_prefix="releases/0.4.1/linux",
            r2_public_base_url="https://updates.example.com/",
            summary=summary,
            assets_dir=assets_dir,
            pck_path=lin_pck,
            full_package_filename="OneLifeNext-0.4.1-linux-x86_64.tar.gz",
            changelog=["Fix HUD dead zone", "Add delta updates"],
        ),
    )

    win_data = cast(dict[str, Any], json.loads(win_manifest_p.read_text(encoding="utf-8")))
    lin_data = cast(dict[str, Any], json.loads(lin_manifest_p.read_text(encoding="utf-8")))
    merged = cast(dict[str, Any], merge_fn([win_data, lin_data]))

    assert set(cast(dict[str, Any], merged["platforms"]).keys()) == {"windows", "linux"}
    assert (
        merged["platforms"]["windows"]["pck"]["sha256"]
        == hashlib.sha256(b"win-pck-bytes").hexdigest()
    )
    assert (
        merged["platforms"]["linux"]["pck"]["sha256"]
        == hashlib.sha256(b"lin-pck-bytes").hexdigest()
    )

    assets_list = cast(list[dict[str, Any]], merged["assets"])
    assets_by_path = {str(a["path"]): a for a in assets_list}
    atlas_sha = hashlib.sha256(b"png-bytes").hexdigest()
    assert assets_by_path["atlases/page_0.png"]["r2_key"] == (
        f"assets/blobs/{atlas_sha[:2]}/{atlas_sha}"
    )
    assert assets_by_path["atlases/page_0.png"]["url"] == (
        f"https://updates.example.com/assets/blobs/{atlas_sha[:2]}/{atlas_sha}"
    )
