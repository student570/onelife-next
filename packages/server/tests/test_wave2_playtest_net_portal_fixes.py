"""Wave 2 Track D regression tests: WS gateway, InternalAdmin, R2 backup & WebPortal fixes."""

from __future__ import annotations

import gzip
import inspect
import json
import time
import urllib.parse
from pathlib import Path
from typing import cast

import anyio
import h11
import msgspec
import pytest
import wsproto
import wsproto.events
from onelife_portal.db_readonly import ReadOnlyPortalDB
from onelife_portal.http_helpers import sanitize_json_value
from onelife_portal.routes_admin import handle_admin_issue_activation_token
from onelife_portal.server import WebPortalServer
from onelife_schema import (
    PROTOCOL_VERSION,
    SERVER_WORLD_SCHEMA_VERSION,
    AuthLogin,
    AuthResult,
    ServerWorldBundle,
    decode_server_msg,
    encode_msg,
)
from onelife_server.auth.account_store import AccountStore
from onelife_server.net import internal_admin as internal_admin_mod
from onelife_server.net import ws_gateway_frame as ws_gateway_frame_mod
from onelife_server.net.admin_handlers import AdminRouteContext, dispatch_internal_admin_route
from onelife_server.net.internal_admin import AdminStatusSnapshot, InternalAdminServer
from onelife_server.net.ws_gateway import WSGateway
from onelife_server.net.ws_gateway_conn import (
    _SessionSlot,  # pyright: ignore[reportPrivateUsage]
)
from onelife_server.persistence import r2_backup as r2_backup_mod
from onelife_server.persistence.sqlite_schema import open_wal_connection
from onelife_server.persistence.sqlite_writer import AppendEvent, PersistenceWorker
from onelife_server.world.tick_engine import TickBroadcast, TickEngine
from wsproto.frame_protocol import CloseReason

_TEST_ADMIN_TOK = "wave2-test-internal-tok"


def _minimal_bundle() -> ServerWorldBundle:
    return ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=441,
        source_commit="wave2-d",
        objects={},
        categories={},
        transitions=(),
        ground_heat={0: 0.0},
    )


def _init_db(db_path: Path) -> None:
    open_wal_connection(db_path).close()


def _make_gw(
    tmp_path: Path, *, store: AccountStore | None = None, queue_size: int = 16
) -> tuple[PersistenceWorker, TickEngine, WSGateway]:
    worker = PersistenceWorker(db_path=tmp_path / "world.sqlite", flush_interval_sec=0.05)
    worker.start()
    engine = TickEngine(world_bundle=_minimal_bundle(), persistence=worker, account_store=store)
    gw = WSGateway(
        host="127.0.0.1",
        port=0,
        expected_protocol_version=PROTOCOL_VERSION,
        expected_data_version=441,
        max_connections=8,
        handshake_timeout_sec=2.0,
        max_ws_message_bytes=65536,
        outbound_queue_size=queue_size,
        tick_engine=engine,
        persistence=worker,
    )
    return worker, engine, gw


async def _raw_http(port: int, raw_req: bytes) -> tuple[int, dict[str, object]]:
    stream = await anyio.connect_tcp("127.0.0.1", port)
    status_code, body = 0, bytearray()
    async with stream:
        await stream.send(raw_req)
        buf = bytearray()
        with anyio.move_on_after(3.0):
            while True:
                chunk = await stream.receive(4096)
                if not chunk:
                    break
                buf.extend(chunk)
                if b"\r\n\r\n" in buf:
                    hdr_raw, rest = bytes(buf).split(b"\r\n\r\n", 1)
                    lines = hdr_raw.decode("latin-1").split("\r\n")
                    status_code = int(lines[0].split(" ", 2)[1])
                    cl = next(
                        (
                            int(line.split(":", 1)[1].strip())
                            for line in lines[1:]
                            if line.lower().startswith("content-length:")
                        ),
                        0,
                    )
                    body = bytearray(rest)
                    while len(body) < cl and (more := await stream.receive(4096)):
                        body.extend(more)
                    break
    parsed: object = json.loads(body.decode("utf-8")) if body else {}
    assert isinstance(parsed, dict)
    return status_code, {str(k): v for k, v in cast(dict[object, object], parsed).items()}


