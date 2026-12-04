"""Tests for Round 2 world/net fixes 12-18 (WS auth, curse, lineage, monument, accounts)."""

from __future__ import annotations

import time
from pathlib import Path

import anyio
import pytest
from anyio.streams.memory import MemoryObjectSendStream
from onelife_schema import (
    PROTOCOL_VERSION,
    AuthLogin,
    ChatEvent,
    ChunkDeltaBatch,
    EntityDeltaBatch,
    RoleLevel,
    SayChat,
    SocialUpdate,
    VogStateUpdate,
    decode_server_msg,
)
from onelife_server.auth.account_store import (
    AccountExistsError,
    AccountStore,
    SoulAlreadyBoundError,
)
from onelife_server.net.admin_handlers import (
    AdminRouteContext,
    _handle_account_upsert,  # pyright: ignore[reportPrivateUsage]
    _handle_activate,  # pyright: ignore[reportPrivateUsage]
    _handle_bind_soul,  # pyright: ignore[reportPrivateUsage]
)
from onelife_server.net.ws_auth import LoginRateLimiter, handle_unauthenticated_login
from onelife_server.net.ws_gateway import WSGateway
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.advanced_ops import handle_advanced_chat
from onelife_server.world.chunk_grid import TileState
from onelife_server.world.entities import EntityTable, PlayerEntity
from onelife_server.world.lineage import LineageManager
from onelife_server.world.soul_ops import handle_say_or_self_name
from onelife_server.world.tick_engine import TickEngine
from wsproto.events import Event as WsEvent
from wsproto.frame_protocol import CloseReason

from packages.server.tests.test_r2_world_net_fixes_helpers import (
    bundle as _bundle,
)
from packages.server.tests.test_r2_world_net_fixes_helpers import (
    obj as _obj,
)


# ---------------------------------------------------------------------------
# Fix #12: ws_auth bounded AOI batches, now_ms in to_delta, reconnect Social & VOG
# ---------------------------------------------------------------------------
def test_r2_fix12_ws_auth_bounded_aoi_fever_and_reconnect_social_vog(tmp_path: Path) -> None:
    objs = {19: _obj(19, "Eve", is_person=True), 33: _obj(33, "Berry")}
    worker = PersistenceWorker(tmp_path / "ws_auth.sqlite", flush_interval_sec=5.0)
    worker.start()
    store = AccountStore(tmp_path / "ws_auth_accounts.tsv", require_local_auth=True)
    store.upsert_account("a@test.com", "pwA", role=RoleLevel.ADMIN, soul_id="SoulA")
    try:
        eng = TickEngine(
            world_bundle=_bundle(objs),
            persistence=worker,
            persisted_chunks={},
            account_store=store,
            reconnect_grace_ms=30_000,
        )
        p1, _ = eng.spawn_player_session(
            1, "a@test.com", account_email="a@test.com", soul_id="SoulA", role=RoleLevel.ADMIN
        )
        p2, _ = eng.spawn_player_session(2, "p2", account_email="b@test.com", soul_id="SoulB")
        p1.age = 20.0
        p1.fever_until_ms = int(time.time() * 1000) + 60_000
        p1.vog_enabled = True
        eng.social._bonds.setdefault(p1.entity_id, {})[p2.entity_id] = "bro"  # pyright: ignore[reportPrivateUsage]
        eng.social._bonds.setdefault(p2.entity_id, {})[p1.entity_id] = "bro"  # pyright: ignore[reportPrivateUsage]
        # Fill chunk (0, 0) heavily to test bounded frame encoding
        for lx in range(32):
            for ly in range(32):
                eng.grid.set_tile(
                    lx,
                    ly,
                    TileState(object_id=33, contained_ids=(33, 33, 33, 33, 33, 33)),
                )
        eng.handle_player_disconnect(1)

        sent_frames: list[bytes] = []

        async def _run() -> bool:
            send_s, recv_s = anyio.create_memory_object_stream[bytes](512)

            async def _fake_ws_send(_ev: WsEvent) -> None:
                return None

            async def _fake_close(_ws: object, _reason: CloseReason, _msg: str) -> None:
                return None

            ok = await handle_unauthenticated_login(
                msg=AuthLogin(
                    protocol_version=PROTOCOL_VERSION,
                    data_version=441,
                    identifier="a@test.com",
                    key="pwA",
                ),
                session_id=10,
                send_stream=send_s,
                ws_send=_fake_ws_send,
                send_close_bounded=_fake_close,  # pyright: ignore[reportArgumentType]
                expected_protocol_version=PROTOCOL_VERSION,
                expected_data_version=441,
                persistence=worker,
                tick_engine=eng,
                peer_ip="127.0.0.1",
                rate_limiter=LoginRateLimiter(),
            )
            send_s.close()
            async for item in recv_s:
                sent_frames.append(item)
            return ok

        assert anyio.run(_run) is True
        assert all(len(f) <= 65_536 for f in sent_frames)
        decoded = [decode_server_msg(f) for f in sent_frames]
        assert any(isinstance(m, ChunkDeltaBatch) for m in decoded)
        ent_batches = [m for m in decoded if isinstance(m, EntityDeltaBatch)]
        assert any(any(ed.fever for ed in b.entities) for b in ent_batches)
        assert any(isinstance(m, SocialUpdate) and len(m.bonds) == 1 for m in decoded)
        assert any(isinstance(m, VogStateUpdate) and m.enabled is True for m in decoded)
    finally:
        worker.shutdown_and_flush()


