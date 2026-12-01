"""Unit tests for onelife_portal.cli argument parsing and --help."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest


def test_portal_cli_help() -> None:
    """`python -m onelife_portal.cli --help` exits 0 and documents expected flags."""
    proc = subprocess.run(
        [sys.executable, "-m", "onelife_portal.cli", "--help"],
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert proc.returncode == 0, proc.stderr
    assert "--db" in proc.stdout
    assert "--host" in proc.stdout
    assert "--port" in proc.stdout
    assert "--admin-port" in proc.stdout
    assert "--admin-token" in proc.stdout


def test_portal_cli_defaults_and_token_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Default host is 127.0.0.1 and --admin-token-file is loaded without os.environ."""
    from onelife_portal import cli as portal_cli
    from onelife_portal.server import WebPortalServer

    db_path = tmp_path / "world.sqlite"
    token_file = tmp_path / "admin.token"
    token_file.write_text("secret-token-from-file\n", encoding="utf-8")

    captured: list[tuple[str, int, str]] = []

    def _fake_run(fn: object, portal: WebPortalServer) -> None:
        del fn
        captured.append(
            (
                portal._host,  # pyright: ignore[reportPrivateUsage]
                portal._port,  # pyright: ignore[reportPrivateUsage]
                portal._admin_client._token,  # pyright: ignore[reportPrivateUsage]
            )
        )

    monkeypatch.setattr(portal_cli.anyio, "run", _fake_run)
    rc = portal_cli.main(
        [
            "--db",
            str(db_path),
            "--admin-token-file",
            str(token_file),
        ]
    )
    assert rc == 0
    assert captured == [("127.0.0.1", 8009, "secret-token-from-file")]


def test_portal_cli_requires_db() -> None:
    """Missing --db triggers argparse error exit code 2."""
    from onelife_portal import cli as portal_cli

    with pytest.raises(SystemExit) as exc_info:
        portal_cli.main([])
    assert exc_info.value.code == 2
