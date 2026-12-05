"""Regression tests for no-guest email+key login and 2-4 simplified Chinese soul naming."""

from __future__ import annotations

from pathlib import Path

import anyio
import pytest
import wsproto
import wsproto.events
from onelife_schema import (
    PROTOCOL_VERSION,
    SERVER_WORLD_SCHEMA_VERSION,
    AuthLogin,
    AuthResult,
    RoleLevel,
    ServerWorldBundle,
    WelcomeSnapshot,
    decode_server_msg,
    encode_msg,
)
from onelife_server.auth.account_crypto import (
    EMAIL_ERROR_MSG,
    EMPTY_KEY_ERROR_MSG,
    SOUL_ID_ERROR_MSG,
    is_valid_email,
    is_valid_soul_id,
)
from onelife_server.auth.account_store import AccountStore
from onelife_server.auth.account_tsv import parse_accounts_tsv_lines
from onelife_server.config import ServerConfig
from onelife_server.net.admin_handlers import (
    AdminRouteContext,
    _handle_activate,  # pyright: ignore[reportPrivateUsage]
    _handle_bind_soul,  # pyright: ignore[reportPrivateUsage]
)
from onelife_server.net.ws_gateway import WSGateway
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.tick_engine import TickEngine


def _bundle() -> ServerWorldBundle:
    return ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=441,
        source_commit="auth-soul-reg",
        objects={},
        categories={},
        transitions=(),
        ground_heat={0: 0.0},
    )


def test_server_config_enforces_local_auth_and_rejects_guest_mode(tmp_path: Path) -> None:
    cfg = ServerConfig(
        server_world_path=tmp_path / "w.msgpack",
        db_path=tmp_path / "w.sqlite",
    )
    assert cfg.require_local_auth is True
    with pytest.raises(ValueError, match="Guest login is disabled"):
        ServerConfig(
            server_world_path=tmp_path / "w.msgpack",
            db_path=tmp_path / "w.sqlite",
            require_local_auth=False,
        )


@pytest.mark.parametrize(
    "bad_email",
    [
        "",
        "   ",
        "guest_1",
        "player1",
        "not-an-email",
        "a@b",
        "@example.com",
        "a@.com",
        "a@b.",
        "a@b..com",
        "a b@example.com",
        "a@b@c.com",
        "a\n@example.com",
        "a\t@example.com",
        "x" * 65 + "@example.com",
        "a@" + "b" * 250 + ".com",
    ],
)
def test_account_store_rejects_invalid_emails_and_guests(bad_email: str) -> None:
    assert is_valid_email(bad_email) is False
    store = AccountStore(require_local_auth=False, hash_keys=False)
    store.upsert_account("valid@example.com", "good-key")
    dec = store.authenticate(bad_email, "good-key")
    assert dec.ok is False
    assert dec.error_code == "invalid_email"
    with pytest.raises(ValueError):
        store.upsert_account(bad_email, "good-key")


def test_account_store_rejects_empty_key_and_unregistered_email() -> None:
    store = AccountStore(require_local_auth=False, hash_keys=False)
    store.upsert_account("alice@example.com", "SecretKey123!")

    for bad_key in ("", "   ", "bad\nkey"):
        dec = store.authenticate("alice@example.com", bad_key)
        assert dec.ok is False
        assert dec.error_code == "empty_key"

    unreg = store.authenticate("stranger@example.com", "SecretKey123!")
    assert unreg.ok is False
    assert unreg.error_code == "auth_failed"

    ok = store.authenticate("alice@example.com", "SecretKey123!")
    assert ok.ok is True and ok.canonical_email == "alice@example.com"


async def _ws_attempt(port: int, identifier: str, key: str) -> tuple[AuthResult | None, bool]:
    stream = await anyio.connect_tcp("127.0.0.1", port)
    async with stream:
        ws = wsproto.WSConnection(wsproto.ConnectionType.CLIENT)
        await stream.send(ws.send(wsproto.events.Request(host=f"127.0.0.1:{port}", target="/")))
        ws.receive_data(await stream.receive(4096))
        _ = list(ws.events())
        pkt = encode_msg(
            AuthLogin(
                protocol_version=PROTOCOL_VERSION,
                data_version=441,
                identifier=identifier,
                key=key,
            )
        )
        await stream.send(ws.send(wsproto.events.BytesMessage(data=pkt)))
        auth_res: AuthResult | None = None
        saw_welcome = False
        with anyio.move_on_after(2.0):
            while auth_res is None or (auth_res.ok and not saw_welcome):
                try:
                    chunk = await stream.receive(8192)
                except anyio.EndOfStream:
                    break
                if not chunk:
                    break
                ws.receive_data(chunk)
                for ev in ws.events():
                    if isinstance(ev, wsproto.events.BytesMessage) and ev.message_finished:
                        msg = decode_server_msg(bytes(ev.data))
                        if isinstance(msg, AuthResult):
                            auth_res = msg
                        elif isinstance(msg, WelcomeSnapshot):
                            saw_welcome = True
                    elif isinstance(ev, wsproto.events.CloseConnection):
                        return auth_res, saw_welcome
        return auth_res, saw_welcome


