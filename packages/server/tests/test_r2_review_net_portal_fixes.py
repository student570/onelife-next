"""Regression tests for R2 Track D: WS gateway, auth, TSV, and web portal fixes."""

from __future__ import annotations

import json
from collections import deque
from pathlib import Path
from typing import cast

import anyio
import h11
import pytest
import wsproto.events
from onelife_portal.http_helpers import sanitize_json_value
from onelife_portal.pages_admin_scripts import ADMIN_SCRIPT
from onelife_portal.pages_portal import ACTIVATE_HTML, PORTAL_HTML
from onelife_portal.routes_admin import handle_admin_issue_activation_token
from onelife_portal.routes_admin_accounts import handle_admin_account_update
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
from onelife_server.auth.account_store import AccountStore
from onelife_server.auth.account_tsv import parse_accounts_tsv_lines
from onelife_server.net.ws_gateway import (
    _MAX_PENDING_POST_AUTH_PACKETS,  # pyright: ignore[reportPrivateUsage]
    WSGateway,
    _SessionSlot,  # pyright: ignore[reportPrivateUsage]
)
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.broadcaster import TickBroadcast
from onelife_server.world.tick_engine import TickEngine

_PROTO_VER: int = PROTOCOL_VERSION
_DATA_VER: int = 441


def _make_gw(
    tmp_path: Path, *, queue_size: int = 64
) -> tuple[PersistenceWorker, TickEngine, WSGateway]:
    worker = PersistenceWorker(db_path=tmp_path / "r2d.sqlite", flush_interval_sec=0.05)
    worker.start()
    store = AccountStore(require_local_auth=True)
    store.upsert_account(
        "alice@example.com", "AliceSecret123!", role=RoleLevel.PLAYER, status="active"
    )
    bundle = ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=_DATA_VER,
        source_commit="r2-d",
        objects={},
        categories={},
        transitions=(),
        ground_heat={0: 0.0},
    )
    engine = TickEngine(world_bundle=bundle, persistence=worker, account_store=store)
    gw = WSGateway(
        host="127.0.0.1",
        port=0,
        expected_protocol_version=_PROTO_VER,
        expected_data_version=_DATA_VER,
        max_connections=16,
        handshake_timeout_sec=5.0,
        max_ws_message_bytes=65536,
        outbound_queue_size=queue_size,
        tick_engine=engine,
        persistence=worker,
    )
    return worker, engine, gw


class _CaptureSocketStream:
    """Minimal SocketStream double capturing raw HTTP response bytes."""

    def __init__(self) -> None:
        self.buf = bytearray()

    async def send(self, data: bytes) -> None:
        self.buf.extend(data)


def _parse_http_json(raw: bytes) -> tuple[int, dict[str, object]]:
    head, _, body = raw.partition(b"\r\n\r\n")
    status_line = head.split(b"\r\n", 1)[0].decode("ascii")
    status = int(status_line.split(" ")[1])
    parsed: object = json.loads(body.decode("utf-8"))
    assert isinstance(parsed, dict)
    return status, {str(k): v for k, v in cast(dict[object, object], parsed).items()}


def test_f1_unauthenticated_broadcast_buffered_and_flushed_after_login(tmp_path: Path) -> None:
    """F1: packets broadcast during handshake are buffered and flushed after initial snapshot."""

    async def _run() -> None:
        worker, _engine, gw = _make_gw(tmp_path, queue_size=64)
        try:
            send_s, recv_s = anyio.create_memory_object_stream[bytes](max_buffer_size=64)
            scope = anyio.CancelScope()
            slot = _SessionSlot(
                session_id=1,
                send_stream=send_s,
                cancel_scope=scope,
                peer_ip="127.0.0.1",
                authenticated=False,
            )
            gw._sessions[1] = slot  # pyright: ignore[reportPrivateUsage]

            # Simulate incremental deltas arriving while slot is still unauthenticated
            delta_1 = b"delta_tick_1"
            delta_2 = b"delta_tick_2"
            gw.dispatch_broadcast(TickBroadcast(per_session_packets={1: [delta_1]}, tick_number=1))
            gw.dispatch_broadcast(TickBroadcast(per_session_packets={1: [delta_2]}, tick_number=2))
            assert slot.pending_post_auth_packets == [delta_1, delta_2]
            assert slot.closing is False and scope.cancel_called is False

            sent_ws: list[wsproto.events.Event] = []

            async def _ws_send(ev: wsproto.events.Event) -> None:
                sent_ws.append(ev)

            login_payload = encode_msg(
                AuthLogin(
                    protocol_version=_PROTO_VER,
                    data_version=_DATA_VER,
                    identifier="alice@example.com",
                    key="AliceSecret123!",
                )
            )
            ok = await gw._handle_payload(login_payload, slot, _ws_send)  # pyright: ignore[reportPrivateUsage]
            assert ok is True
            assert slot.authenticated is True
            assert slot.pending_post_auth_packets == []

            frames: list[bytes] = []
            while True:
                try:
                    frames.append(recv_s.receive_nowait())
                except anyio.WouldBlock:
                    break

            assert len(frames) >= 5
            assert isinstance(decode_server_msg(frames[0]), AuthResult)
            assert isinstance(decode_server_msg(frames[1]), WelcomeSnapshot)
            # Buffered deltas must arrive strictly after initial snapshot in FIFO order
            assert frames[-2:] == [delta_1, delta_2]

            send_s.close()
            recv_s.close()
        finally:
            await anyio.to_thread.run_sync(worker.shutdown_and_flush)

    anyio.run(_run)


