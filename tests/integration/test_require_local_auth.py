"""Integration tests for --require-local-auth strict admission on ServerRuntime."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import cast

import anyio
import msgspec
import pytest
from onelife_schema import (
    PROTOCOL_VERSION,
    SERVER_WORLD_SCHEMA_VERSION,
    ServerObjectDef,
    ServerWorldBundle,
)
from onelife_server.bot import HeadlessBot
from onelife_server.config import ServerConfig
from onelife_server.runtime import BoundPorts, ServerRuntime


def _make_minimal_world_bundle() -> ServerWorldBundle:
    obj = ServerObjectDef(
        id=31,
        raw_description="Wild Gooseberry",
        base_name="Wild Gooseberry",
        biomes=(0,),
        permanent=False,
        min_pickup_age=3,
        max_pickup_age=-1,
        containable=True,
        contain_size=1.0,
        vert_slot_rot=0.0,
        held_in_hand=True,
        rideable=False,
        blocks_walking=False,
        left_blocking_radius=0,
        right_blocking_radius=0,
        map_chance=0.0,
        heat_value=0,
        r_value=0.0,
        food_value=1,
        speed_mult=1.0,
        clothing="n",
        deadly_distance=0,
        use_distance=1,
        num_slots=0,
        slot_size=1.0,
        slot_time_stretch=1.0,
        slots_locked=False,
        num_uses=1,
        use_chance=1.0,
        is_person=False,
        race=0,
        person_no_spawn=False,
        male=False,
        death_marker=False,
        home_marker=False,
        floor=False,
        floor_hugging=False,
        wall_layer=False,
        apocalypse_trigger=False,
        monument_step=False,
        monument_done=False,
        monument_call=False,
        become_use_target=-1,
        var_is_numeral=False,
        use_var_serial_numbers=False,
    )
    return ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=441,
        source_commit="test",
        objects={31: obj},
        categories={},
        transitions=(),
        ground_heat={},
    )


def _write_accounts_tsv(path: Path) -> None:
    path.write_text(
        "\n".join(
            [
                "email\tpure_key\trole\tstatus\tcreated_at\tnote\tsoul_id",
                "admin@test.local\tADMIN_KEY_123\tadmin\tactive\t0\t\tSOUL_ADMIN_1",
                "player1@test.local\tPLAYER_KEY_123\tplayer\tactive\t0\t\t",
                "pending@test.local\tPENDING_KEY_123\tplayer\tpending\t0\t\t",
                "banned@test.local\tBANNED_KEY_123\tplayer\tbanned\t0\t\t",
            ]
        )
        + "\n",
        encoding="utf-8",
    )


async def _fetch_admin_status(admin_port: int, admin_token: str) -> dict[str, object]:
    stream = await anyio.connect_tcp("127.0.0.1", admin_port)
    async with stream:
        req = (
            f"GET /health HTTP/1.1\r\n"
            f"Host: 127.0.0.1:{admin_port}\r\n"
            f"x-internal-token: {admin_token}\r\n"
            f"Connection: close\r\n\r\n"
        ).encode()
        await stream.send(req)
        raw = bytearray()
        while True:
            try:
                chunk = await stream.receive(4096)
            except anyio.EndOfStream:
                break
            if not chunk:
                break
            raw.extend(chunk)
    _, _, body = bytes(raw).partition(b"\r\n\r\n")
    obj: object = json.loads(body.decode("utf-8"))
    assert isinstance(obj, dict)
    return {str(k): v for k, v in cast(dict[object, object], obj).items()}


def test_require_local_auth_rejects_invalid_and_accepts_valid(tmp_path: Path) -> None:
    """With require_local_auth=True, only active accounts with matching keys may enter."""
    world_path = tmp_path / "server_world.msgpack"
    world_path.write_bytes(msgspec.msgpack.encode(_make_minimal_world_bundle()))
    accounts_path = tmp_path / "accounts.tsv"
    _write_accounts_tsv(accounts_path)
    db_path = tmp_path / "world.sqlite"
    admin_token = "test-admin-token"  # noqa: S105

    cfg = ServerConfig(
        server_world_path=world_path,
        db_path=db_path,
        ws_host="127.0.0.1",
        ws_port=0,
        admin_host="127.0.0.1",
        admin_port=0,
        admin_token=admin_token,
        accounts_tsv_path=accounts_path,
        require_local_auth=True,
    )
    runtime = ServerRuntime(cfg)

    async def _run() -> None:
        stop_ev = anyio.Event()
        async with anyio.create_task_group() as tg:

            async def _start_runtime(
                *, task_status: anyio.abc.TaskStatus[BoundPorts] = anyio.TASK_STATUS_IGNORED
            ) -> None:
                await runtime.run(
                    install_signal_handlers=False,
                    external_stop_event=stop_ev,
                    task_status=task_status,
                )

            ports = await tg.start(_start_runtime)
            ws_port = ports.ws_port
            admin_port = ports.admin_port

            try:
                cases = [
                    ("unknown@test.local", "ANY_KEY", "auth_failed"),
                    ("player1@test.local", "", "auth_failed"),
                    ("player1@test.local", "WRONG_KEY", "auth_failed"),
                    ("pending@test.local", "PENDING_KEY_123", "auth_failed"),
                    ("banned@test.local", "BANNED_KEY_123", "auth_failed"),
                ]
                for identifier, key, expected_code in cases:
                    bot = HeadlessBot("127.0.0.1", ws_port)
                    await bot.connect()
                    try:
                        auth, welcome = await bot.login(
                            identifier,
                            key=key,
                            protocol_version=PROTOCOL_VERSION,
                            data_version=441,
                        )
                        assert auth.ok is False
                        assert auth.error_code == expected_code
                        assert welcome is None
                    finally:
                        await bot.close()

                await anyio.sleep(0.05)
                status = await _fetch_admin_status(admin_port, admin_token)
                assert status["connections"] == 0

                # Valid active account with matching key succeeds
                ok_bot = HeadlessBot("127.0.0.1", ws_port)
                await ok_bot.connect()
                try:
                    auth_ok, welcome_ok = await ok_bot.login(
                        "player1@test.local",
                        key="PLAYER_KEY_123",
                        protocol_version=PROTOCOL_VERSION,
                        data_version=441,
                    )
                    assert auth_ok.ok is True
                    assert welcome_ok is not None
                    assert welcome_ok.player_entity_id > 0
                finally:
                    await ok_bot.close()
            finally:
                stop_ev.set()

    anyio.run(_run)

    # Verify only 1 player_spawn event was persisted (for the single valid login)
    con = sqlite3.connect(db_path)
    try:
        rows = con.execute("SELECT event_type FROM append_events;").fetchall()
        assert len(rows) == 1
    finally:
        con.close()


def test_cli_parses_require_local_auth(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """onelife_server.cli --require-local-auth sets ServerConfig.require_local_auth=True."""
    from onelife_server import cli as server_cli

    captured: list[ServerConfig] = []

    class _FakeRuntime:
        def __init__(self, config: ServerConfig) -> None:
            captured.append(config)

        async def run(self) -> None:
            return None

    def _noop_logging(**_kw: object) -> None:
        return None

    monkeypatch.setattr(server_cli, "ServerRuntime", _FakeRuntime)
    monkeypatch.setattr(server_cli, "configure_logging", _noop_logging)

    rc = server_cli.main(
        [
            "--world",
            str(tmp_path / "world.msgpack"),
            "--db",
            str(tmp_path / "world.sqlite"),
            "--accounts-tsv",
            str(tmp_path / "accounts.tsv"),
            "--require-local-auth",
        ]
    )
    assert rc == 0
    assert len(captured) == 1
    assert captured[0].require_local_auth is True
