"""WebSocket unauthenticated login, version check, AccountStore auth & WelcomeSnapshot."""

from __future__ import annotations

import secrets
import time
from collections.abc import Awaitable, Callable

import anyio
import wsproto
import wsproto.events
from anyio.streams.memory import MemoryObjectSendStream
from onelife_schema import (
    AuthLogin,
    AuthResult,
    ClientMsg,
    EntityDeltaBatch,
    WelcomeSnapshot,
    encode_msg,
)
from wsproto.frame_protocol import CloseReason

from onelife_server.observability.logging import get_logger
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.tick_engine import TickEngine

WsSendFn = Callable[[wsproto.events.Event], Awaitable[None]]
_log = get_logger("ws_auth")

_LOGIN_FAIL_WINDOW_SEC: float = 60.0
_LOGIN_FAIL_THRESHOLD: int = 5
_LOGIN_MAX_BACKOFF_SEC: float = 60.0
_LOGIN_TRACKER_MAX_KEYS: int = 4096


class LoginRateLimiter:
    """In-memory per-(peer_ip, identifier) failed-login counter with exponential backoff."""

    def __init__(
        self,
        *,
        window_sec: float = _LOGIN_FAIL_WINDOW_SEC,
        threshold: int = _LOGIN_FAIL_THRESHOLD,
        max_backoff_sec: float = _LOGIN_MAX_BACKOFF_SEC,
        max_keys: int = _LOGIN_TRACKER_MAX_KEYS,
    ) -> None:
        self._window_sec = window_sec
        self._threshold = threshold
        self._max_backoff_sec = max_backoff_sec
        self._max_keys = max(1, max_keys)
        # key -> (fail_count, first_fail_ts, blocked_until_ts)
        self._entries: dict[tuple[str, str], tuple[int, float, float]] = {}

    def _evict_if_needed(self, now: float) -> None:
        if len(self._entries) < self._max_keys:
            return
        expired = [
            k
            for k, (_cnt, first_ts, blocked_until) in self._entries.items()
            if now - first_ts > self._window_sec and now >= blocked_until
        ]
        for k in expired:
            self._entries.pop(k, None)
        if len(self._entries) >= self._max_keys:
            unblocked = [
                k
                for k, (_cnt, _first_ts, blocked_until) in self._entries.items()
                if now >= blocked_until
            ]
            for k in unblocked:
                if len(self._entries) < self._max_keys:
                    break
                self._entries.pop(k, None)
        while len(self._entries) >= self._max_keys:
            soonest = min(self._entries, key=lambda k: self._entries[k][2])
            self._entries.pop(soonest, None)

    def check_blocked_seconds(self, peer_ip: str, identifier: str) -> float:
        now = time.monotonic()
        key = (peer_ip, identifier.strip().lower())
        entry = self._entries.get(key)
        if entry is None:
            return 0.0
        _cnt, first_ts, blocked_until = entry
        if now < blocked_until:
            return blocked_until - now
        if now - first_ts > self._window_sec:
            self._entries.pop(key, None)
        return 0.0

    def record_failure(self, peer_ip: str, identifier: str) -> tuple[int, float]:
        now = time.monotonic()
        key = (peer_ip, identifier.strip().lower())
        if key not in self._entries:
            self._evict_if_needed(now)
        entry = self._entries.get(key)
        if entry is None or (now - entry[1] > self._window_sec and now >= entry[2]):
            cnt = 1
            first_ts = now
        else:
            cnt = entry[0] + 1
            first_ts = entry[1]
        backoff = 0.0
        if cnt >= self._threshold:
            exp = min(cnt - self._threshold, 30)
            backoff = min(self._max_backoff_sec, float(1 << exp))
        blocked_until = now + backoff
        self._entries.pop(key, None)
        self._entries[key] = (cnt, first_ts, blocked_until)
        return cnt, backoff

    def reset(self, peer_ip: str, identifier: str) -> None:
        self._entries.pop((peer_ip, identifier.strip().lower()), None)


_default_rate_limiter = LoginRateLimiter()