def test_f1_pending_post_auth_buffer_overflow_disconnects(tmp_path: Path) -> None:
    """F1: exceeding pending_post_auth_packets cap disconnects slow unauthenticated session."""

    async def _run() -> None:
        worker, _engine, gw = _make_gw(tmp_path, queue_size=8)
        try:
            send_s, recv_s = anyio.create_memory_object_stream[bytes](max_buffer_size=8)
            scope = anyio.CancelScope()
            slot = _SessionSlot(
                session_id=7,
                send_stream=send_s,
                cancel_scope=scope,
                peer_ip="127.0.0.1",
                authenticated=False,
            )
            gw._sessions[7] = slot  # pyright: ignore[reportPrivateUsage]

            # Fill exactly to cap -> still alive
            at_cap = [b"p"] * _MAX_PENDING_POST_AUTH_PACKETS
            gw.dispatch_broadcast(TickBroadcast(per_session_packets={7: at_cap}, tick_number=1))
            assert slot.closing is False and scope.cancel_called is False
            assert len(slot.pending_post_auth_packets) == _MAX_PENDING_POST_AUTH_PACKETS

            # One more packet exceeds cap -> disconnect & clear buffer
            gw.dispatch_broadcast(
                TickBroadcast(per_session_packets={7: [b"overflow"]}, tick_number=2)
            )
            assert slot.closing is True
            assert scope.cancel_called is True
            assert slot.pending_post_auth_packets == []
            send_s.close()
            recv_s.close()
        finally:
            await anyio.to_thread.run_sync(worker.shutdown_and_flush)

    anyio.run(_run)


def test_f2_replaced_session_ids_sets_4001_override_and_sends_4001_close(tmp_path: Path) -> None:
    """F2: TickBroadcast.replaced_session_ids ensures 4001 close even after pending clear."""

    async def _run() -> None:
        worker, engine, gw = _make_gw(tmp_path, queue_size=16)
        try:
            # Spawn session 1, then replace it with session 2
            engine.spawn_player_session(
                1, "alice", role=RoleLevel.PLAYER, account_email="alice@example.com"
            )
            engine.spawn_player_session(
                2, "alice", role=RoleLevel.PLAYER, account_email="alice@example.com"
            )
            broadcast = engine.step_once()
            assert 1 in broadcast.replaced_session_ids
            assert 1 in broadcast.disconnect_session_ids
            # _pending_replaced_sids is already cleared by step_once()
            assert engine._pending_replaced_sids == []  # pyright: ignore[reportPrivateUsage]

            send_s, recv_s = anyio.create_memory_object_stream[bytes](max_buffer_size=16)
            scope = anyio.CancelScope()
            slot = _SessionSlot(
                session_id=1,
                send_stream=send_s,
                cancel_scope=scope,
                peer_ip="127.0.0.1",
                authenticated=True,
            )
            gw._sessions[1] = slot  # pyright: ignore[reportPrivateUsage]

            closed_events: list[wsproto.events.CloseConnection] = []

            async def _ws_send(ev: wsproto.events.Event) -> None:
                if isinstance(ev, wsproto.events.CloseConnection):
                    closed_events.append(ev)

            async with anyio.create_task_group() as tg:
                tg.start_soon(gw._writer_loop, recv_s, _ws_send, tg.cancel_scope, 1)  # pyright: ignore[reportPrivateUsage]
                await anyio.sleep(0.01)
                gw.dispatch_broadcast(broadcast)
                assert gw._session_close_overrides.get(1) == (4001, "session_replaced")  # pyright: ignore[reportPrivateUsage]

            assert len(closed_events) == 1
            assert closed_events[0].code == 4001
            assert closed_events[0].reason == "session_replaced"
        finally:
            await anyio.to_thread.run_sync(worker.shutdown_and_flush)

    anyio.run(_run)