# ---------------------------------------------------------------------------
# Fixes #13, #14, #15, #16, #17: Curse broadcast, monument persist, neighbor write/read,
# leader cleanup, lowercase curse keys, mother exclusions, surname inheritance
# ---------------------------------------------------------------------------
def test_r2_fix13_15_16_17_curse_broadcast_grave_write_leader_and_lineage(tmp_path: Path) -> None:
    objs = {
        19: _obj(19, "Eve", is_person=True),
        1012: _obj(1012, "Grave", permanent=True, blocks_walking=True, death_marker=True),
    }
    worker = PersistenceWorker(tmp_path / "social.sqlite", flush_interval_sec=5.0)
    worker.start()
    clk = [100.0]
    try:
        eng = TickEngine(
            world_bundle=_bundle(objs),
            persistence=worker,
            persisted_chunks={},
            clock_fn=lambda: clk[0],
        )
        p1, _ = eng.spawn_player_session(1, "p1", soul_id="SoulAlpha")
        p2, _ = eng.spawn_player_session(2, "p2", soul_id="SoulBeta")
        p3, _ = eng.spawn_player_session(3, "p3", soul_id="SoulGamma")
        p1.age = p2.age = p3.age = 20.0
        p1.x, p1.y = 0, 0
        p2.x, p2.y = 1, 0
        p3.x, p3.y = 2, 0
        p1.character_name = "ALICE"
        p2.character_name = "BOB"
        p3.character_name = "CAROL"

        # Fix #13 & #17: Curse broadcasts ChatEvent(is_curse=True) & uses lowercase soul_id key
        eng.enqueue_command(1, SayChat(text="CURSE YOU BOB"))
        out = eng.step_once()
        for sid in (2, 3):
            evts = [decode_server_msg(r) for r in out.per_session_packets.get(sid, ())]
            assert any(isinstance(e, ChatEvent) and e.is_curse is True for e in evts)
        assert "soulbeta" in eng._advanced.curse_scores_by_soul  # pyright: ignore[reportPrivateUsage]
        assert eng._advanced.curse_scores_by_soul["soulbeta"] == 1  # pyright: ignore[reportPrivateUsage]

        # Fix #15: /write and /read fallback to 4-neighbor blocking grave (1012)
        eng.grid.set_tile(0, 1, TileState(object_id=1012))
        per_sess: dict[int, list[bytes]] = {}
        handled_w, _, msg_w = handle_advanced_chat(
            eng._advanced,  # pyright: ignore[reportPrivateUsage]
            p1,
            "/write REST IN PEACE",
            eng.entities,
            eng.grid,
            lambda _a, _n, _e: None,
            world_objects=objs,
            now_ms=100_000,
            per_session=per_sess,
        )
        assert handled_w is True and "已写入铭文" in (msg_w or "")
        handled_r, _, msg_r = handle_advanced_chat(
            eng._advanced,  # pyright: ignore[reportPrivateUsage]
            p1,
            "/read",
            eng.entities,
            eng.grid,
            lambda _a, _n, _e: None,
            world_objects=objs,
            now_ms=100_000,
            per_session=per_sess,
        )
        assert handled_r is True and "REST IN PEACE" in (msg_r or "")

        # Fix #16: Leader death/removal resets followers' leader_entity_id = 0
        p2.leader_entity_id = p1.entity_id
        p3.leader_entity_id = p1.entity_id
        eng.remove_player_session(1)
        assert p2.leader_entity_id == 0
        assert p3.leader_entity_id == 0
    finally:
        worker.shutdown_and_flush()

    # Fix #17: Mother selection excludes fever, holding baby, and extreme temp
    lm = LineageManager(objs)
    base_mom = PlayerEntity(
        entity_id=10, identifier="m", object_id=19, x=0, y=0, session_id=10, age=22.0, food=18
    )
    # 1) Fever excluded
    base_mom.fever_until_ms = 50_000
    assert lm.assign_birth([base_mom], 10_000, next_entity_id=20).is_eve is True
    base_mom.fever_until_ms = 0
    # 2) Carrying baby excluded
    base_mom.held_player_id = 99
    assert lm.assign_birth([base_mom], 10_000, next_entity_id=21).is_eve is True
    base_mom.held_player_id = 0
    # 3) Extreme temperature excluded
    base_mom.temperature = 0.10
    assert lm.assign_birth([base_mom], 10_000, next_entity_id=22).is_eve is True
    base_mom.temperature = 0.90
    assert lm.assign_birth([base_mom], 10_000, next_entity_id=23).is_eve is True
    # 4) Comfortable healthy mother eligible
    base_mom.temperature = 0.50
    assert lm.assign_birth([base_mom], 10_000, next_entity_id=24).is_eve is False

    # Fix #17: Surname inheritance on YOU ARE
    ents = EntityTable()
    mom = ents.spawn_player(1, "mom", x=0, y=0, age=22.0)
    mom.character_name = "EVE SMITH"
    child = ents.spawn_player(2, "baby", x=1, y=0, age=1.0, mother_entity_id=mom.entity_id)
    assert handle_say_or_self_name(mom, "YOU ARE ALICE", ents, {}) is True
    assert child.character_name == "ALICE SMITH"