async def _reject_login(
    *,
    ws_send: WsSendFn,
    send_close_bounded: Callable[[WsSendFn, CloseReason, str], Awaitable[None]],
    error_code: str,
    message: str,
    close_reason: CloseReason,
    close_text: str | None = None,
) -> bool:
    """Send AuthResult(ok=False) followed immediately by a bounded CloseConnection."""
    err_pkt = encode_msg(AuthResult(ok=False, error_code=error_code, message=message))
    with anyio.move_on_after(1.0):
        await ws_send(wsproto.events.Message(data=err_pkt))
    # Give WebSocket clients (e.g. Godot WebSocketPeer) a brief window to drain AuthResult
    # before the Close frame + TCP FIN clears their inbound buffer.
    await anyio.sleep(0.05)
    await send_close_bounded(ws_send, close_reason, close_text or error_code)
    return False


async def _enqueue_with_timeout(
    send_stream: MemoryObjectSendStream[bytes],
    raw: bytes,
    *,
    timeout_sec: float = 2.0,
) -> None:
    """Push raw bytes to outbound memory stream, awaiting up to timeout_sec on WouldBlock."""
    try:
        send_stream.send_nowait(raw)
    except anyio.WouldBlock:
        with anyio.fail_after(timeout_sec):
            await send_stream.send(raw)