def test_f3_sanitize_json_value_depth_limit_and_circular_ref() -> None:
    """F3: sanitize_json_value guards against deep recursion and circular references."""
    # Deeply nested dict exceeding default max_depth=64
    deep: dict[str, object] = {"leaf": 1}
    for _ in range(80):
        deep = {"n": deep}
    sanitized_deep = sanitize_json_value(deep)
    encoded_deep = json.dumps(sanitized_deep, allow_nan=False)
    assert "[max_depth_exceeded]" in encoded_deep

    # Custom max_depth=2
    nested = {"a": {"b": {"c": 1}}}
    assert sanitize_json_value(nested, max_depth=2) == {"a": {"b": "[max_depth_exceeded]"}}

    # Direct circular dict and list
    cyc_dict: dict[str, object] = {}
    cyc_dict["self"] = cyc_dict
    assert sanitize_json_value(cyc_dict) == {"self": "[circular_ref]"}

    cyc_list: list[object] = []
    cyc_list.append(cyc_list)
    assert sanitize_json_value(cyc_list) == ["[circular_ref]"]

    # Shared non-cyclic sibling container must NOT be flagged as circular
    shared = {"x": 1}
    dag = {"left": shared, "right": shared}
    assert sanitize_json_value(dag) == {"left": {"x": 1}, "right": {"x": 1}}


def test_p2_admin_update_preserves_audit_warning() -> None:
    """P2: /api/accounts/update preserves upstream auditWarning on status and bind-soul paths."""

    class _FakeAdminClient:
        def __init__(self, responses: dict[str, tuple[int, dict[str, object]]]) -> None:
            self._responses = responses

        async def request_json(
            self, method: str, path: str, payload: dict[str, object] | None = None
        ) -> tuple[int, dict[str, object]]:
            del method, payload
            return self._responses[path]

    class _FakeWriteCtx:
        def __init__(self, client: _FakeAdminClient) -> None:
            self.admin_client = client  # type: ignore[assignment]

        def clear_admin_verify_cache(self) -> None:
            pass

        def record_portal_audit_actor(
            self,
            ts_start_ms: int,
            ts_end_ms: int,
            action: str,
            target_email: str | None,
            actor: str,
        ) -> None:
            del ts_start_ms, ts_end_ms, action, target_email, actor

        def revoke_subject_sessions(
            self, email: str, *, kinds: tuple[str, ...] = ("player", "admin")
        ) -> None:
            del email, kinds

    async def _run() -> None:
        base_acc: dict[str, object] = {
            "email": "bob@example.com",
            "role": "player",
            "status": "active",
            "soulId": None,
            "note": "",
        }
        # 1) Status-only update with auditWarning=True
        client1 = _FakeAdminClient(
            {
                "/internal/accounts/get": (200, {"ok": True, "account": base_acc}),
                "/internal/accounts/status": (200, {"ok": True, "auditWarning": True}),
            }
        )
        s1 = _CaptureSocketStream()
        c1 = h11.Connection(h11.SERVER)
        c1.receive_data(b"POST /api/accounts/update HTTP/1.1\r\nHost: localhost\r\n\r\n")
        c1.next_event()
        await handle_admin_account_update(
            _FakeWriteCtx(client1),  # type: ignore[arg-type]
            s1,  # type: ignore[arg-type]
            c1,
            {"email": "bob@example.com", "status": "disabled"},
            "admin@example.com",
        )
        st1, body1 = _parse_http_json(bytes(s1.buf))
        assert st1 == 200 and body1["ok"] is True and body1.get("auditWarning") is True

        # 2) Soul-bind-only update with auditWarning=True
        client2 = _FakeAdminClient(
            {
                "/internal/accounts/get": (200, {"ok": True, "account": base_acc}),
                "/internal/bind-soul": (200, {"ok": True, "auditWarning": True}),
            }
        )
        s2 = _CaptureSocketStream()
        c2 = h11.Connection(h11.SERVER)
        c2.receive_data(b"POST /api/accounts/update HTTP/1.1\r\nHost: localhost\r\n\r\n")
        c2.next_event()
        await handle_admin_account_update(
            _FakeWriteCtx(client2),  # type: ignore[arg-type]
            s2,  # type: ignore[arg-type]
            c2,
            {"email": "bob@example.com", "soulId": "SoulBob"},
            "admin@example.com",
        )
        st2, body2 = _parse_http_json(bytes(s2.buf))
        assert st2 == 200 and body2["ok"] is True and body2.get("auditWarning") is True

    anyio.run(_run)


