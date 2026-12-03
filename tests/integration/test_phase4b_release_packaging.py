"""Phase 4B / 4B.5 automated acceptance tests: presets, isolated workspace, PCK v2 & stub export."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import shutil
import stat
import struct
import subprocess
import sys
import zlib
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

import msgspec
import pytest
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


def _load_mod(name: str, path: Path) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


_VERIFY_MOD = _load_mod("release_verify", VERIFY_SCRIPT)
_BUILD_MOD = _load_mod("build_release", BUILD_SCRIPT)

_validate_export_presets = cast(
    Callable[[Path, Path], list[str]], _VERIFY_MOD.validate_export_presets
)
_verify_pck_contents = cast(Callable[[Path], list[str]], _VERIFY_MOD.verify_pck_contents)
_prepare_export_workspace = cast(
    Callable[[Path, Path, Path], Path], _BUILD_MOD.prepare_export_workspace
)
_stage_client_assets = cast(Callable[[Path, Path], Path], _BUILD_MOD.stage_client_assets)


def _find_godot() -> str:
    found = shutil.which("godot") or shutil.which("godot4")
    if found:
        return found
    local_bin = Path.home() / ".local" / "bin" / "godot"
    assert local_bin.is_file(), "Godot 4 binary not found"
    return str(local_bin)


def _minimal_png() -> bytes:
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


def _make_pck_v2(entries: dict[str, bytes]) -> bytes:
    header = struct.pack("<4sIIIIIQ16II", b"GDPC", 2, 4, 3, 0, 0, 0, *([0] * 16), len(entries))
    dir_chunks: list[bytes] = []
    payload_chunks: list[bytes] = []
    offset = 0
    for path_str, body in entries.items():
        raw_path = path_str.encode("utf-8") + b"\x00"
        md5 = hashlib.md5(body).digest()  # noqa: S324
        dir_chunks.append(
            struct.pack("<I", len(raw_path))
            + raw_path
            + struct.pack("<QQ16sI", offset, len(body), md5, 0)
        )
        payload_chunks.append(body)
        offset += len(body)
    return header + b"".join(dir_chunks) + b"".join(payload_chunks)


def _create_synthetic_client_assets(assets_dir: Path, *, anim_data_version: int = 441) -> None:
    (assets_dir / "atlases").mkdir(parents=True, exist_ok=True)
    (assets_dir / "ground").mkdir(parents=True, exist_ok=True)
    (assets_dir / "audio" / "sounds").mkdir(parents=True, exist_ok=True)
    (assets_dir / "atlases" / "atlas_0.png").write_bytes(_minimal_png())
    (assets_dir / "ground" / "g0.png").write_bytes(_minimal_png())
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


def test_export_presets_contract() -> None:
    """export_presets.cfg and project.godot must satisfy Phase 4B.5 filter & renderer rules."""
    errors = _validate_export_presets(
        CLIENT_DIR / "export_presets.cfg",
        CLIENT_DIR / "project.godot",
    )
    assert errors == [], f"export_presets.cfg contract failed: {errors}"


def test_pck_v2_parser_and_anti_false_green(tmp_path: Path) -> None:
    """PCK v2 parser must reject string-literal spoofing, stripped PNGs, and leaked paths."""
    good_pck = tmp_path / "good.pck"
    good_pck.write_bytes(
        _make_pck_v2(
            {
                "res://assets/client_catalog.msgpack": b"cat",
                "res://assets/client_animations.msgpack": b"anim",
                "res://assets/atlases/atlas_0.png": b"png",
            }
        )
    )
    parsed = _verify_pck_contents(good_pck)
    assert "assets/client_catalog.msgpack" in parsed

    spoof_pck = tmp_path / "spoof.pck"
    spoof_pck.write_bytes(
        _make_pck_v2(
            {
                "res://scripts/main.gd": b'var p = "res://assets/client_catalog.msgpack"\n',
            }
        )
    )
    with pytest.raises(ValueError, match="missing required entry"):
        _verify_pck_contents(spoof_pck)

    stripped_pck = tmp_path / "stripped.pck"
    stripped_pck.write_bytes(
        _make_pck_v2(
            {
                "res://assets/client_catalog.msgpack": b"cat",
                "res://assets/client_animations.msgpack": b"anim",
                "res://assets/atlases/atlas_0.png.import": b"imp",
            }
        )
    )
    with pytest.raises(ValueError, match=r"missing raw \.png"):
        _verify_pck_contents(stripped_pck)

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
            _make_pck_v2(
                {
                    "res://assets/client_catalog.msgpack": b"cat",
                    "res://assets/client_animations.msgpack": b"anim",
                    "res://assets/atlases/atlas_0.png": b"png",
                    bad_entry: b"leak",
                }
            )
        )
        with pytest.raises(ValueError, match="leaked forbidden"):
            _verify_pck_contents(bad_pck)


def test_prepare_export_workspace_isolates_and_adds_keep_sidecars(tmp_path: Path) -> None:
    """prepare_export_workspace must inject assets + importer='keep' and exclude dev dirs."""
    assets_dir = tmp_path / "assets"
    _create_synthetic_client_assets(assets_dir)
    (assets_dir / "ui" / "icons").mkdir(parents=True, exist_ok=True)
    (assets_dir / "ui" / "icons" / "bell.svg").write_text("<svg/>", encoding="utf-8")
    ws = _BUILD_MOD.prepare_export_workspace(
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


def test_build_release_check_only_and_real_assets(tmp_path: Path) -> None:
    """build_release.py --check-only --archive generates valid manifest & matching SHA256SUMS."""
    assets_dir = tmp_path / "client_assets"
    out_dir = tmp_path / "release_out"
    _create_synthetic_client_assets(assets_dir)

    proc = subprocess.run(
        [
            sys.executable,
            str(BUILD_SCRIPT),
            "--version",
            "0.4.0-test",
            "--assets-dir",
            str(assets_dir),
            "--output-dir",
            str(out_dir),
            "--check-only",
            "--archive",
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, f"build_release failed:\n{proc.stdout}\n{proc.stderr}"
    manifest = json.loads((out_dir / "release_manifest.json").read_text(encoding="utf-8"))
    assert manifest["r2_prefix"] == "releases/0.4.0-test/assets"
    sums_lines = (out_dir / "SHA256SUMS.txt").read_text(encoding="utf-8").strip().splitlines()
    assert len(sums_lines) == 1
    digest, rel_name = sums_lines[0].split("  ", maxsplit=1)
    assert manifest["artifacts"][0]["sha256"] == digest
    assert hashlib.sha256((out_dir / rel_name).read_bytes()).hexdigest() == digest

    real_v441 = REPO_ROOT / "dist" / "assets" / "v441"
    if (real_v441 / "client_catalog.msgpack").is_file():
        staged = tmp_path / "staged_v441"
        out_real = tmp_path / "out_v441"
        proc_real = subprocess.run(
            [
                sys.executable,
                str(BUILD_SCRIPT),
                "--version",
                "0.4.0-v441",
                "--stage-from",
                str(real_v441),
                "--assets-dir",
                str(staged),
                "--output-dir",
                str(out_real),
                "--check-only",
            ],
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert proc_real.returncode == 0, f"v441 preflight failed:\n{proc_real.stdout}"
        assert not (staged / "server_world.msgpack").exists()


def test_build_release_full_export_stub_pipeline(tmp_path: Path) -> None:
    """Full --export + --archive with relative --output-dir & fake Godot stub."""
    assets_dir = tmp_path / "assets"
    _create_synthetic_client_assets(assets_dir)
    tpl_dir = tmp_path / "templates" / "4.3.stable"
    tpl_dir.mkdir(parents=True)
    (tpl_dir / "linux_release.x86_64").write_bytes(b"TPL")

    stub = tmp_path / "fake_godot.py"
    stub.write_text(
        "#!/usr/bin/env python3\n"
        "import hashlib, pathlib, struct, sys\n"
        "args = sys.argv[1:]\n"
        "if args == ['--version']:\n"
        "    print('4.3.stable.official.77dcf97d8'); raise SystemExit(0)\n"
        "ws = pathlib.Path(args[args.index('--path') + 1])\n"
        "assert ws.is_absolute() and (ws / 'assets' / 'client_catalog.msgpack').is_file()\n"
        "assert (ws / 'assets' / 'atlases' / 'atlas_0.png.import').is_file()\n"
        "if '--import' in args:\n"
        "    (ws / '.godot').mkdir(exist_ok=True); raise SystemExit(0)\n"
        "out = pathlib.Path(args[-1])\n"
        "assert out.is_absolute()\n"
        "out.write_bytes(b'\\x7fELF')\n"
        "files = ['client_catalog.msgpack', 'client_animations.msgpack', 'atlases/atlas_0.png']\n"
        "entries = {f'res://assets/{f}': (ws / 'assets' / f).read_bytes() for f in files}\n"
        "hdr = struct.pack('<4sIIIIIQ16II', b'GDPC', 2, 4, 3, 0, 0, 0, *([0] * 16), len(entries))\n"
        "dc, pc, off = [], [], 0\n"
        "for k, v in entries.items():\n"
        "    rp = k.encode() + b'\\x00'\n"
        "    meta = struct.pack('<QQ16sI', off, len(v), hashlib.md5(v).digest(), 0)\n"
        "    dc.append(struct.pack('<I', len(rp)) + rp + meta)\n"
        "    pc.append(v); off += len(v)\n"
        "out.with_suffix('.pck').write_bytes(hdr + b''.join(dc) + b''.join(pc))\n",
        encoding="utf-8",
    )
    stub.chmod(stub.stat().st_mode | stat.S_IXUSR)

    proc = subprocess.run(
        [
            sys.executable,
            str(BUILD_SCRIPT),
            "--version",
            "0.4.0-stub",
            "--assets-dir",
            str(assets_dir),
            "--output-dir",
            "rel_out/linux",
            "--preset",
            "Linux/X11",
            "--godot-bin",
            str(stub),
            "--templates-dir",
            str(tmp_path / "templates"),
            "--export",
            "--archive",
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, f"Stub export failed:\n{proc.stdout}\n{proc.stderr}"
    out_dir = tmp_path / "rel_out" / "linux"
    manifest = json.loads((out_dir / "release_manifest.json").read_text(encoding="utf-8"))
    assert manifest["r2_prefix"] == "releases/0.4.0-stub/linux-x86_64"
    names = {a["filename"] for a in manifest["artifacts"]}
    assert names == {
        "OneLifeNext-0.4.0-stub.x86_64",
        "OneLifeNext-0.4.0-stub.pck",
        "OneLifeNext-0.4.0-stub-linux-x86_64.tar.gz",
    }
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
    _create_synthetic_client_assets(assets_dir)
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
    _create_synthetic_client_assets(assets_dir, anim_data_version=999)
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

    _create_synthetic_client_assets(assets_dir, anim_data_version=441)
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
        _stage_client_assets(assets_dir, assets_dir / "sub")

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


def test_main_scene_smoke_without_plugin() -> None:
    """main.tscn headless smoke test must pass with zero dependency on addons/onelife_tools."""
    proc = subprocess.run(
        [
            _find_godot(),
            "--headless",
            "--path",
            str(CLIENT_DIR),
            "--script",
            "res://tests/test_scene_smoke.gd",
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, f"Scene smoke failed:\n{proc.stdout}\n{proc.stderr}"
    assert "SCRIPT ERROR" not in proc.stderr


def test_build_release_default_ws_url_injection(tmp_path: Path) -> None:
    """--default-ws-url injects assets/client_endpoint.txt into isolated workspace & PCK only."""
    assets_dir = tmp_path / "assets"
    _create_synthetic_client_assets(assets_dir)
    target_url = "wss://play.example.com/ws-9f8e7d6c"

    ws = _BUILD_MOD.prepare_export_workspace(
        CLIENT_DIR, assets_dir, tmp_path / "ws_url", default_ws_url=target_url
    )
    ep = ws / "assets" / "client_endpoint.txt"
    assert ep.is_file()
    assert ep.read_text(encoding="utf-8").strip() == target_url
    assert not (CLIENT_DIR / "assets").exists()

    tpl_dir = tmp_path / "templates" / "4.3.stable"
    tpl_dir.mkdir(parents=True)
    (tpl_dir / "linux_release.x86_64").write_bytes(b"TPL")

    stub = tmp_path / "fake_godot_url.py"
    stub.write_text(
        "#!/usr/bin/env python3\n"
        "import hashlib, pathlib, struct, sys\n"
        "args = sys.argv[1:]\n"
        "if args == ['--version']:\n"
        "    print('4.3.stable.official.77dcf97d8'); raise SystemExit(0)\n"
        "ws = pathlib.Path(args[args.index('--path') + 1])\n"
        "assert (ws / 'assets' / 'client_endpoint.txt').is_file()\n"
        "if '--import' in args:\n"
        "    (ws / '.godot').mkdir(exist_ok=True); raise SystemExit(0)\n"
        "out = pathlib.Path(args[-1])\n"
        "out.write_bytes(b'\\x7fELF')\n"
        "files = [\n"
        "    'client_catalog.msgpack',\n"
        "    'client_animations.msgpack',\n"
        "    'atlases/atlas_0.png',\n"
        "    'client_endpoint.txt',\n"
        "]\n"
        "entries = {f'res://assets/{f}': (ws / 'assets' / f).read_bytes() for f in files}\n"
        "hdr = struct.pack('<4sIIIIIQ16II', b'GDPC', 2, 4, 3, 0, 0, 0, *([0] * 16), len(entries))\n"
        "dc, pc, off = [], [], 0\n"
        "for k, v in entries.items():\n"
        "    rp = k.encode() + b'\\x00'\n"
        "    meta = struct.pack('<QQ16sI', off, len(v), hashlib.md5(v).digest(), 0)\n"
        "    dc.append(struct.pack('<I', len(rp)) + rp + meta)\n"
        "    pc.append(v); off += len(v)\n"
        "out.with_suffix('.pck').write_bytes(hdr + b''.join(dc) + b''.join(pc))\n",
        encoding="utf-8",
    )
    stub.chmod(stub.stat().st_mode | stat.S_IXUSR)

    out_dir = tmp_path / "rel_url"
    proc = subprocess.run(
        [
            sys.executable,
            str(BUILD_SCRIPT),
            "--version",
            "0.4.1-url",
            "--assets-dir",
            str(assets_dir),
            "--output-dir",
            str(out_dir),
            "--preset",
            "Linux/X11",
            "--godot-bin",
            str(stub),
            "--templates-dir",
            str(tmp_path / "templates"),
            "--default-ws-url",
            target_url,
            "--export",
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, (
        f"Stub export with --default-ws-url failed:\n{proc.stdout}\n{proc.stderr}"
    )
    pck_paths = _VERIFY_MOD.verify_pck_contents(out_dir / "OneLifeNext-0.4.1-url.pck")
    assert "assets/client_endpoint.txt" in pck_paths
    assert not (CLIENT_DIR / "assets").exists()