async def _ws_connect(port: int) -> tuple[anyio.abc.SocketStream, wsproto.WSConnection]:
    stream = await anyio.connect_tcp("127.0.0.1", port)
    ws = wsproto.WSConnection(wsproto.ConnectionType.CLIENT)
    await stream.send(ws.send(wsproto.events.Request(host=f"127.0.0.1:{port}", target="/ws")))
    with anyio.fail_after(2.0):
        while True:
            data = await stream.receive(4096)
            assert data
            ws.receive_data(data)
            if any(isinstance(ev, wsproto.events.AcceptConnection) for ev in ws.events()):
                return stream, ws


async def _wait_ws_close(
    stream: anyio.abc.SocketStream, ws: wsproto.WSConnection
) -> wsproto.events.CloseConnection | None:
    with anyio.move_on_after(2.0):
        while True:
            data = await stream.receive(4096)
            if not data:
                return None
            ws.receive_data(data)
            for ev in ws.events():
                if isinstance(ev, wsproto.events.CloseConnection):
                    return ev
    return None


def _post_admin(
    ctx: AdminRouteContext, target: str, payload: dict[str, object]
) -> tuple[int, dict[str, object]]:
    res = dispatch_internal_admin_route("POST", target, json.dumps(payload).encode("utf-8"), ctx)
    assert res is not None
    return res


def test_fix1_dispatch_broadcast_skips_unauthenticated_session(tmp_path: Path) -> None:
    """Fix 1: dispatch_broadcast skips unauthenticated slots during login handshake."""

    async def _run() -> None:
        worker, _engine, gw = _make_gw(tmp_path, queue_size=1)
        try:
            send_s, recv_s = anyio.create_memory_object_stream[bytes](max_buffer_size=1)
            send_s.send_nowait(b"initial_welcome")
            scope = anyio.CancelScope()
            slot = _SessionSlot(
                session_id=1,
                send_stream=send_s,
                cancel_scope=scope,
                peer_ip="127.0.0.1",
                authenticated=False,
            )
            gw._sessions[1] = slot  # pyright: ignore[reportPrivateUsage]
            gw.dispatch_broadcast(
                TickBroadcast(per_session_packets={1: [b"delta_1", b"delta_2"]}, tick_number=1)
            )
            assert slot.closing is False and scope.cancel_called is False

            slot.authenticated = True
            gw.dispatch_broadcast(
                TickBroadcast(per_session_packets={1: [b"delta_3"]}, tick_number=2)
            )
            assert slot.closing is True and scope.cancel_called is True
            send_s.close()
            recv_s.close()
        finally:
            await anyio.to_thread.run_sync(worker.shutdown_and_flush)

    anyio.run(_run)