def test_ws_gateway_rejects_guest_empty_invalid_email_empty_key_and_allows_valid(
    tmp_path: Path,
) -> None:
    async def _run() -> None:
        worker = PersistenceWorker(tmp_path / "ws_auth_reg.sqlite", flush_interval_sec=0.1)
        persisted = worker.start()
        store = AccountStore(tmp_path / "accounts.tsv", hash_keys=False)
        store.upsert_account("first@example.com", "FirstKey1!")
        store.upsert_account("bound@example.com", "BoundKey1!", soul_id="清风明月")
        engine = TickEngine(
            world_bundle=_bundle(),
            persistence=worker,
            persisted_chunks=persisted,
            account_store=store,
        )
        gw = WSGateway(
            host="127.0.0.1",
            port=0,
            expected_protocol_version=PROTOCOL_VERSION,
            expected_data_version=441,
            max_connections=16,
            handshake_timeout_sec=2.0,
            max_ws_message_bytes=65536,
            outbound_queue_size=32,
            tick_engine=engine,
            persistence=worker,
        )
        try:
            async with anyio.create_task_group() as tg:
                port = int(await tg.start(gw.serve))
                # Empty/whitespace account rejected at schema/gateway layer
                for blank_id in ("", "   "):
                    res_empty, wel_empty = await _ws_attempt(port, blank_id, "FirstKey1!")
                    assert wel_empty is False and (res_empty is None or res_empty.ok is False)

                # Guest and invalid email -> rejected with invalid_email
                for bad_id in ("guest_1", "player1", "a@b", "a b@c.com"):
                    res, wel = await _ws_attempt(port, bad_id, "FirstKey1!")
                    assert res is not None and res.ok is False and wel is False
                    assert res.error_code == "invalid_email"
                    assert res.message == EMAIL_ERROR_MSG

                # Empty key -> rejected
                res_k, wel_k = await _ws_attempt(port, "first@example.com", "")
                assert res_k is not None and res_k.ok is False and wel_k is False
                assert res_k.error_code == "empty_key"
                assert res_k.message == EMPTY_KEY_ERROR_MSG

                # Unregistered valid email -> rejected
                res_u, wel_u = await _ws_attempt(port, "nobody@example.com", "AnyKey1!")
                assert res_u is not None and res_u.ok is False and wel_u is False
                assert res_u.error_code == "auth_failed"

                # First-time login with valid email + correct key -> succeeds
                res_ok, wel_ok = await _ws_attempt(port, "first@example.com", "FirstKey1!")
                assert res_ok is not None and res_ok.ok is True and wel_ok is True

                # Bound-soul account logging in with email + correct key -> succeeds
                res_b, wel_b = await _ws_attempt(port, "bound@example.com", "BoundKey1!")
                assert res_b is not None and res_b.ok is True and wel_b is True

                tg.cancel_scope.cancel()
        finally:
            worker.shutdown_and_flush()

    anyio.run(_run)


@pytest.mark.parametrize(
    "bad_soul",
    [
        "",
        "明",
        "一二三四五",
        "Alice",
        "ab",
        "123",
        "明1",
        "明_月",
        "明-月",
        "明 月",
        "明！",
        "龍馬",
        "愛國",
        "繁體",
        "臺灣",
        "龍明",
    ],
)
def test_soul_id_rejects_invalid_and_traditional_names(bad_soul: str, tmp_path: Path) -> None:
    assert is_valid_soul_id(bad_soul) is False
    store = AccountStore(tmp_path / "soul.tsv", hash_keys=False)
    store.upsert_account("u@example.com", "Key123!")
    with pytest.raises(ValueError, match=SOUL_ID_ERROR_MSG):
        store.bind_soul_id("u@example.com", bad_soul)

    worker = PersistenceWorker(tmp_path / "soul.sqlite", flush_interval_sec=5.0)
    worker.start()
    try:
        ctx = AdminRouteContext(account_store=store, persistence=worker)
        st, body = _handle_bind_soul({"identifier": "u@example.com", "soulId": bad_soul}, ctx)
        assert st == 400
        if bad_soul.strip():
            assert body.get("error") == SOUL_ID_ERROR_MSG
        st_a, body_a = _handle_activate(
            {"email": "new@example.com", "soulId": bad_soul, "key": "Key123!"}, ctx
        )
        assert st_a == 400
        if bad_soul.strip():
            assert body_a.get("error") == SOUL_ID_ERROR_MSG
    finally:
        worker.shutdown_and_flush()


@pytest.mark.parametrize("good_soul", ["明月", "李小龙", "清风明月", "星辰", "春暖花开"])
def test_soul_id_accepts_2_to_4_simplified_chinese_chars(good_soul: str, tmp_path: Path) -> None:
    assert is_valid_soul_id(good_soul) is True
    tsv = tmp_path / "good_soul.tsv"
    store = AccountStore(tsv, hash_keys=False)
    rec = store.upsert_account("p@example.com", "Key123!", role=RoleLevel.PLAYER, soul_id=good_soul)
    assert rec.soul_id == good_soul

    parsed, by_soul = parse_accounts_tsv_lines(tsv.read_text(encoding="utf-8").splitlines())
    assert parsed["p@example.com"][6] == good_soul
    assert by_soul[good_soul.lower()] == "p@example.com"