def test_r2_fix14_monument_and_apocalypse_world_meta_persistence(tmp_path: Path) -> None:
    objs = {
        19: _obj(19, "Eve", is_person=True),
        901: _obj(901, "Monument Call", monument_call=True),
        902: _obj(902, "Monument Step", monument_step=True),
        903: _obj(903, "Apocalypse", apocalypse_trigger=True),
    }
    db = tmp_path / "monument.sqlite"
    worker1 = PersistenceWorker(db, flush_interval_sec=0.05)
    worker1.start()
    try:
        eng1 = TickEngine(
            world_bundle=_bundle(objs),
            persistence=worker1,
            persisted_chunks={},
            clock_fn=lambda: 200.0,
        )
        eng1._advanced.record_monument_or_apocalypse(objs[901], now_ms=200_000)  # pyright: ignore[reportPrivateUsage]
        eng1._advanced.record_monument_or_apocalypse(objs[902], now_ms=200_100)  # pyright: ignore[reportPrivateUsage]
        eng1._advanced.record_monument_or_apocalypse(objs[903], now_ms=200_200)  # pyright: ignore[reportPrivateUsage]
    finally:
        worker1.shutdown_and_flush()

    worker2 = PersistenceWorker(db, flush_interval_sec=0.05)
    persisted2 = worker2.start()
    try:
        eng2 = TickEngine(
            world_bundle=_bundle(objs), persistence=worker2, persisted_chunks=persisted2
        )
        assert eng2._advanced.monument_calls == 1  # pyright: ignore[reportPrivateUsage]
        assert eng2._advanced.monument_steps == 1  # pyright: ignore[reportPrivateUsage]
        assert eng2._advanced.apocalypse_triggered is True  # pyright: ignore[reportPrivateUsage]
        assert eng2._advanced.apocalypse_count == 1  # pyright: ignore[reportPrivateUsage]
        assert eng2._advanced.apocalypse_triggered_at_ms == 200_200  # pyright: ignore[reportPrivateUsage]
    finally:
        worker2.shutdown_and_flush()


