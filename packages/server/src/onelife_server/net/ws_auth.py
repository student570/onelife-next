"""WebSocket unauthenticated login, version check, AccountStore auth & WelcomeSnapshot."""

from __future__ import annotations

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
) -> bool:
    """Validate AuthLogin, authenticate, spawn player, and emit WelcomeSnapshot + AOI."""
    if not isinstance(msg, AuthLogin):
        await send_close_bounded(ws_send, CloseReason.POLICY_VIOLATION, "auth_required")
        return False

    if (
        msg.protocol_version != expected_protocol_version
        or msg.data_version != expected_data_version
    ):
        err_pkt = encode_msg(
            AuthResult(
                ok=False,
                error_code="version_mismatch",
                message=(
                    f"expected proto={expected_protocol_version} data={expected_data_version}"
                ),
            )
        )
        with anyio.move_on_after(1.0):
            await ws_send(wsproto.events.Message(data=err_pkt))
        await anyio.sleep(0.05)
        await send_close_bounded(ws_send, CloseReason.POLICY_VIOLATION, "version_mismatch")
        return False

    if not persistence.can_accept_event():
        busy_pkt = encode_msg(
            AuthResult(ok=False, error_code="server_busy", message="persistence_backpressure")
        )
        with anyio.move_on_after(1.0):
            await ws_send(wsproto.events.Message(data=busy_pkt))
        await anyio.sleep(0.05)
        await send_close_bounded(ws_send, CloseReason.TRY_AGAIN_LATER, "server_busy")
        return False

    auth_dec = tick_engine.authenticate_login(msg.identifier, msg.key)
    if not auth_dec.ok:
        denied_pkt = encode_msg(
            AuthResult(ok=False, error_code=auth_dec.error_code, message=auth_dec.message)
        )
        with anyio.move_on_after(1.0):
            await ws_send(wsproto.events.Message(data=denied_pkt))
        await anyio.sleep(0.05)
        await send_close_bounded(ws_send, CloseReason.POLICY_VIOLATION, auth_dec.error_code)
        return False

    try:
        ent, aoi_batches = tick_engine.spawn_player_session(
            session_id,
            msg.identifier or "player",
            role=auth_dec.role,
            soul_id=auth_dec.soul_id,
            account_email=auth_dec.canonical_email,
        )
    except (OverflowError, RuntimeError) as exc:
        _log.warning("ws_login_spawn_rejected", session_id=session_id, error=str(exc))
        busy_pkt = encode_msg(
            AuthResult(ok=False, error_code="server_busy", message="persistence_backpressure")
        )
        with anyio.move_on_after(1.0):
            await ws_send(wsproto.events.Message(data=busy_pkt))
        await anyio.sleep(0.05)
        await send_close_bounded(ws_send, CloseReason.TRY_AGAIN_LATER, "server_busy")
        return False

    birth = tick_engine.get_birth_context(ent)
    try:
        send_stream.send_nowait(
            encode_msg(
                AuthResult(
                    ok=True,
                    role=ent.role,
                    soul_id=ent.soul_id if ent.age >= 18.0 else None,
                )
            )
        )
        send_stream.send_nowait(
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
            )
        )
        for batch in aoi_batches:
            raw_batch = encode_msg(batch)
            try:
                send_stream.send_nowait(raw_batch)
            except anyio.WouldBlock:
                with anyio.fail_after(2.0):
                    await send_stream.send(raw_batch)
        raw_ent = encode_msg(
            EntityDeltaBatch(
                server_tick=tick_engine.tick_count,
                entities=(ent.to_delta(),),
            )
        )
        try:
            send_stream.send_nowait(raw_ent)
        except anyio.WouldBlock:
            with anyio.fail_after(2.0):
                await send_stream.send(raw_ent)
    except (TimeoutError, anyio.ClosedResourceError, anyio.BrokenResourceError):
        tick_engine.remove_player_session(session_id)
        return False
    return True