async def handle_unauthenticated_login(
    *,
    msg: ClientMsg,
    session_id: int,
    send_stream: MemoryObjectSendStream[bytes],
    ws_send: WsSendFn,
    send_close_bounded: Callable[[WsSendFn, CloseReason, str], Awaitable[None]],
    expected_protocol_version: int,
    expected_data_version: int,
    persistence: PersistenceWorker,
    tick_engine: TickEngine,
    peer_ip: str = "",
    rate_limiter: LoginRateLimiter | None = None,
) -> bool:
    """Validate AuthLogin, authenticate, spawn player, and emit WelcomeSnapshot + AOI."""
    if not isinstance(msg, AuthLogin):
        await send_close_bounded(ws_send, CloseReason.POLICY_VIOLATION, "auth_required")
        return False

    if (
        msg.protocol_version != expected_protocol_version
        or msg.data_version != expected_data_version
    ):
        return await _reject_login(
            ws_send=ws_send,
            send_close_bounded=send_close_bounded,
            error_code="version_mismatch",
            message=f"expected proto={expected_protocol_version} data={expected_data_version}",
            close_reason=CloseReason.POLICY_VIOLATION,
        )

    limiter = rate_limiter if rate_limiter is not None else _default_rate_limiter
    retry_after = limiter.check_blocked_seconds(peer_ip, msg.identifier)
    if retry_after > 0.0:
        _log.warning(
            "ws_login_rate_limited",
            session_id=session_id,
            peer_ip=peer_ip,
            identifier=msg.identifier,
            retry_after_sec=round(retry_after, 2),
        )
        return await _reject_login(
            ws_send=ws_send,
            send_close_bounded=send_close_bounded,
            error_code="rate_limited",
            message="Too many failed login attempts",
            close_reason=CloseReason.TRY_AGAIN_LATER,
        )

    if not persistence.can_accept_event():
        return await _reject_login(
            ws_send=ws_send,
            send_close_bounded=send_close_bounded,
            error_code="server_busy",
            message="persistence_backpressure",
            close_reason=CloseReason.TRY_AGAIN_LATER,
        )

    auth_dec = await anyio.to_thread.run_sync(
        tick_engine.authenticate_login, msg.identifier, msg.key
    )
    if not auth_dec.ok:
        fail_count, backoff_sec = limiter.record_failure(peer_ip, msg.identifier)
        _log.warning(
            "ws_login_auth_failed",
            session_id=session_id,
            peer_ip=peer_ip,
            identifier=msg.identifier,
            internal_reason=auth_dec.error_code,
            fail_count=fail_count,
            backoff_sec=backoff_sec,
        )
        # Coalesce external error codes to prevent account/status enumeration
        return await _reject_login(
            ws_send=ws_send,
            send_close_bounded=send_close_bounded,
            error_code="auth_failed",
            message="Invalid credentials or account unavailable",
            close_reason=CloseReason.POLICY_VIOLATION,
        )

    limiter.reset(peer_ip, msg.identifier)

    # Prevent concurrent duplicate sessions for the same authenticated account.
    if auth_dec.canonical_email or auth_dec.soul_id:
        target_email = auth_dec.canonical_email.lower()
        target_soul = auth_dec.soul_id.lower() if auth_dec.soul_id else ""
        for active_ent in tick_engine.entities.all_entities():
            if active_ent.session_id <= 0 or active_ent.session_id == session_id:
                continue
            same_email = bool(
                target_email
                and active_ent.account_email
                and active_ent.account_email.lower() == target_email
            )
            same_soul = bool(
                target_soul and active_ent.soul_id and active_ent.soul_id.lower() == target_soul
            )
            if same_email or same_soul:
                _log.warning(
                    "ws_login_concurrent_session_rejected",
                    session_id=session_id,
                    existing_session_id=active_ent.session_id,
                    account_email=auth_dec.canonical_email,
                )
                return await _reject_login(
                    ws_send=ws_send,
                    send_close_bounded=send_close_bounded,
                    error_code="already_logged_in",
                    message="Account is already logged in",
                    close_reason=CloseReason.POLICY_VIOLATION,
                )

    # When local auth is disabled and no real account matched, prevent unauthenticated
    # identifier spoofing from hijacking another player's disconnected entity.
    spawn_identifier = (msg.identifier or "").strip() or "player"
    if not tick_engine.account_store.require_local_auth and auth_dec.canonical_email == "":
        detached = tick_engine.entities.find_disconnected_by_account(
            soul_id=None, account_email="", identifier=spawn_identifier.strip()
        )
        if detached is not None:
            spawn_identifier = f"guest_{session_id}_{secrets.token_hex(4)}"

    try:
        ent, aoi_batches = tick_engine.spawn_player_session(
            session_id,
            spawn_identifier,
            role=auth_dec.role,
            soul_id=auth_dec.soul_id,
            account_email=auth_dec.canonical_email,
        )
    except (OverflowError, RuntimeError) as exc:
        _log.warning("ws_login_spawn_rejected", session_id=session_id, error=str(exc))
        return await _reject_login(
            ws_send=ws_send,
            send_close_bounded=send_close_bounded,
            error_code="server_busy",
            message="persistence_backpressure",
            close_reason=CloseReason.TRY_AGAIN_LATER,
        )

    try:
        birth = tick_engine.get_birth_context(ent)
        await _enqueue_with_timeout(
            send_stream,
            encode_msg(
                AuthResult(
                    ok=True,
                    role=ent.role,
                    soul_id=ent.soul_id if ent.age >= 18.0 else None,
                )
            ),
        )
        await _enqueue_with_timeout(
            send_stream,
            encode_msg(
                WelcomeSnapshot(
                    protocol_version=expected_protocol_version,
                    data_version=expected_data_version,
                    player_entity_id=ent.entity_id,
                    is_eve=birth.is_eve,
                    mother_name=birth.mother_name,
                    birth_x=birth.birth_x,
                    birth_y=birth.birth_y,
                    lineage_eve_id=birth.lineage_eve_id,
                    role=ent.role,
                    home_x=ent.home_x,
                    home_y=ent.home_y,
                    has_home=ent.has_home,
                )
            ),
        )
        for batch in aoi_batches:
            await _enqueue_with_timeout(send_stream, encode_msg(batch))
        await _enqueue_with_timeout(
            send_stream,
            encode_msg(
                EntityDeltaBatch(
                    server_tick=tick_engine.tick_count,
                    entities=(ent.to_delta(),),
                )
            ),
        )
    except (
        TimeoutError,
        anyio.WouldBlock,
        anyio.ClosedResourceError,
        anyio.BrokenResourceError,
    ):
        tick_engine.remove_player_session(session_id)
        return False
    except BaseException:
        tick_engine.remove_player_session(session_id)
        raise
    return True