def test_fix2_admin_write_returns_200_with_audit_warning(tmp_path: Path) -> None:
    """Fix 2: committed admin writes return 200 + auditWarning=True if audit enqueue fails."""

    class _AuditFailingPersistence(PersistenceWorker):
        def can_accept_event(self) -> bool:
            return True

        def enqueue_critical_event(self, event: AppendEvent) -> bool:
            del event
            return False

    worker = _AuditFailingPersistence(db_path=tmp_path / "admin.sqlite", flush_interval_sec=0.05)
    worker.start()
    try:
        store = AccountStore(require_local_auth=True)
        ctx = AdminRouteContext(account_store=store, persistence=worker)
        mod = {"id": "news", "title": "News", "enabled": True, "type": "markdown"}
        bob: dict[str, object] = {
            "email": "bob@example.com",
            "key": "BobSecret123!",
            "role": "player",
            "status": "active",
        }
        calls: list[tuple[str, dict[str, object]]] = [
            (
                "/internal/activate",
                {"email": "alice@example.com", "soulId": "soul-alice", "key": "SecretKey123!"},
            ),
            ("/internal/accounts/upsert", bob),
            ("/internal/bind-soul", {"identifier": "bob@example.com", "soulId": "soul-bob"}),
            ("/internal/accounts/status", {"identifier": "bob@example.com", "status": "disabled"}),
            ("/internal/portal-modules", {"modules": [mod]}),
            ("/internal/accounts/delete", {"email": "bob@example.com"}),
        ]
        for target, payload in calls:
            st, body = _post_admin(ctx, target, payload)
            assert st == 200 and body["ok"] is True and body["auditWarning"] is True, target
        assert store.get_by_email("alice@example.com") is not None
        assert store.get_by_email("bob@example.com") is None
        assert len(ctx.portal_modules) == 1
    finally:
        worker.shutdown_and_flush()