# ---------------------------------------------------------------------------
# Fix #18: Atomic AccountStore, 409 Conflict on createOnly, SayChat backpressure
# ---------------------------------------------------------------------------
def test_r2_fix18_atomic_account_store_409_and_say_backpressure(tmp_path: Path) -> None:
    store = AccountStore(tmp_path / "accounts.tsv", require_local_auth=True)
    # activate_account is atomic and rejects active duplicate
    rec = store.activate_account("alice@test.com", "key123", soul_id="AliceSoul")
    assert rec.status == "active" and rec.soul_id == "AliceSoul"
    with pytest.raises(AccountExistsError):
        store.activate_account("alice@test.com", "key999", soul_id="AliceSoul2")

    # bind_soul_id(allow_overwrite=False) rejects already-bound account
    with pytest.raises(SoulAlreadyBoundError):
        store.bind_soul_id("alice@test.com", "OtherSoul", allow_overwrite=False)

    # upsert_account(create_only=True) rejects existing email
    with pytest.raises(AccountExistsError):
        store.upsert_account("alice@test.com", "newkey", create_only=True)

    # Admin handlers return 409 Conflict
    worker = PersistenceWorker(tmp_path / "admin.sqlite", flush_interval_sec=5.0)
    worker.start()
    try:
        ctx = AdminRouteContext(account_store=store, persistence=worker)
        st_act, body_act = _handle_activate(
            {"email": "alice@test.com", "soulId": "OtherSoul", "key": "k2"}, ctx
        )
        assert st_act == 409 and body_act["error"] == "account_already_exists"

        st_bind, body_bind = _handle_bind_soul(
            {"identifier": "alice@test.com", "soulId": "OtherSoul"}, ctx
        )
        assert st_bind == 409 and body_bind["error"] == "soul_already_bound"

        st_up, body_up = _handle_account_upsert(
            {"email": "alice@test.com", "key": "k3", "createOnly": True}, ctx
        )
        assert st_up == 409 and body_up["error"] == "account_already_exists"

        # WSGateway backpressure: state-mutating SayChat rejected, normal chat exempt
        eng = TickEngine(
            world_bundle=_bundle({19: _obj(19, "Eve", is_person=True)}),
            persistence=worker,
            persisted_chunks={},
        )
        gw = WSGateway(
            host="127.0.0.1",
            port=0,
            tick_engine=eng,
            persistence=worker,
            expected_protocol_version=PROTOCOL_VERSION,
            expected_data_version=441,
            max_connections=10,
            handshake_timeout_sec=5.0,
            max_ws_message_bytes=65_536,
            outbound_queue_size=64,
        )
        worker.can_accept_event = lambda: False  # type: ignore[method-assign]

        async def _check_bp() -> tuple[bool, list[bool]]:
            send_s: MemoryObjectSendStream[bytes]
            send_s, _recv_s = anyio.create_memory_object_stream[bytes](16)
            from onelife_server.net.ws_gateway import _SessionSlot  # pyright: ignore[reportPrivateUsage]

            slot = _SessionSlot(
                session_id=1,
                send_stream=send_s,
                cancel_scope=anyio.CancelScope(),
                peer_ip="127.0.0.1",
                authenticated=True,
            )

            async def _noop_ws(_ev: WsEvent) -> None:
                return None

            eng.spawn_player_session(1, "p1")
            from onelife_schema import encode_msg

            normal_ok = await gw._handle_payload(  # pyright: ignore[reportPrivateUsage]
                encode_msg(SayChat(text="hello friend")), slot, _noop_ws
            )
            mutating_results: list[bool] = []
            for txt in ("/write HI", "I AM EVE", "YOU ARE BOB", "CURSE BOB", "FORGIVE BOB"):
                mutating_results.append(
                    await gw._handle_payload(  # pyright: ignore[reportPrivateUsage]
                        encode_msg(SayChat(text=txt)), slot, _noop_ws
                    )
                )
            send_s.close()
            return normal_ok, mutating_results

        normal_ok, mut_res = anyio.run(_check_bp)
        assert normal_ok is True
        assert all(r is False for r in mut_res)
    finally:
        worker.shutdown_and_flush()
