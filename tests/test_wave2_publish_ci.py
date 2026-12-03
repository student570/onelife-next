"""Wave 2 regression tests: R2 publish, build_release, systemd deploy & CI gates."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any, cast

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"


def _load_script(name: str) -> ModuleType:
    if str(SCRIPTS_DIR) not in sys.path:
        sys.path.insert(0, str(SCRIPTS_DIR))
    spec = importlib.util.spec_from_file_location(name, SCRIPTS_DIR / f"{name}.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


class _RecordingR2Client:
    def __init__(self) -> None:
        self.uploaded_keys: list[str] = []

    def put_file(
        self,
        key: str,
        file_path: Path,
        *,
        content_type: str = "application/octet-stream",
    ) -> object:
        _ = (file_path, content_type)
        self.uploaded_keys.append(key)
        return None


# ---------------------------------------------------------------------------
# P0-1: publish_r2_update only skips content-addressed assets/blobs/ keys
# ---------------------------------------------------------------------------
def test_p0_1_publish_r2_always_overwrites_non_content_addressed_keys(tmp_path: Path) -> None:
    publish_r2: Any = _load_script("publish_r2_update")
    blob_file = tmp_path / "blob.bin"
    pck_file = tmp_path / "OneLifeNext-0.4.1.pck"
    pkg_file = tmp_path / "OneLifeNext-0.4.1-linux-x86_64.tar.gz"
    for f in (blob_file, pck_file, pkg_file):
        f.write_bytes(b"data")

    blob_sha = hashlib.sha256(b"data").hexdigest()
    blob_key = f"assets/blobs/{blob_sha[:2]}/{blob_sha}"
    pck_key = "releases/0.4.1/linux/OneLifeNext-0.4.1.pck"
    pkg_key = "releases/0.4.1/linux/OneLifeNext-0.4.1-linux-x86_64.tar.gz"

    client = _RecordingR2Client()
    existing_keys = {blob_key, pck_key, pkg_key}
    uploaded, skipped = publish_r2.upload_items(
        client,
        [(blob_file, blob_key), (pck_file, pck_key), (pkg_file, pkg_key)],
        existing_keys,
    )
    assert skipped == 1
    assert uploaded == 2
    assert client.uploaded_keys == [pck_key, pkg_key]


# ---------------------------------------------------------------------------
# P0-2: collect_upload_items includes full_package and raises on missing PCK
# ---------------------------------------------------------------------------
def test_p0_2_collect_upload_items_includes_full_package_and_rejects_missing_pck(
    tmp_path: Path,
) -> None:
    publish_r2: Any = _load_script("publish_r2_update")
    assets_dir = tmp_path / "assets"
    assets_dir.mkdir()
    asset_file = assets_dir / "client_catalog.msgpack"
    asset_file.write_bytes(b"cat-bytes")
    asset_sha = hashlib.sha256(b"cat-bytes").hexdigest()

    rel_dir = tmp_path / "release"
    rel_dir.mkdir()
    pck_file = rel_dir / "OneLifeNext-0.4.1.pck"
    pck_file.write_bytes(b"pck-bytes")
    pck_sha = hashlib.sha256(b"pck-bytes").hexdigest()
    pkg_file = rel_dir / "OneLifeNext-0.4.1-linux-x86_64.tar.gz"
    pkg_file.write_bytes(b"full-pkg-bytes")

    manifest: dict[str, Any] = {
        "schema_version": 1,
        "client_version": "0.4.1",
        "r2_public_base_url": "https://updates.example.com",
        "platforms": {
            "linux": {
                "pck": {
                    "filename": pck_file.name,
                    "sha256": pck_sha,
                    "r2_key": f"releases/0.4.1/linux/{pck_file.name}",
                },
                "full_package_url": (
                    f"https://updates.example.com/releases/0.4.1/linux/{pkg_file.name}"
                ),
            }
        },
        "assets": [
            {
                "path": "client_catalog.msgpack",
                "size": 9,
                "sha256": asset_sha,
                "r2_key": f"assets/blobs/{asset_sha[:2]}/{asset_sha}",
            }
        ],
    }

    items = publish_r2.collect_upload_items([(manifest, rel_dir)], assets_dir=assets_dir)
    keys = [k for _, k in items]
    assert f"releases/0.4.1/linux/{pck_file.name}" in keys
    assert f"releases/0.4.1/linux/{pkg_file.name}" in keys
    assert f"assets/blobs/{asset_sha[:2]}/{asset_sha}" in keys

    # Removing PCK must raise FileNotFoundError immediately (no silent skip)
    pck_file.unlink()
    with pytest.raises(FileNotFoundError, match="PCK listed in manifest not found"):
        publish_r2.collect_upload_items([(manifest, rel_dir)], assets_dir=assets_dir)

    # Restore PCK and remove full_package -> must also raise FileNotFoundError
    pck_file.write_bytes(b"pck-bytes")
    pkg_file.unlink()
    with pytest.raises(FileNotFoundError, match="Full package listed in manifest not found"):
        publish_r2.collect_upload_items([(manifest, rel_dir)], assets_dir=assets_dir)


# ---------------------------------------------------------------------------
# P1-3: merge_update_manifests consistency & local SHA-256 verification
# ---------------------------------------------------------------------------
def test_p1_3_merge_manifest_validation_and_local_sha256_check(tmp_path: Path) -> None:
    publish_r2: Any = _load_script("publish_r2_update")
    sha_a = hashlib.sha256(b"aaa").hexdigest()
    sha_b = hashlib.sha256(b"bbb").hexdigest()

    base_manifest: dict[str, Any] = {
        "schema_version": 1,
        "client_version": "0.4.1",
        "min_compatible_version": "0.4.0",
        "protocol_version": 1,
        "asset_schema_version": 1,
        "data_version": 441,
        "engine_version": "4.3-stable",
        "r2_public_base_url": "https://updates.example.com",
        "platforms": {"linux": {"full_package_url": "https://updates.example.com/a.tar.gz"}},
        "assets": [
            {
                "path": "atlases/a.png",
                "size": 3,
                "sha256": sha_a,
                "r2_key": f"assets/blobs/{sha_a[:2]}/{sha_a}",
            }
        ],
    }

    # Metadata mismatch (data_version) must fail
    bad_meta = dict(base_manifest, data_version=442, platforms={"windows": {}})
    with pytest.raises(ValueError, match="data_version mismatch"):
        publish_r2.merge_update_manifests([base_manifest, bad_meta])

    # Shared assets mismatch must fail
    bad_assets = dict(
        base_manifest,
        platforms={"windows": {}},
        assets=[
            {
                "path": "atlases/a.png",
                "size": 3,
                "sha256": sha_b,
                "r2_key": f"assets/blobs/{sha_b[:2]}/{sha_b}",
            }
        ],
    )
    with pytest.raises(ValueError, match="shared assets mismatch"):
        publish_r2.merge_update_manifests([base_manifest, bad_assets])

    # Local file SHA-256 mismatch before uploading to content-addressed blob key must fail
    assets_dir = tmp_path / "assets"
    (assets_dir / "atlases").mkdir(parents=True)
    (assets_dir / "atlases" / "a.png").write_bytes(b"corrupted-content")
    rel_dir = tmp_path / "rel"
    rel_dir.mkdir()
    (rel_dir / "a.tar.gz").write_bytes(b"pkg")
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        publish_r2.collect_upload_items([(base_manifest, rel_dir)], assets_dir=assets_dir)


# ---------------------------------------------------------------------------
# P1-4: systemd portal service ReadWritePaths for SQLite WAL -shm mmap
# ---------------------------------------------------------------------------
def test_p1_4_portal_systemd_service_uses_read_write_paths_for_wal_shm() -> None:
    svc_text = (REPO_ROOT / "deploy" / "systemd" / "onelife-portal.service").read_text(
        encoding="utf-8"
    )
    assert "ReadWritePaths=/opt/onelife-next/data" in svc_text
    assert "ReadOnlyPaths=/opt/onelife-next/data" not in svc_text
    assert "-shm" in svc_text


# ---------------------------------------------------------------------------
# P1-5: CI dynamically discovers all client/tests/test_*.gd except live E2E
# ---------------------------------------------------------------------------
def test_p1_5_ci_discovers_all_offline_godot_client_tests() -> None:
    ci_text = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "client/tests/test_*.gd" in ci_text
    assert "test_ws_e2e_client.gd" in ci_text
    # Ensure fixture-driven tests are delegated to pytest drivers
    assert "tests/golden/test_godot_phase3b1_rendering.py" in ci_text
    assert "tests/golden/test_godot_phase3b2_anim_clothing_audio.py" in ci_text
    assert "tests/integration/test_godot_phase4a_editor_plugin.py" in ci_text
    # Ensure we no longer hardcode the stale 11-script list
    assert "res://tests/test_scene_smoke.gd" not in ci_text


# ---------------------------------------------------------------------------
# P2-7: benchmark_assets.py has zero os.environ usage
# ---------------------------------------------------------------------------
def test_p2_7_benchmark_assets_zero_os_environ() -> None:
    src = (REPO_ROOT / "scripts" / "benchmark_assets.py").read_text(encoding="utf-8")
    assert "os.environ" not in src


# ---------------------------------------------------------------------------
# P2-8: build_release CLIENT_STAGE_ITEMS allowlist & _run_export OSError guard
# ---------------------------------------------------------------------------
def test_p2_8_build_release_allowlist_and_oserror_handling(tmp_path: Path) -> None:
    rv: Any = _load_script("release_verify")
    br: Any = _load_script("build_release")

    assets_dir = tmp_path / "assets"
    (assets_dir / "atlases").mkdir(parents=True)
    (assets_dir / "client_catalog.msgpack").write_bytes(b"cat")
    (assets_dir / "atlases" / "p0.png").write_bytes(b"png")
    # Stray / junk files outside CLIENT_STAGE_ITEMS
    (assets_dir / "stray_junk.tmp").write_bytes(b"junk")
    (assets_dir / "server_world.msgpack").write_bytes(b"secret")
    (assets_dir / ".DS_Store").write_bytes(b"mac")

    out_dir = tmp_path / "out"
    summary = rv.AssetSummary(
        data_version=441,
        catalog_schema_version=1,
        animations_schema_version=1,
        atlas_page_count=1,
        ground_texture_count=0,
        sound_count=0,
        base_object_count=1,
    )
    manifest_p = cast(
        Path,
        br.write_update_manifest(
            out_dir,
            version="0.4.1",
            min_compatible_version="0.4.0",
            engine_version="4.3-stable",
            preset="Linux/X11",
            r2_prefix="releases/0.4.1/linux",
            r2_public_base_url="https://updates.example.com",
            summary=summary,
            assets_dir=assets_dir,
        ),
    )
    manifest_data = json.loads(manifest_p.read_text(encoding="utf-8"))
    listed_paths = {a["path"] for a in manifest_data["assets"]}
    assert listed_paths == {"client_catalog.msgpack", "atlases/p0.png"}

    # Non-executable godot binary triggers OSError -> caught cleanly by _run_export
    bad_bin = tmp_path / "not_executable_godot"
    bad_bin.write_text("not a binary", encoding="utf-8")
    bad_bin.chmod(0o644)
    ns = argparse.Namespace(
        godot_bin=bad_bin,
        preset="Linux/X11",
        templates_dir=tmp_path / "templates",
        export_pack_only=False,
        version="0.4.1",
        default_ws_url=None,
        r2_public_url="",
        archive=False,
    )
    rc, artifacts = br._run_export(ns, REPO_ROOT / "client", assets_dir, tmp_path / "exp_out")
    assert rc == 2
    assert artifacts == []