def test_fix3_portal_sanitizes_events_and_returns_500_on_crash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fix 3: bytes/NaN/non-str keys sanitize cleanly; unhandled errors return HTTP 500 JSON."""
    db_path = tmp_path / "portal.sqlite"
    conn = open_wal_connection(db_path)
    raw_payload = msgspec.msgpack.encode(
        {
            "action": "test_binary",
            "blob": b"\xde\xad\xbe\xef",
            "score": float("nan"),
            "inf": float("inf"),
            "nested": {42: bytearray(b"\x01\x02")},
        }
    )
    try:
        conn.execute(
            "INSERT INTO append_events(event_type, ts_ms, payload) VALUES (?, ?, ?)",
            ("admin_audit", 1_700_000_000_000, raw_payload),
        )
        conn.commit()
    finally:
        conn.close()

    audit = ReadOnlyPortalDB(db_path).get_audit_log(limit=10)
    assert len(audit) == 1
    item = audit[0]
    assert item["blob"] == "deadbeef" and item["score"] is None and item["inf"] is None
    assert item["nested"] == {"42": "0102"}
    assert '"deadbeef"' in json.dumps(sanitize_json_value(item), allow_nan=False)

    async def _run_500() -> None:
        portal = WebPortalServer(
            host="127.0.0.1", port=0, db_path=db_path, admin_port=1, admin_token=_TEST_ADMIN_TOK
        )

        async def _boom(*_args: object, **_kwargs: object) -> None:
            raise RuntimeError("simulated_crash")

        monkeypatch.setattr(portal, "_dispatch_request", _boom)
        async with anyio.create_task_group() as tg:
            port = int(await tg.start(portal.serve))
            status, payload = await _raw_http(
                port, b"GET /health HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n"
            )
            assert status == 500 and payload == {"error": "internal_server_error"}
            tg.cancel_scope.cancel()

    anyio.run(_run_500)


def test_fix4_internal_admin_concurrency_128_and_queued_acquire(tmp_path: Path) -> None:
    """Fix 4: InternalAdminServer capacity is 128 and queues briefly instead of instant drop."""
    assert internal_admin_mod._MAX_CONCURRENT_CLIENTS == 128  # pyright: ignore[reportPrivateUsage]

    async def _run() -> None:
        worker = PersistenceWorker(db_path=tmp_path / "adm128.sqlite", flush_interval_sec=0.05)
        worker.start()
        try:
            srv = InternalAdminServer(
                host="127.0.0.1",
                port=0,
                admin_token=_TEST_ADMIN_TOK,
                persistence=worker,
                status_provider=lambda: AdminStatusSnapshot(tick=1, connections=0),
            )
            limiter = srv._conn_limiter  # pyright: ignore[reportPrivateUsage]
            assert limiter.total_tokens == 128
            limiter.total_tokens = 1
            await limiter.acquire_on_behalf_of("holder")

            async def _release_soon() -> None:
                await anyio.sleep(0.1)
                limiter.release_on_behalf_of("holder")

            async with anyio.create_task_group() as tg:
                port = int(await tg.start(srv.serve))
                tg.start_soon(_release_soon)
                status, payload = await _raw_http(
                    port, b"GET /health HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n"
                )
                assert status == 200 and payload["status"] == "ok"
                tg.cancel_scope.cancel()
        finally:
            await anyio.to_thread.run_sync(worker.shutdown_and_flush)

    anyio.run(_run)


def test_fix5_ws_64b_fragment_cap_and_no_duplicate_bounds_check(tmp_path: Path) -> None:
    """Fix 5: >128 non-final 64B fragments are rejected; no duplicate validate_client_msg_bounds."""
    assert "validate_client_msg_bounds" not in inspect.getsource(
        ws_gateway_frame_mod.handle_client_payload
    )

    async def _run() -> None:
        worker, _engine, gw = _make_gw(tmp_path)
        try:
            async with anyio.create_task_group() as tg:
                port = int(await tg.start(gw.serve))
                stream, ws = await _ws_connect(port)
                async with stream:
                    wire = b"".join(
                        ws.send(wsproto.events.BytesMessage(data=b"x" * 64, message_finished=False))
                        for _ in range(129)
                    )
                    await stream.send(wire)
                    close_ev = await _wait_ws_close(stream, ws)
                    assert close_ev is not None
                    assert close_ev.code == CloseReason.POLICY_VIOLATION
                    assert close_ev.reason == "too_many_fragments"
                tg.cancel_scope.cancel()
        finally:
            await anyio.to_thread.run_sync(worker.shutdown_and_flush)

    anyio.run(_run)


def test_fix6_session_replacement_sends_ws_close_4001(tmp_path: Path) -> None:
    """Fix 6: replacing an active session sends CloseConnection(4001, 'session_replaced')."""

    async def _run() -> None:
        store = AccountStore(require_local_auth=True)
        store.activate_account("alice@example.com", "AliceSecret123!", soul_id="soul-alice")
        worker, _engine, gw = _make_gw(tmp_path, store=store)
        try:
            async with anyio.create_task_group() as tg:
                port = int(await tg.start(gw.serve))
                s1, ws1 = await _ws_connect(port)
                s2, ws2 = await _ws_connect(port)
                async with s1, s2:
                    login_pkt = encode_msg(
                        AuthLogin(
                            protocol_version=PROTOCOL_VERSION,
                            data_version=441,
                            identifier="alice@example.com",
                            key="AliceSecret123!",
                        )
                    )
                    await s1.send(ws1.send(wsproto.events.Message(data=login_pkt)))
                    authed1 = False
                    with anyio.fail_after(2.0):
                        while not authed1:
                            data = await s1.receive(4096)
                            assert data
                            ws1.receive_data(data)
                            for ev in ws1.events():
                                if (
                                    isinstance(ev, wsproto.events.BytesMessage)
                                    and ev.message_finished
                                    and isinstance(decode_server_msg(bytes(ev.data)), AuthResult)
                                ):
                                    authed1 = True

                    await s2.send(ws2.send(wsproto.events.Message(data=login_pkt)))
                    close_ev = await _wait_ws_close(s1, ws1)
                    assert close_ev is not None
                    assert close_ev.code == 4001 and close_ev.reason == "session_replaced"
                tg.cancel_scope.cancel()
        finally:
            await anyio.to_thread.run_sync(worker.shutdown_and_flush)

    anyio.run(_run)


def test_fix7_custom_activation_token_conflict_returns_409(tmp_path: Path) -> None:
    """Fix 7: issuing an existing unexpired custom token for another email returns 409."""

    async def _run() -> None:
        db_path = tmp_path / "tok.sqlite"
        _init_db(db_path)
        portal = WebPortalServer(
            host="127.0.0.1",
            port=0,
            db_path=db_path,
            admin_port=1,
            admin_token=_TEST_ADMIN_TOK,
            activation_tokens={"CUSTOM_TOKEN_1234567890": "alice@example.com"},
            activation_token_ttl_sec=600.0,
        )

        async def _call_issue(payload: dict[str, object]) -> tuple[int, dict[str, object]]:
            captured = bytearray()

            class _FakeStream:
                async def send(self, data: bytes) -> None:
                    captured.extend(data)

            conn = h11.Connection(h11.SERVER)
            conn.receive_data(b"POST /api/activation-tokens HTTP/1.1\r\nHost: localhost\r\n\r\n")
            while conn.next_event() is not h11.NEED_DATA:
                pass
            await handle_admin_issue_activation_token(
                portal,
                cast(anyio.abc.SocketStream, _FakeStream()),
                conn,
                json.dumps(payload).encode("utf-8"),
                "admin@example.com",
            )
            hdr, body = bytes(captured).split(b"\r\n\r\n", 1)
            status = int(hdr.decode("latin-1").split("\r\n", 1)[0].split(" ", 2)[1])
            parsed = cast(dict[object, object], json.loads(body.decode("utf-8")))
            return status, {str(k): v for k, v in parsed.items()}

        tok = "CUSTOM_TOKEN_1234567890"
        st, resp = await _call_issue({"email": "bob@example.com", "token": tok})
        assert st == 409 and resp == {"error": "token_already_exists"}
        assert portal.activation_tokens[tok][0] == "alice@example.com"
        st, resp = await _call_issue({"email": "alice@example.com", "token": tok})
        assert st == 200 and resp["ok"] is True
        portal.activation_tokens[tok] = ("alice@example.com", time.monotonic() - 10.0)
        st, resp = await _call_issue({"email": "bob@example.com", "token": tok})
        assert st == 200 and portal.activation_tokens[tok][0] == "bob@example.com"

    anyio.run(_run)


def test_fix8_early_413_and_r2_backup_sqlite_uri_encoding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fix 8: portal rejects Content-Length > 65536 early; r2_backup keeps ':' in SQLite URI."""

    async def _run_413() -> None:
        db_path = tmp_path / "early413.sqlite"
        _init_db(db_path)
        portal = WebPortalServer(
            host="127.0.0.1", port=0, db_path=db_path, admin_port=1, admin_token=_TEST_ADMIN_TOK
        )
        async with anyio.create_task_group() as tg:
            port = int(await tg.start(portal.serve))
            hdr_only = (
                b"POST /api/activate HTTP/1.1\r\n"
                b"Host: 127.0.0.1\r\n"
                b"Content-Type: application/json\r\n"
                b"Content-Length: 70000\r\n\r\n"
            )
            status, payload = await _raw_http(port, hdr_only)
            assert status == 413 and payload == {"error": "payload_too_large"}
            tg.cancel_scope.cancel()

    anyio.run(_run_413)

    seen_safes: list[str] = []
    real_quote = urllib.parse.quote

    def _spy_quote(string: str, safe: str = "/") -> str:
        seen_safes.append(safe)
        return real_quote(string, safe=safe)

    monkeypatch.setattr(r2_backup_mod.urllib.parse, "quote", _spy_quote)
    src_db = tmp_path / "src.sqlite"
    _init_db(src_db)
    snap = tmp_path / "snap.sqlite"
    _, raw_sha, _ = r2_backup_mod.create_online_sqlite_snapshot(src_db, snap)
    gz_path = tmp_path / "snap.sqlite.gz"
    with snap.open("rb") as f_in, gzip.GzipFile(gz_path, mode="wb") as f_out:
        f_out.write(f_in.read())
    r2_backup_mod.restore_and_verify_backup(
        gz_path, tmp_path / "restored.sqlite", expected_raw_sha256=raw_sha
    )
    assert seen_safes == ["/:", "/:"]
    assert real_quote("C:/data/world.sqlite", safe="/:") == "C:/data/world.sqlite"
