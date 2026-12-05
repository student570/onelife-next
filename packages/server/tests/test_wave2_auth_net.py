"""Wave 2 regression tests for server auth, internal admin, and WebSocket gateway security."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import cast

import anyio
import h11
import msgspec
import pytest
import wsproto
import wsproto.events
from onelife_schema import (
    SERVER_WORLD_SCHEMA_VERSION,
    AuthLogin,
    AuthResult,
    RoleLevel,
    SayChat,
    ServerWorldBundle,
    decode_server_msg,
    encode_msg,
)
from onelife_server.auth.account_store import (
    AccountStore,
    hash_account_key,
    verify_account_key,
)
from onelife_server.net.admin_handlers import AdminRouteContext, dispatch_internal_admin_route
from onelife_server.net.internal_admin import AdminStatusSnapshot, InternalAdminServer
from onelife_server.net.ws_auth import LoginRateLimiter
from onelife_server.net.ws_gateway import WSGateway
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.tick_engine import TickEngine


def _minimal_bundle() -> ServerWorldBundle:
    return ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=441,
        source_commit="wave2-auth-net",
        objects={},
        categories={},
        transitions=(),
        ground_heat={0: 0.0},
    )


def test_p0_1_non_ascii_keys_no_typeerror_in_account_store(tmp_path: Path) -> None:
    """Non-ASCII keys must never raise TypeError in hmac.compare_digest."""
    tsv = tmp_path / "accounts.tsv"
    tsv.write_text(
        "email\tpure_key\trole\tstatus\tcreated_at\tnote\tsoul_id\n"
        "plain@test.local\tPLAIN_KEY\tplayer\tactive\t1000\t\t明文魂\n"
        "bad@test.local\tscrypt$bad$fmt\tplayer\tactive\t1000\t\t坏魂\n"
        "placeholder@test.local\tREPLACE_WITH_KEY\tplayer\tactive\t1000\t\t占位魂\n",
        encoding="utf-8",
    )
    store = AccountStore(tsv, require_local_auth=True)
    store.upsert_account("utf8@test.local", "密码🔑密钥", role=RoleLevel.PLAYER, soul_id="字符魂")

    assert verify_account_key("PLAIN_KEY", "非ASCII🔑") is False
    assert verify_account_key("REPLACE_WITH_KEY", "非ASCII🔑") is False
    assert verify_account_key("scrypt$bad", "非ASCII🔑") is False
    assert verify_account_key("scrypt$16$8$1$!!!$!!!", "非ASCII🔑") is False
    assert store.authenticate("plain@test.local", "非ASCII🔑").ok is False
    assert store.authenticate("bad@test.local", "非ASCII🔑").ok is False
    assert store.authenticate("placeholder@test.local", "非ASCII🔑").ok is False
    assert store.authenticate("nonexistent@test.local", "非ASCII🔑").ok is False
    assert store.authenticate("utf8@test.local", "密码🔑密钥").ok is True
    assert store.authenticate("utf8@test.local", "错误🔑").ok is False


def test_p0_1_internal_admin_non_ascii_token_returns_401(tmp_path: Path) -> None:
    """Non-ASCII X-Internal-Token must return 401 cleanly instead of raising TypeError."""
    worker = PersistenceWorker(tmp_path / "admin_tok.sqlite", flush_interval_sec=0.05)
    worker.start()

    async def _run() -> None:
        srv = InternalAdminServer(
            host="127.0.0.1",
            port=0,
            admin_token="ascii_secret_token",  # noqa: S106
            persistence=worker,
            status_provider=lambda: AdminStatusSnapshot(tick=0, connections=0),
        )
        async with anyio.create_task_group() as tg:
            port = await tg.start(srv.serve)
            stream = await anyio.connect_tcp("127.0.0.1", port)
            async with stream:
                conn = h11.Connection(h11.CLIENT)
                req = h11.Request(
                    method=b"GET",
                    target=b"/internal/accounts",
                    headers=[
                        (b"host", f"127.0.0.1:{port}".encode("ascii")),
                        (b"x-internal-token", b"\xe9\xe8\xffnon_ascii_token"),
                        (b"connection", b"close"),
                    ],
                )
                await stream.send(conn.send(req) + conn.send(h11.EndOfMessage()))
                status = 0
                while True:
                    ev = conn.next_event()
                    if ev is h11.NEED_DATA:
                        chunk = await stream.receive(4096)
                        if not chunk:
                            break
                        conn.receive_data(chunk)
                        continue
                    if isinstance(ev, h11.Response):
                        status = ev.status_code
                    elif isinstance(ev, h11.EndOfMessage):
                        break
                assert status == 401
            tg.cancel_scope.cancel()

    try:
        anyio.run(_run)
    finally:
        worker.shutdown_and_flush()


def test_p0_1_ws_gateway_connection_exception_does_not_crash_server(tmp_path: Path) -> None:
    """An unexpected exception inside one WS connection must not crash WSGateway.serve."""
    worker = PersistenceWorker(tmp_path / "ws_iso.sqlite", flush_interval_sec=0.05)
    persisted = worker.start()
    store = AccountStore(require_local_auth=True)
    store.upsert_account("ok@test.local", "GOOD_KEY", role=RoleLevel.PLAYER, soul_id="正常魂")
    engine = TickEngine(
        world_bundle=_minimal_bundle(),
        persistence=worker,
        persisted_chunks=persisted,
        account_store=store,
    )

    orig_auth = engine.authenticate_login

    def _flaky_auth(identifier: str, key: str):
        if identifier == "boom@test.local":
            raise RuntimeError("injected unexpected failure")
        return orig_auth(identifier, key)

    engine.authenticate_login = _flaky_auth  # type: ignore[method-assign]

    async def _run() -> None:
        gw = WSGateway(
            host="127.0.0.1",
            port=0,
            expected_protocol_version=1,
            expected_data_version=441,
            max_connections=8,
            handshake_timeout_sec=3.0,
            max_ws_message_bytes=65536,
            outbound_queue_size=32,
            tick_engine=engine,
            persistence=worker,
        )
        async with anyio.create_task_group() as tg:
            port = await tg.start(gw.serve)

            # Connection 1 triggers unexpected RuntimeError
            s1 = await anyio.connect_tcp("127.0.0.1", port)
            async with s1:
                c1 = wsproto.WSConnection(wsproto.ConnectionType.CLIENT)
                await s1.send(c1.send(wsproto.events.Request(host="127.0.0.1", target="/ws")))
                c1.receive_data(await s1.receive(4096))
                list(c1.events())
                login_boom = encode_msg(
                    AuthLogin(
                        protocol_version=1,
                        data_version=441,
                        identifier="boom@test.local",
                        key="x",
                    )
                )
                await s1.send(c1.send(wsproto.events.BytesMessage(data=login_boom)))
                with anyio.move_on_after(1.0):
                    try:
                        await s1.receive(4096)
                    except anyio.EndOfStream:
                        pass

            # Connection 2 must still succeed against the same live gateway
            s2 = await anyio.connect_tcp("127.0.0.1", port)
            async with s2:
                c2 = wsproto.WSConnection(wsproto.ConnectionType.CLIENT)
                await s2.send(c2.send(wsproto.events.Request(host="127.0.0.1", target="/ws")))
                c2.receive_data(await s2.receive(4096))
                list(c2.events())
                login_ok = encode_msg(
                    AuthLogin(
                        protocol_version=1,
                        data_version=441,
                        identifier="ok@test.local",
                        key="GOOD_KEY",
                    )
                )
                await s2.send(c2.send(wsproto.events.BytesMessage(data=login_ok)))
                got_auth_ok = False
                with anyio.move_on_after(2.0):
                    while not got_auth_ok:
                        chunk = await s2.receive(8192)
                        if not chunk:
                            break
                        c2.receive_data(chunk)
                        for ev in c2.events():
                            if isinstance(ev, wsproto.events.BytesMessage) and ev.message_finished:
                                msg = decode_server_msg(bytes(ev.data))
                                if isinstance(msg, AuthResult) and msg.ok:
                                    got_auth_ok = True
                                    break
                assert got_auth_ok
            tg.cancel_scope.cancel()

    try:
        anyio.run(_run)
    finally:
        worker.shutdown_and_flush()


def test_p1_2_default_hash_keys_and_scrypt_prefix_bypass_blocked(tmp_path: Path) -> None:
    """AccountStore defaults to hash_keys=True and hashes external 'scrypt$...' strings."""
    tsv = tmp_path / "hashed.tsv"
    store = AccountStore(tsv, require_local_auth=True)
    rec = store.upsert_account("alice@test.local", "SECRET_PASS_123", soul_id="爱丽丝")
    assert rec.key.startswith("scrypt$")
    assert "SECRET_PASS_123" not in tsv.read_text(encoding="utf-8")
    assert store.authenticate("alice@test.local", "SECRET_PASS_123").ok is True

    # Passing a pre-crafted 'scrypt$...' string externally MUST still be hashed
    crafted_hash = hash_account_key("inner_secret")
    rec_ext = store.upsert_account("mallory@test.local", crafted_hash, soul_id="恶意魂")
    assert rec_ext.key != crafted_hash
    assert store.authenticate("mallory@test.local", "inner_secret").ok is False
    assert store.authenticate("mallory@test.local", crafted_hash).ok is True

    # Explicit key_is_hashed=True preserves a pre-hashed scrypt string without double-hashing
    rec_pre = store.upsert_account(
        "prehashed@test.local", crafted_hash, key_is_hashed=True, soul_id="预哈希"
    )
    assert rec_pre.key == crafted_hash
    assert store.authenticate("prehashed@test.local", "inner_secret").ok is True


def test_p1_3_get_by_email_and_prevent_soul_id_key_cloning(tmp_path: Path) -> None:
    """Passing a victim's soul_id as email with empty key must not clone victim's key."""
    worker = PersistenceWorker(tmp_path / "upsert.sqlite", flush_interval_sec=0.05)
    worker.start()
    try:
        store = AccountStore(tmp_path / "accounts.tsv", require_local_auth=True)
        orig = store.upsert_account(
            "victim@test.local", "VICTIM_SECRET", role=RoleLevel.ADMIN, soul_id="受害魂"
        )
        assert store.get_by_email("victim@test.local") is not None
        assert store.get_by_email("受害魂") is None

        ctx = AdminRouteContext(account_store=store, persistence=worker)
        # Attempt to upsert using soul_id as email with empty key
        body = json.dumps({"email": "受害魂", "key": "", "role": "admin"}).encode("utf-8")
        res = dispatch_internal_admin_route("POST", "/internal/accounts/upsert", body, ctx)
        assert res is not None
        st, payload = res
        assert st == 400 and payload.get("error") == "email_and_key_required"
        assert store.get_by_email("受害魂") is None

        # Updating existing email with empty key preserves existing hashed key atomically
        upd_body = json.dumps(
            {
                "email": "victim@test.local",
                "key": "",
                "role": "admin",
                "status": "active",
                "soulId": "受害魂",
                "note": "updated_note",
            }
        ).encode("utf-8")
        res_upd = dispatch_internal_admin_route("POST", "/internal/accounts/upsert", upd_body, ctx)
        assert res_upd is not None
        st_u, _ = res_upd
        assert st_u == 200
        updated = store.get_by_email("victim@test.local")
        assert updated is not None
        assert updated.key == orig.key
        assert updated.note == "updated_note"
        assert store.authenticate("victim@test.local", "VICTIM_SECRET").ok is True
    finally:
        worker.shutdown_and_flush()


def test_p1_6_ws_large_chunked_message_allowed_and_tiny_fragments_blocked(tmp_path: Path) -> None:
    """Large single frames split over >32 TCP chunks succeed; >32 tiny fragments are rejected."""
    worker = PersistenceWorker(tmp_path / "ws_frag.sqlite", flush_interval_sec=0.05)
    persisted = worker.start()
    store = AccountStore(require_local_auth=True, hash_keys=False)
    store.upsert_account("bigmsg@test.local", "k")
    engine = TickEngine(
        world_bundle=_minimal_bundle(),
        persistence=worker,
        persisted_chunks=persisted,
        account_store=store,
    )

    async def _run() -> None:
        gw = WSGateway(
            host="127.0.0.1",
            port=0,
            expected_protocol_version=1,
            expected_data_version=441,
            max_connections=8,
            handshake_timeout_sec=3.0,
            max_ws_message_bytes=65536,
            outbound_queue_size=64,
            tick_engine=engine,
            persistence=worker,
            max_fragments_per_msg=8,
        )
        async with anyio.create_task_group() as tg:
            port = await tg.start(gw.serve)

            # 1. Legitimate large binary frame (~10 KiB) sent in 20 TCP chunks of 512B (>64B each)
            s1 = await anyio.connect_tcp("127.0.0.1", port)
            async with s1:
                c1 = wsproto.WSConnection(wsproto.ConnectionType.CLIENT)
                await s1.send(c1.send(wsproto.events.Request(host="127.0.0.1", target="/ws")))
                c1.receive_data(await s1.receive(4096))
                list(c1.events())
                login_pkt = encode_msg(
                    AuthLogin(
                        protocol_version=1,
                        data_version=441,
                        identifier="bigmsg@test.local",
                        key="k",
                    )
                )
                await s1.send(c1.send(wsproto.events.BytesMessage(data=login_pkt)))
                # Wait for AuthResult(ok=True)
                authed = False
                with anyio.move_on_after(2.0):
                    while not authed:
                        data = await s1.receive(8192)
                        if not data:
                            break
                        c1.receive_data(data)
                        for ev in c1.events():
                            if isinstance(ev, wsproto.events.BytesMessage) and ev.message_finished:
                                m = decode_server_msg(bytes(ev.data))
                                if isinstance(m, AuthResult) and m.ok:
                                    authed = True
                                    break
                assert authed

                # Build a valid ~10 KiB SayChat payload (will fail bounds, NOT too_many_fragments)
                # or a valid msgpack map with unknown padding field ignored by decoder
                big_payload = msgspec.msgpack.encode(
                    {"t": "say_chat", "text": "hi", "pad": "x" * 10240}
                )
                wire = c1.send(wsproto.events.BytesMessage(data=big_payload))
                # Drip in 512-byte TCP segments (>20 chunks > max_fragments_per_msg=8)
                for i in range(0, len(wire), 512):
                    await s1.send(wire[i : i + 512])
                    await anyio.sleep(0.002)
                # Follow up with a normal SayChat to prove connection stayed open
                normal_pkt = encode_msg(SayChat(text="still alive"))
                await s1.send(c1.send(wsproto.events.BytesMessage(data=normal_pkt)))
                await anyio.sleep(0.05)
                assert gw.connection_count() == 1

            # 2. Tiny-fragment attack (>8 non-final fragments of 1 byte each) MUST be closed
            s2 = await anyio.connect_tcp("127.0.0.1", port)
            async with s2:
                c2 = wsproto.WSConnection(wsproto.ConnectionType.CLIENT)
                await s2.send(c2.send(wsproto.events.Request(host="127.0.0.1", target="/ws")))
                c2.receive_data(await s2.receive(4096))
                list(c2.events())
                for _ in range(10):
                    await s2.send(
                        c2.send(wsproto.events.BytesMessage(data=b"a", message_finished=False))
                    )
                    await anyio.sleep(0.002)
                close_reason = ""
                with anyio.move_on_after(2.0):
                    while not close_reason:
                        chunk = await s2.receive(4096)
                        if not chunk:
                            break
                        c2.receive_data(chunk)
                        for ev in c2.events():
                            if isinstance(ev, wsproto.events.CloseConnection):
                                close_reason = ev.reason
                                break
                assert close_reason == "too_many_fragments"

            tg.cancel_scope.cancel()

    try:
        anyio.run(_run)
    finally:
        worker.shutdown_and_flush()


def test_p1_6_login_rate_limiter_blocks_single_ip_cross_account_spray() -> None:
    """Single IP spraying failures across many distinct accounts must be rate-limited."""
    limiter = LoginRateLimiter(threshold=5, ip_threshold=6, window_sec=60.0)
    ip = "198.51.100.42"
    for i in range(5):
        cnt, backoff = limiter.record_failure(ip, f"user{i}@test.local")
        assert cnt == 1
        assert backoff == 0.0
    # 6th failure on a brand-new identifier hits ip_threshold=6
    cnt6, backoff6 = limiter.record_failure(ip, "user5@test.local")
    assert cnt6 == 6
    assert backoff6 >= 1.0
    assert limiter.check_blocked_seconds(ip, "never_seen_before@test.local") > 0.0

    # Resetting one identifier must NOT clear the IP spray block
    limiter.reset(ip, "user0@test.local")
    assert limiter.check_blocked_seconds(ip, "user0@test.local") > 0.0

    # A different IP is unaffected
    assert limiter.check_blocked_seconds("203.0.113.7", "user0@test.local") == 0.0


def test_p2_7_verify_account_key_runs_dummy_scrypt_on_non_scrypt_branches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Non-scrypt branches in verify_account_key must execute equivalent dummy scrypt."""
    calls: list[int] = []
    real_scrypt = hashlib.scrypt

    def _counting_scrypt(*args: object, **kwargs: object) -> bytes:
        calls.append(1)
        return cast(bytes, real_scrypt(*args, **kwargs))  # type: ignore[arg-type]

    monkeypatch.setattr(hashlib, "scrypt", _counting_scrypt)

    assert verify_account_key("LEGACY_PLAINTEXT", "LEGACY_PLAINTEXT") is True
    assert len(calls) == 1
    assert verify_account_key("LEGACY_PLAINTEXT", "WRONG") is False
    assert len(calls) == 2
    assert verify_account_key("REPLACE_WITH_KEY", "x") is False
    assert len(calls) == 3
    assert verify_account_key("scrypt$malformed", "x") is False
    assert len(calls) == 4
