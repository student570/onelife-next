"""Regression tests for R3 Track D: protocol, WS gateway, auth, and web portal fixes."""

from __future__ import annotations

import json
import threading
from collections import deque
from pathlib import Path
from typing import cast

import anyio
import h11
import onelife_schema as schema
import pytest
import wsproto.events
from anyio.streams.memory import MemoryObjectReceiveStream, MemoryObjectSendStream
from onelife_portal.http_helpers import resolve_client_ip
from onelife_portal.routes_admin import handle_admin_issue_activation_token
from onelife_portal.routes_admin_accounts import handle_admin_account_update
from onelife_server.auth.account_store import AccountStore
from onelife_server.auth.account_tsv import parse_accounts_tsv_lines, write_accounts_tsv_atomic
from onelife_server.net.admin_handlers import AdminRouteContext, dispatch_internal_admin_route
from onelife_server.net.ws_auth import LoginRateLimiter, handle_unauthenticated_login
from onelife_server.net.ws_gateway import (
    WSGateway,
    _SessionSlot,  # pyright: ignore[reportPrivateUsage]
)
from onelife_server.net.ws_gateway_conn import send_close_bounded
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.broadcaster import TickBroadcast
from onelife_server.world.tick_engine import TickEngine
from wsproto.frame_protocol import CloseReason

_PROTO_VER: int = schema.PROTOCOL_VERSION
_DATA_VER: int = 441


class _CaptureSocketStream:
    def __init__(self) -> None:
        self.buf = bytearray()

    async def send(self, data: bytes) -> None:
        self.buf.extend(data)


def _extract_ws_bytes(ev: wsproto.events.Event) -> bytes | None:
    if type(ev).__name__ in ("Message", "BytesMessage"):
        raw: object = getattr(ev, "data", None)
        return bytes(raw) if isinstance(raw, (bytes, bytearray)) else None
    return None


def _parse_http_json(raw: bytes) -> tuple[int, dict[str, object]]:
    head, _, body = raw.partition(b"\r\n\r\n")
    status_line = head.split(b"\r\n", 1)[0].decode("ascii")
    status = int(status_line.split(" ")[1])
    parsed: object = json.loads(body.decode("utf-8"))
    assert isinstance(parsed, dict)
    return status, {str(k): v for k, v in cast(dict[object, object], parsed).items()}


class _FakeRouteCtx:
    def __init__(self) -> None:
        self.activation_tokens: dict[str, tuple[str, float]] = {}
        self.activation_token_ttl_sec: float = 3600.0
        self.portal_audit_actors: deque[tuple[int, int, str, str | None, str]] = deque()

    def record_portal_audit_actor(self, *args: object) -> None:
        del args


async def _call_issue_token(
    ctx: _FakeRouteCtx, payload: dict[str, object]
) -> tuple[int, dict[str, object]]:
    s = _CaptureSocketStream()
    c = h11.Connection(h11.SERVER)
    c.receive_data(b"POST /api/activation-tokens HTTP/1.1\r\nHost: localhost\r\n\r\n")
    c.next_event()
    await handle_admin_issue_activation_token(
        ctx,  # type: ignore[arg-type]
        s,  # type: ignore[arg-type]
        c,
        json.dumps(payload).encode(),
        "admin@example.com",
    )
    return _parse_http_json(bytes(s.buf))


def _make_unauth_slot(
    gw: WSGateway, sid: int, buf: int = 64
) -> tuple[_SessionSlot, MemoryObjectSendStream[bytes], MemoryObjectReceiveStream[bytes]]:
    send_s, recv_s = anyio.create_memory_object_stream[bytes](max_buffer_size=buf)
    slot = _SessionSlot(
        session_id=sid,
        send_stream=send_s,
        cancel_scope=anyio.CancelScope(),
        peer_ip="127.0.0.1",
        authenticated=False,
    )
    gw._sessions[sid] = slot  # pyright: ignore[reportPrivateUsage]
    return slot, send_s, recv_s


