"""WebSocket unauthenticated login, version check, AccountStore auth & WelcomeSnapshot."""

from __future__ import annotations

import secrets
import time
from collections.abc import Awaitable, Callable

import anyio
import msgspec
import wsproto
import wsproto.events
from anyio.streams.memory import MemoryObjectSendStream
from onelife_schema import (
    AuthErrorCode,
    AuthLogin,
    AuthResult,
    ClientMsg,
    DeathSummary,
    EntityDeltaBatch,
    RoleLevel,
    VogStateUpdate,
    WelcomeSnapshot,
    decode_server_msg,
    encode_msg,
)
from wsproto.frame_protocol import CloseReason

from onelife_server.observability.logging import get_logger
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.broadcaster import encode_chunk_batches_bounded
from onelife_server.world.tick_engine import TickEngine

WsSendFn = Callable[[wsproto.events.Event], Awaitable[None]]
_log = get_logger("ws_auth")

_LOGIN_FAIL_WINDOW_SEC: float = 60.0
_LOGIN_FAIL_THRESHOLD: int = 5
_LOGIN_IP_FAIL_THRESHOLD: int = 20
_LOGIN_MAX_BACKOFF_SEC: float = 60.0
_LOGIN_TRACKER_MAX_KEYS: int = 4096
_LOGIN_MAX_INFLIGHT_PER_IP: int = 4


class LoginRateLimiter:
    """In-memory per-(peer_ip, identifier) and per-peer_ip failed-login limiter with backoff."""

    def __init__(
        self,
        *,
        window_sec: float = _LOGIN_FAIL_WINDOW_SEC,
        threshold: int = _LOGIN_FAIL_THRESHOLD,
        ip_threshold: int | None = None,
        max_backoff_sec: float = _LOGIN_MAX_BACKOFF_SEC,
        max_keys: int = _LOGIN_TRACKER_MAX_KEYS,
        max_inflight_per_ip: int = _LOGIN_MAX_INFLIGHT_PER_IP,
    ) -> None:
        self._window_sec = window_sec
        self._threshold = threshold
        self._ip_threshold = (
            max(1, ip_threshold)
            if ip_threshold is not None
            else max(_LOGIN_IP_FAIL_THRESHOLD, threshold * 4)
        )
        self._max_backoff_sec = max_backoff_sec
        self._max_keys = max(1, max_keys)
        # key -> (fail_count, first_fail_ts, blocked_until_ts)
        self._max_inflight_per_ip = max(1, max_inflight_per_ip)
        self._entries: dict[tuple[str, str], tuple[int, float, float]] = {}
        self._ip_entries: dict[str, tuple[int, float, float]] = {}
        self._inflight_by_ip: dict[str, int] = {}

    def _evict_dict[K](self, table: dict[K, tuple[int, float, float]], now: float) -> None:
        if len(table) < self._max_keys:
            return
        expired = [
            k
            for k, (_cnt, first_ts, blocked_until) in table.items()
            if now - first_ts > self._window_sec and now >= blocked_until
        ]
        for k in expired:
            table.pop(k, None)
        if len(table) >= self._max_keys:
            unblocked = [
                k for k, (_cnt, _first_ts, blocked_until) in table.items() if now >= blocked_until
            ]
            for k in unblocked:
                if len(table) < self._max_keys:
                    break
                table.pop(k, None)
        while len(table) >= self._max_keys:
            soonest = min(table, key=lambda k: table[k][2])
            table.pop(soonest, None)

    def _check_table[K](
        self, table: dict[K, tuple[int, float, float]], key: K, now: float
    ) -> float:
        entry = table.get(key)
        if entry is None:
            return 0.0
        _cnt, first_ts, blocked_until = entry
        if now < blocked_until:
            return blocked_until - now
        if now - first_ts > self._window_sec:
            table.pop(key, None)
        return 0.0

    def _record_table[K](
        self,
        table: dict[K, tuple[int, float, float]],
        key: K,
        now: float,
        threshold: int,
    ) -> tuple[int, float]:
        if key not in table:
            self._evict_dict(table, now)
        entry = table.get(key)
        if entry is None or (now - entry[1] > self._window_sec and now >= entry[2]):
            cnt = 1
            first_ts = now
        else:
            cnt = entry[0] + 1
            first_ts = entry[1]
        backoff = 0.0
        if cnt >= threshold:
            exp = min(cnt - threshold, 30)
            backoff = min(self._max_backoff_sec, float(1 << exp))
        blocked_until = now + backoff
        table.pop(key, None)
        table[key] = (cnt, first_ts, blocked_until)
        return cnt, backoff

    def check_blocked_seconds(self, peer_ip: str, identifier: str) -> float:
        now = time.monotonic()
        pair_wait = self._check_table(self._entries, (peer_ip, identifier.strip().lower()), now)
        ip_wait = self._check_table(self._ip_entries, peer_ip, now) if peer_ip else 0.0
        return max(pair_wait, ip_wait)

    def record_failure(self, peer_ip: str, identifier: str) -> tuple[int, float]:
        now = time.monotonic()
        pair_cnt, pair_backoff = self._record_table(
            self._entries, (peer_ip, identifier.strip().lower()), now, self._threshold
        )
        if peer_ip:
            ip_cnt, ip_backoff = self._record_table(
                self._ip_entries, peer_ip, now, self._ip_threshold
            )
            if ip_backoff > pair_backoff:
                return ip_cnt, ip_backoff
        return pair_cnt, pair_backoff

    def reset(self, peer_ip: str, identifier: str) -> None:
        self._entries.pop((peer_ip, identifier.strip().lower()), None)

    def try_acquire_inflight(self, peer_ip: str) -> bool:
        key = peer_ip or "unknown"
        cur = self._inflight_by_ip.get(key, 0)
        if cur >= self._max_inflight_per_ip:
            return False
        self._inflight_by_ip[key] = cur + 1
        return True

    def release_inflight(self, peer_ip: str) -> None:
        key = peer_ip or "unknown"
        rem = self._inflight_by_ip.get(key, 0) - 1
        if rem <= 0:
            self._inflight_by_ip.pop(key, None)
        else:
            self._inflight_by_ip[key] = rem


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


