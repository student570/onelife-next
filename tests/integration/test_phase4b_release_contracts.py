"""Phase 4B / 4B.5 acceptance tests: presets, PCK v2 verification, workspace & security guards."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from .phase4b_release_helpers import (
    BUILD_SCRIPT,
    CLIENT_DIR,
    create_synthetic_client_assets,
    make_pck_v2,
    prepare_export_workspace,
    stage_client_assets,
    validate_export_presets,
    verify_pck_contents,
)


def test_export_presets_contract() -> None:
    """export_presets.cfg and project.godot must satisfy Phase 4B.5 filter & renderer rules."""
    errors = validate_export_presets(
        CLIENT_DIR / "export_presets.cfg",
        CLIENT_DIR / "project.godot",
    )
    assert errors == [], f"export_presets.cfg contract failed: {errors}"


def test_pck_v2_parser_and_anti_false_green(tmp_path: Path) -> None:
    """PCK v2 parser must reject string-literal spoofing, stripped PNGs, and leaked paths."""
    good_pck = tmp_path / "good.pck"
    good_pck.write_bytes(
        make_pck_v2(
            {
                "res://assets/client_catalog.msgpack": b"cat",
                "res://assets/client_animations.msgpack": b"anim",
                "res://assets/atlases/atlas_0.png": b"png",
            }
        )
    )
    parsed = verify_pck_contents(good_pck)
    assert "assets/client_catalog.msgpack" in parsed

    spoof_pck = tmp_path / "spoof.pck"
    spoof_pck.write_bytes(
        make_pck_v2(
            {
                "res://scripts/main.gd": b'var p = "res://assets/client_catalog.msgpack"\n',
            }
        )
    )
    with pytest.raises(ValueError, match="missing required entry"):
        verify_pck_contents(spoof_pck)

    stripped_pck = tmp_path / "stripped.pck"
    stripped_pck.write_bytes(
        make_pck_v2(
            {
                "res://assets/client_catalog.msgpack": b"cat",
                "res://assets/client_animations.msgpack": b"anim",
                "res://assets/atlases/atlas_0.png.import": b"imp",
            }
        )
    )
    with pytest.raises(ValueError, match=r"missing raw \.png"):
        verify_pck_contents(stripped_pck)

    for bad_entry in (
        "res://server_world.msgpack",
        "res://addons/onelife_tools/plugin.gd",
        "res://tests/foo.gd",
        "res://accounts.tsv",
        "res://world.sqlite",
        "res://.env",
    ):
        bad_pck = tmp_path / "bad.pck"
        bad_pck.write_bytes(
            make_pck_v2(
                {
                    "res://assets/client_catalog.msgpack": b"cat",
                    "res://assets/client_animations.msgpack": b"anim",
                    "res://assets/atlases/atlas_0.png": b"png",
                    bad_entry: b"leak",
                }
            )
        )
        with pytest.raises(ValueError, match="leaked forbidden"):
            verify_pck_contents(bad_pck)


def test_prepare_export_workspace_isolates_and_adds_keep_sidecars(tmp_path: Path) -> None:
    """prepare_export_workspace must inject assets + importer='keep' and exclude dev dirs."""
    assets_dir = tmp_path / "assets"
    create_synthetic_client_assets(assets_dir)
    (assets_dir / "ui" / "icons").mkdir(parents=True, exist_ok=True)
    (assets_dir / "ui" / "icons" / "bell.svg").write_text("<svg/>", encoding="utf-8")
    ws = prepare_export_workspace(
        CLIENT_DIR,
        assets_dir,
        tmp_path / "ws",
        update_manifest_url="https://cdn.example.com/updates/update_manifest.json",
        client_version="0.4.6",
    )

    assert (ws / "assets" / "client_catalog.msgpack").is_file()
    cfg = json.loads((ws / "assets" / "client_config.json").read_text(encoding="utf-8"))
    assert cfg["client_version"] == "0.4.6"
    for rel in (
        "atlases/atlas_0.png.import",
        "ground/g0.png.import",
        "audio/sounds/100.wav.import",
        "ui/icons/bell.svg.import",
    ):
        sidecar = ws / "assets" / rel
        assert sidecar.is_file(), f"Missing keep sidecar: {sidecar}"
        assert 'importer="keep"' in sidecar.read_text(encoding="utf-8")
    assert not (ws / "addons" / "onelife_tools").exists()
    assert not (ws / "tests").exists()
    assert not (CLIENT_DIR / "assets").exists()


@pytest.mark.parametrize(
    "leak_rel",
    [
        "server_world.msgpack",
        "accounts.tsv",
        "world.sqlite",
        ".env",
        "addons/onelife_tools/plugin.gd",
    ],
)
def test_build_release_security_gate_blocks_leaks(tmp_path: Path, leak_rel: str) -> None:
    """build_release.py must hard-fail if any forbidden server/dev/secret file is present."""
    assets_dir = tmp_path / "assets"
    create_synthetic_client_assets(assets_dir)
    leak_file = assets_dir / leak_rel
    leak_file.parent.mkdir(parents=True, exist_ok=True)
    leak_file.write_bytes(b"FORBIDDEN")
    proc = subprocess.run(
        [
            sys.executable,
            str(BUILD_SCRIPT),
            "--assets-dir",
            str(assets_dir),
            "--output-dir",
            str(tmp_path / "out"),
            "--check-only",
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode != 0
    assert "[SECURITY ERROR]" in proc.stdout


def test_build_release_boundary_guards(tmp_path: Path) -> None:
    """Test mutex flags, overlap guard, SameFileError guard, data_version & missing template."""
    assets_dir = tmp_path / "assets"
    create_synthetic_client_assets(assets_dir, anim_data_version=999)
    bad_anim = subprocess.run(
        [
            sys.executable,
            str(BUILD_SCRIPT),
            "--assets-dir",
            str(assets_dir),
            "--output-dir",
            str(tmp_path / "o1"),
            "--check-only",
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert bad_anim.returncode == 1 and "[ASSET ERROR]" in bad_anim.stdout

    create_synthetic_client_assets(assets_dir, anim_data_version=441)
    mutex = subprocess.run(
        [
            sys.executable,
            str(BUILD_SCRIPT),
            "--assets-dir",
            str(assets_dir),
            "--output-dir",
            str(tmp_path / "o2"),
            "--check-only",
            "--export",
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert mutex.returncode == 1 and "[ARG ERROR]" in mutex.stdout

    same_dir = subprocess.run(
        [
            sys.executable,
            str(BUILD_SCRIPT),
            "--assets-dir",
            str(assets_dir),
            "--output-dir",
            str(assets_dir),
            "--check-only",
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert same_dir.returncode == 1 and "[ASSET ERROR]" in same_dir.stdout

    with pytest.raises(ValueError, match="overlap"):
        stage_client_assets(assets_dir, assets_dir / "sub")

    missing_tpl = subprocess.run(
        [
            sys.executable,
            str(BUILD_SCRIPT),
            "--assets-dir",
            str(assets_dir),
            "--output-dir",
            str(tmp_path / "o3"),
            "--templates-dir",
            str(tmp_path / "empty_tpl"),
            "--export",
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert missing_tpl.returncode == 2 and "[EXPORT TEMPLATE ERROR]" in missing_tpl.stdout