def _make_gw(
    tmp_path: Path, *, queue_size: int = 64
) -> tuple[PersistenceWorker, TickEngine, WSGateway]:
    worker = PersistenceWorker(db_path=tmp_path / "r3d.sqlite", flush_interval_sec=0.05)
    worker.start()
    store = AccountStore(require_local_auth=True, hash_keys=False)
    store.upsert_account("alice@example.com", "AliceSecret123!", status="active")
    bundle = schema.ServerWorldBundle(
        schema_version=schema.SERVER_WORLD_SCHEMA_VERSION,
        data_version=_DATA_VER,
        source_commit="r3-d",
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


def test_p1_1_partial_account_update_avoids_rmw_toctou(tmp_path: Path) -> None:
    """P1-1: partial update patches only explicit fields under lock without RMW overwrite."""
    worker = PersistenceWorker(db_path=tmp_path / "p1_1.sqlite", flush_interval_sec=0.05)
    worker.start()
    try:
        store = AccountStore(tmp_path / "accounts.tsv", require_local_auth=True, hash_keys=False)
        store.upsert_account(
            "bob@example.com",
            "BobKey123!",
            role=schema.RoleLevel.ADMIN,
            status="active",
            soul_id="BobSoul",
            note="initial",
        )
        ctx = AdminRouteContext(account_store=store, persistence=worker)

        # Partial upsert via internal handler updates only note, preserving role/status/soulId/key
        res = dispatch_internal_admin_route(
            "POST",
            "/internal/accounts/upsert",
            json.dumps({"email": "bob@example.com", "partial": True, "note": "updated"}).encode(),
            ctx,
        )
        assert res is not None and res[0] == 200
        rec = store.get_by_email("bob@example.com")
        assert rec is not None
        assert (rec.note, rec.role, rec.status, rec.soul_id) == (
            "updated",
            schema.RoleLevel.ADMIN,
            "active",
            "BobSoul",
        )
        assert store.authenticate("bob@example.com", "BobKey123!").ok is True

        # Portal handler forwards only changed fields with partial=True, never calling /accounts/get
        calls: list[tuple[str, dict[str, object]]] = []

        class _FakeClient:
            async def request_json(
                self, method: str, path: str, payload: dict[str, object] | None = None
            ) -> tuple[int, dict[str, object]]:
                del method
                p_dict = dict(payload or {})
                calls.append((path, p_dict))
                out = dispatch_internal_admin_route("POST", path, json.dumps(p_dict).encode(), ctx)
                assert out is not None
                return out

        class _FakeWriteCtx:
            def __init__(self) -> None:
                self.admin_client = _FakeClient()  # type: ignore[assignment]

            def clear_admin_verify_cache(self) -> None: ...
            def record_portal_audit_actor(self, *args: object) -> None: ...
            def revoke_subject_sessions(self, *args: object, **kwargs: object) -> None: ...

        async def _run() -> None:
            s = _CaptureSocketStream()
            c = h11.Connection(h11.SERVER)
            c.receive_data(b"POST /api/accounts/update HTTP/1.1\r\nHost: localhost\r\n\r\n")
            c.next_event()
            await handle_admin_account_update(
                _FakeWriteCtx(),  # type: ignore[arg-type]
                s,  # type: ignore[arg-type]
                c,
                {"email": "bob@example.com", "note": "portal-note"},
                "admin@example.com",
            )
            st, body = _parse_http_json(bytes(s.buf))
            assert st == 200 and body.get("ok") is True

        anyio.run(_run)
        assert [p for p, _ in calls] == ["/internal/accounts/upsert"]
        sent = calls[0][1]
        assert sent["partial"] is True and sent["note"] == "portal-note"
        assert "role" not in sent and "status" not in sent and "soulId" not in sent
        rec2 = store.get_by_email("bob@example.com")
        assert (
            rec2 is not None and rec2.role == schema.RoleLevel.ADMIN and rec2.soul_id == "BobSoul"
        )
    finally:
        worker.shutdown_and_flush()


def test_p1_2_resolve_client_ip_ignores_spoofed_cf_unless_trusted() -> None:
    """P1-2: CF-Connecting-IP is ignored unless trust_cloudflare=True."""
    hdrs = {
        "cf-connecting-ip": "203.0.113.10",
        "x-real-ip": "198.51.100.20",
        "x-forwarded-for": "10.0.0.1, 198.51.100.30",
    }
    assert resolve_client_ip("127.0.0.1", hdrs, trust_proxy_headers=True) == "198.51.100.20"
    assert resolve_client_ip("::1", hdrs, trust_proxy_headers=True) == "198.51.100.20"
    hdrs_xff = {"cf-connecting-ip": "203.0.113.10", "x-forwarded-for": "10.0.0.1, 198.51.100.30"}
    assert resolve_client_ip("127.0.0.1", hdrs_xff, trust_proxy_headers=True) == "198.51.100.30"
    assert (
        resolve_client_ip("127.0.0.1", hdrs, trust_proxy_headers=True, trust_cloudflare=True)
        == "203.0.113.10"
    )
    assert (
        resolve_client_ip("10.0.0.5", hdrs, trust_proxy_headers=True, trust_cloudflare=True)
        == "10.0.0.5"
    )
    assert (
        resolve_client_ip("127.0.0.1", hdrs, trust_proxy_headers=False, trust_cloudflare=True)
        == "127.0.0.1"
    )


def test_p1_3_reject_hash_prefixed_and_control_char_emails(tmp_path: Path) -> None:
    """P1-3: '#' prefixed and control-char emails are rejected in store, TSV, and portal."""
    store = AccountStore(tmp_path / "accounts.tsv", require_local_auth=True, hash_keys=False)
    for bad in ("#admin@example.com", "  #comment@example.com", "a\x00b@example.com", "a\nb@x.com"):
        with pytest.raises(ValueError):
            store.upsert_account(bad, "Secret123!")
        with pytest.raises(ValueError):
            store.patch_account(bad, note="x")
    with pytest.raises(ValueError, match="'#'"):
        write_accounts_tsv_atomic(
            tmp_path / "bad.tsv",
            [("#ghost@example.com", "k1", "player", "active", "1", "", "")],
        )

    parsed, _ = parse_accounts_tsv_lines(
        [
            "email\tpure_key\trole\tstatus\tcreated_at\tnote\tsoul_id",
            "#ghost@example.com\tk1\tplayer\tactive\t1\t\t",
            "bad\x00@example.com\tk2\tplayer\tactive\t2\t\t",
            "good@example.com\tk3\tplayer\tactive\t3\t\t",
        ]
    )
    assert list(parsed.keys()) == ["good@example.com"]

    async def _run() -> None:
        ctx = _FakeRouteCtx()
        for bad_email in ("#ghost@example.com", "  #ghost@example.com", "email"):
            st, resp = await _call_issue_token(ctx, {"email": bad_email})
            assert st == 400 and resp == {"error": "invalid_email"}

    anyio.run(_run)


def test_p1_4_initial_snapshot_and_pending_packets_monotonic_server_tick(tmp_path: Path) -> None:
    """P1-4: pending EntityDeltaBatch with server_tick <= snapshot_tick are skipped."""

    async def _run() -> None:
        worker, engine, gw = _make_gw(tmp_path, queue_size=64)
        try:
            for _ in range(5):
                engine.step_once()
            assert engine.tick_count == 5

            slot, send_s, recv_s = _make_unauth_slot(gw, 1, 64)

            dummy_ent = schema.EntityDelta(
                entity_id=99, object_id=1, x=0.0, y=0.0, facing=0, age=1.0
            )
            stale_4 = schema.encode_msg(
                schema.EntityDeltaBatch(server_tick=4, entities=(dummy_ent,))
            )
            stale_5 = schema.encode_msg(
                schema.EntityDeltaBatch(server_tick=5, entities=(dummy_ent,))
            )
            fresh_6 = schema.encode_msg(
                schema.EntityDeltaBatch(server_tick=6, entities=(dummy_ent,))
            )
            gw.dispatch_broadcast(
                TickBroadcast(per_session_packets={1: [stale_4, stale_5, fresh_6]}, tick_number=6)
            )

            async def _ws_send(_ev: wsproto.events.Event) -> None:
                pass

            login_payload = schema.encode_msg(
                schema.AuthLogin(
                    protocol_version=_PROTO_VER,
                    data_version=_DATA_VER,
                    identifier="alice@example.com",
                    key="AliceSecret123!",
                )
            )
            ok = await gw._handle_payload(login_payload, slot, _ws_send)  # pyright: ignore[reportPrivateUsage]
            assert ok is True

            delta_ticks: list[int] = []
            while True:
                try:
                    raw = recv_s.receive_nowait()
                except anyio.WouldBlock:
                    break
                msg = schema.decode_server_msg(raw)
                if isinstance(msg, schema.EntityDeltaBatch):
                    delta_ticks.append(msg.server_tick)

            assert delta_ticks == [5, 6]
            send_s.close()
            recv_s.close()
        finally:
            await anyio.to_thread.run_sync(worker.shutdown_and_flush)

    anyio.run(_run)


def test_p1_5_unauthenticated_death_preserves_death_summary_and_close_frame(
    tmp_path: Path,
) -> None:
    """P1-5: unauthenticated session dying still flushes DeathSummary + WS Close frame."""

    async def _run() -> None:
        worker, _engine, gw = _make_gw(tmp_path, queue_size=16)
        try:
            slot, _send_s, recv_s = _make_unauth_slot(gw, 1, 16)

            death_pkt = schema.encode_msg(
                schema.DeathSummary(
                    age_years=0,
                    character_name="Alice",
                    lineage_eve_id=1,
                    death_reason="starvation",
                    yum_bonus=0,
                    active_bond_count=0,
                )
            )
            sent_events: list[wsproto.events.Event] = []

            async def _ws_send(ev: wsproto.events.Event) -> None:
                sent_events.append(ev)

            writer_fn = gw._writer_loop  # pyright: ignore[reportPrivateUsage]
            async with anyio.create_task_group() as tg:
                tg.start_soon(writer_fn, recv_s, _ws_send, tg.cancel_scope, 1, slot.writer_done)
                await anyio.sleep(0.01)
                gw.dispatch_broadcast(
                    TickBroadcast(
                        per_session_packets={1: [death_pkt]},
                        disconnect_session_ids=(1,),
                        tick_number=1,
                    )
                )
                with anyio.fail_after(1.5):
                    await slot.writer_done.wait()

            msg_payloads = [b for e in sent_events if (b := _extract_ws_bytes(e)) is not None]
            closes = [e for e in sent_events if isinstance(e, wsproto.events.CloseConnection)]
            assert len(msg_payloads) == 1 and isinstance(
                schema.decode_server_msg(msg_payloads[0]), schema.DeathSummary
            )
            assert len(closes) == 1 and closes[0].code == CloseReason.NORMAL_CLOSURE
        finally:
            await anyio.to_thread.run_sync(worker.shutdown_and_flush)

    anyio.run(_run)


def test_p2_1_concurrent_login_inflight_limit_blocks_burst(tmp_path: Path) -> None:
    """P2-1: per-IP in-flight concurrency cap rejects burst before scrypt thread dispatch."""
    limiter = LoginRateLimiter(max_inflight_per_ip=2)
    assert [limiter.try_acquire_inflight("1.2.3.4") for _ in range(3)] == [True, True, False]
    limiter.release_inflight("1.2.3.4")
    assert limiter.try_acquire_inflight("1.2.3.4") is True
    for _ in range(2):
        limiter.release_inflight("1.2.3.4")

    async def _run() -> None:
        worker, engine, _gw = _make_gw(tmp_path, queue_size=16)
        gate = threading.Event()
        entered = threading.Event()
        orig_auth = engine.authenticate_login

        def _slow_auth(ident: str, key: str) -> object:
            entered.set()
            gate.wait(timeout=3.0)
            return orig_auth(ident, key)

        engine.authenticate_login = _slow_auth  # type: ignore[method-assign]
        try:
            rl = LoginRateLimiter(max_inflight_per_ip=1)
            rejected_codes: list[str] = []

            async def _attempt(sid: int) -> None:
                send_s, recv_s = anyio.create_memory_object_stream[bytes](max_buffer_size=8)

                async def _ws_send(ev: wsproto.events.Event) -> None:
                    raw_b = _extract_ws_bytes(ev)
                    if raw_b is not None:
                        m = schema.decode_server_msg(raw_b)
                        if isinstance(m, schema.AuthResult) and not m.ok:
                            rejected_codes.append(m.error_code)

                try:
                    await handle_unauthenticated_login(
                        msg=schema.AuthLogin(
                            protocol_version=_PROTO_VER,
                            data_version=_DATA_VER,
                            identifier="alice@example.com",
                            key="wrong",
                        ),
                        session_id=sid,
                        send_stream=send_s,
                        ws_send=_ws_send,
                        send_close_bounded=send_close_bounded,
                        expected_protocol_version=_PROTO_VER,
                        expected_data_version=_DATA_VER,
                        persistence=worker,
                        tick_engine=engine,
                        peer_ip="198.51.100.7",
                        rate_limiter=rl,
                    )
                finally:
                    send_s.close()
                    recv_s.close()

            async with anyio.create_task_group() as tg:
                tg.start_soon(_attempt, 10)
                while not entered.is_set():
                    await anyio.sleep(0.01)
                # Second concurrent login from same IP hits max_inflight_per_ip=1 immediately
                await _attempt(11)
                assert schema.AuthErrorCode.RATE_LIMITED in rejected_codes
                gate.set()

            # After completion, inflight slot is released
            assert rl.try_acquire_inflight("198.51.100.7") is True
            rl.release_inflight("198.51.100.7")
        finally:
            gate.set()
            await anyio.to_thread.run_sync(worker.shutdown_and_flush)

    anyio.run(_run)


def test_p2_2_auth_error_code_rate_limited_in_schema_and_gdscript() -> None:
    """P2-2: AuthErrorCode.RATE_LIMITED exists in schema and generated_protocol.gd."""
    assert schema.AuthErrorCode.RATE_LIMITED == "rate_limited"
    gd_path = Path(__file__).resolve().parents[3] / "client/scripts/protocol/generated_protocol.gd"
    gd_text = gd_path.read_text(encoding="utf-8")
    assert 'const AUTH_ERROR_RATE_LIMITED: String = "rate_limited"' in gd_text
    assert '"RATE_LIMITED": "rate_limited",' in gd_text


def test_p2_3_activation_token_rejects_control_chars_and_unsafe_chars() -> None:
    """P2-3: custom activation tokens only allow ^[A-Za-z0-9_-]{16,128}$."""

    async def _run() -> None:
        ctx = _FakeRouteCtx()
        bad_tokens = (
            "valid_token_16ch\x00",
            "valid_token_16ch\x07",
            "valid_token_16ch\x1b",
            "valid_token_16ch\x7f",
            "valid_token_16ch\r\n",
            "valid token 16ch",
            "valid/token?16ch#x",
            "short_15_chars_",
            "a" * 129,
        )
        for bad_tok in bad_tokens:
            st, resp = await _call_issue_token(ctx, {"email": "ok@example.com", "token": bad_tok})
            assert st == 400 and resp == {"error": "invalid_token"}, repr(bad_tok)
        tok = "Valid_Token-2026_OK"
        st_ok, r_ok = await _call_issue_token(ctx, {"email": "ok@example.com", "token": tok})
        assert st_ok == 200 and r_ok["ok"] is True and r_ok["token"] == tok

    anyio.run(_run)
