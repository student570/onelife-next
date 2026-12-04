"""Phase 4B / 4B.5 acceptance tests: check-only, stub export, scene smoke & WS URL injection."""

from __future__ import annotations

import hashlib
import json
import stat
import subprocess
import sys
from pathlib import Path

from .phase4b_release_helpers import (
    BUILD_SCRIPT,
    CLIENT_DIR,
    REPO_ROOT,
    create_synthetic_client_assets,
    find_godot,
    prepare_export_workspace,
    verify_pck_contents,
)


def test_build_release_check_only_and_real_assets(tmp_path: Path) -> None:
    """build_release.py --check-only --archive generates valid manifest & matching SHA256SUMS."""
    assets_dir = tmp_path / "client_assets"
    out_dir = tmp_path / "release_out"
    create_synthetic_client_assets(assets_dir)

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

    real_v441 = REPO_ROOT / "dist" / "assets" / "v437"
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
    create_synthetic_client_assets(assets_dir)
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


def test_main_scene_smoke_without_plugin() -> None:
    """main.tscn headless smoke test must pass with zero dependency on addons/onelife_tools."""
    proc = subprocess.run(
        [
            find_godot(),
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
    create_synthetic_client_assets(assets_dir)
    target_url = "wss://play.example.com/ws-9f8e7d6c"

    ws = prepare_export_workspace(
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
    pck_paths = verify_pck_contents(out_dir / "OneLifeNext-0.4.1-url.pck")
    assert "assets/client_endpoint.txt" in pck_paths
    assert not (CLIENT_DIR / "assets").exists()
