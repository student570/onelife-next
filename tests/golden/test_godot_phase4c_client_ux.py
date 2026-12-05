"""Phase 4C Godot 4 Headless UX Tests: overhead label, focus isolation, chunked hydration."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
CLIENT_DIR = REPO_ROOT / "client"


def _find_godot() -> str:
    found = shutil.which("godot") or shutil.which("godot4")
    if found:
        return found
    local_bin = Path.home() / ".local" / "bin" / "godot"
    assert local_bin.is_file(), "Godot 4 binary not found"
    return str(local_bin)


def test_godot_phase4c_client_ux() -> None:
    godot = _find_godot()
    env = os.environ.copy()
    env["ONELIFE_ASSETS_DIR"] = "none"
    proc = subprocess.run(
        [
            godot,
            "--headless",
            "--path",
            str(CLIENT_DIR),
            "--script",
            "res://tests/test_phase4c_client_ux.gd",
        ],
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )
    assert proc.returncode == 0, f"Godot Phase 4C UX test failed:\n{proc.stdout}\n{proc.stderr}"
    assert "PHASE4C_CLIENT_UX_OK" in proc.stdout