def _is_stale_entity_delta(raw: bytes, snapshot_tick: int) -> bool:
    """Return True if raw is an EntityDeltaBatch with server_tick <= snapshot_tick."""
    try:
        decoded = decode_server_msg(raw)
    except (msgspec.DecodeError, ValueError):
        return False
    return isinstance(decoded, EntityDeltaBatch) and decoded.server_tick <= snapshot_tick


async def _flush_terminal_pending_packets(
    pending_post_auth_packets: list[bytes] | None,
    ws_send: WsSendFn,
) -> None:
    if not pending_post_auth_packets:
        return
    queued = list(pending_post_auth_packets)
    pending_post_auth_packets.clear()
    for pkt in queued:
        try:
            decoded = decode_server_msg(pkt)
        except (msgspec.DecodeError, ValueError):
            continue
        if isinstance(decoded, DeathSummary):
            with anyio.move_on_after(0.5):
                await ws_send(wsproto.events.Message(data=pkt))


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
    pending_post_auth_packets: list[bytes] | None = None,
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
            error_code=AuthErrorCode.RATE_LIMITED,
            message="Too many failed login attempts",
            close_reason=CloseReason.TRY_AGAIN_LATER,
        )

    if not persistence.can_accept_event():
        return await _reject_login(
            ws_send=ws_send,
            send_close_bounded=send_close_bounded,
            error_code=AuthErrorCode.SERVER_BUSY,
            message="persistence_backpressure",
            close_reason=CloseReason.TRY_AGAIN_LATER,
        )

    if not limiter.try_acquire_inflight(peer_ip):
        _log.warning(
            "ws_login_inflight_limited",
            session_id=session_id,
            peer_ip=peer_ip,
            identifier=msg.identifier,
        )
        return await _reject_login(
            ws_send=ws_send,
            send_close_bounded=send_close_bounded,
            error_code=AuthErrorCode.RATE_LIMITED,
            message="Too many concurrent login attempts",
            close_reason=CloseReason.TRY_AGAIN_LATER,
        )

    try:
        auth_dec = await anyio.to_thread.run_sync(
            tick_engine.authenticate_login, msg.identifier, msg.key
        )
    finally:
        limiter.release_inflight(peer_ip)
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

    snapshot_tick = tick_engine.tick_count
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
            for frame in encode_chunk_batches_bounded(
                batch.chunk_x,
                batch.chunk_y,
                batch.tiles,
                batch.biome_quads,
                batch.biome_grid,
            ):
                await _enqueue_with_timeout(send_stream, frame)
        now_ms = int(time.time() * 1000)
        await _enqueue_with_timeout(
            send_stream,
            encode_msg(
                EntityDeltaBatch(
                    server_tick=snapshot_tick,
                    entities=(ent.to_delta(now_ms=now_ms),),
                )
            ),
        )
        if tick_engine.social.bond_count(ent.entity_id) > 0:
            await _enqueue_with_timeout(
                send_stream,
                tick_engine.social.build_social_update(ent.entity_id, tick_engine.entities),
            )
        pending_invite_pkt = tick_engine.social.build_pending_invite_event(
            ent.entity_id, tick_engine.entities, now_ms
        )
        if pending_invite_pkt is not None:
            await _enqueue_with_timeout(send_stream, pending_invite_pkt)
        if ent.vog_enabled and ent.role == RoleLevel.ADMIN:
            await _enqueue_with_timeout(
                send_stream,
                encode_msg(
                    VogStateUpdate(
                        enabled=True,
                        center_x=ent.x,
                        center_y=ent.y,
                    )
                ),
            )
        if pending_post_auth_packets is not None:
            while pending_post_auth_packets:
                queued = list(pending_post_auth_packets)
                pending_post_auth_packets.clear()
                for pending_pkt in queued:
                    if _is_stale_entity_delta(pending_pkt, snapshot_tick):
                        continue
                    await _enqueue_with_timeout(send_stream, pending_pkt)
    except (
        TimeoutError,
        anyio.WouldBlock,
        anyio.ClosedResourceError,
        anyio.BrokenResourceError,
    ):
        await _flush_terminal_pending_packets(pending_post_auth_packets, ws_send)
        tick_engine.handle_player_disconnect(session_id)
        return False
    except BaseException:
        if pending_post_auth_packets is not None:
            pending_post_auth_packets.clear()
        tick_engine.handle_player_disconnect(session_id)
        raise
    return True