def test_p2_account_tsv_header_and_reserved_email_rejection() -> None:
    """P2: TSV only skips header on first content line; upsert_account rejects reserved 'email'."""
    lines = [
        "# comment line",
        "",
        "email\tpure_key\trole\tstatus\tcreated_at\tnote\tsoul_id",
        "alice@example.com\tk1\tplayer\tactive\t100\t\t",
    ]
    parsed, _ = parse_accounts_tsv_lines(lines)
    assert list(parsed.keys()) == ["alice@example.com"]

    # Headerless TSV where a later row has first column 'email' is not dropped as header
    headerless = [
        "alice@example.com\tk1\tplayer\tactive\t100\t\t",
        "email\tk2\tplayer\tactive\t200\t\t",
    ]
    parsed2, _ = parse_accounts_tsv_lines(headerless)
    assert "alice@example.com" in parsed2 and "email" in parsed2

    store = AccountStore(require_local_auth=True)
    with pytest.raises(ValueError, match="reserved"):
        store.upsert_account("email", "Secret123!")
    with pytest.raises(ValueError, match="reserved"):
        store.upsert_account("  EMAIL  ", "Secret123!")


def test_p2_activation_token_rejects_control_chars_in_email() -> None:
    """P2: activation token issuance rejects control characters in email."""

    class _FakeRouteCtx:
        def __init__(self) -> None:
            self.activation_tokens: dict[str, tuple[str, float]] = {}
            self.activation_token_ttl_sec: float = 3600.0
            self.portal_audit_actors: deque[tuple[int, int, str, str | None, str]] = deque()

        def record_portal_audit_actor(
            self,
            ts_start_ms: int,
            ts_end_ms: int,
            action: str,
            target_email: str | None,
            actor: str,
        ) -> None:
            self.portal_audit_actors.append((ts_start_ms, ts_end_ms, action, target_email, actor))

    async def _run() -> None:
        ctx = _FakeRouteCtx()
        for bad_email in (
            "a\x00b@example.com",
            "a\x07b@example.com",
            "a\x1bb@example.com",
            "a\x7fb@example.com",
            "a@example.com\r\n",
            "\ta@example.com",
        ):
            s = _CaptureSocketStream()
            c = h11.Connection(h11.SERVER)
            c.receive_data(b"POST /api/activation-tokens HTTP/1.1\r\nHost: localhost\r\n\r\n")
            c.next_event()
            body = json.dumps({"email": bad_email}).encode("utf-8")
            await handle_admin_issue_activation_token(
                ctx,  # type: ignore[arg-type]
                s,  # type: ignore[arg-type]
                c,
                body,
                "admin@example.com",
            )
            st, resp = _parse_http_json(bytes(s.buf))
            assert st == 400 and resp == {"error": "invalid_email"}, repr(bad_email)

        # Normal email with surrounding spaces still succeeds
        s_ok = _CaptureSocketStream()
        c_ok = h11.Connection(h11.SERVER)
        c_ok.receive_data(b"POST /api/activation-tokens HTTP/1.1\r\nHost: localhost\r\n\r\n")
        c_ok.next_event()
        await handle_admin_issue_activation_token(
            ctx,  # type: ignore[arg-type]
            s_ok,  # type: ignore[arg-type]
            c_ok,
            json.dumps({"email": "  valid@example.com  "}).encode("utf-8"),
            "admin@example.com",
        )
        st_ok, resp_ok = _parse_http_json(bytes(s_ok.buf))
        assert st_ok == 200 and resp_ok["ok"] is True and resp_ok["email"] == "valid@example.com"

    anyio.run(_run)


def test_p2_frontend_fetch_wrapped_in_try_catch() -> None:
    """P2: portal/activate/admin frontend scripts wrap fetch() in try/catch with friendly errors."""
    for label, html in (
        ("PORTAL_HTML", PORTAL_HTML),
        ("ACTIVATE_HTML", ACTIVATE_HTML),
        ("ADMIN_SCRIPT", ADMIN_SCRIPT),
    ):
        assert "try {\n        r = await fetch(" in html, f"missing try/catch in {label}"
        assert "网络请求失败" in html, f"missing friendly network error message in {label}"
