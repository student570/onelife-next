"""Regression tests for Wave 2 Agent #4: commands, social state machine, and WS gateway."""

from __future__ import annotations

from pathlib import Path

import anyio
import msgspec
import pytest
import structlog
import wsproto.events
from onelife_schema import (
    AdminResponse,
    ChatEvent,
    RoleLevel,
    SayChat,
    ServerWorldBundle,
    SocialCommand,
    SocialUpdate,
    TileDelta,
    TransitionRule,
    decode_server_msg,
    encode_msg,
)
from onelife_server.auth.account_store import AccountStore
from onelife_server.core.social import INVITE_EXPIRE_MS
from onelife_server.core.transition_lookup import build_transition_index
from onelife_server.net.ws_auth import LoginRateLimiter
from onelife_server.net.ws_gateway_conn import _SessionSlot  # pyright: ignore[reportPrivateUsage]
from onelife_server.net.ws_gateway_frame import handle_client_payload
from onelife_server.persistence.sqlite_writer import AppendEvent, PersistenceWorker
from onelife_server.world.admin_ops import handle_admin_command
from onelife_server.world.advanced_ops import AdvancedWorldState
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, TileState
from onelife_server.world.decay_ops import FLOOR_DECAY_SLOT_INDEX
from onelife_server.world.entities import EntityTable, PlayerEntity
from onelife_server.world.social_ops import SocialManager, dispatch_chat_social_admin
from onelife_server.world.tick_engine import TickEngine
from onelife_server.world.timing_wheel import DecayTimingWheel
from test_commands_and_emotes_fix_helpers import make_env, make_obj


def _make_test_env(
    tmp_path: Path, *, transitions: tuple[TransitionRule, ...] = ()
) -> tuple[
    EntityTable,
    ChunkGrid,
    DecayTimingWheel,
    ServerWorldBundle,
    AccountStore,
    SocialManager,
    AdvancedWorldState,
]:
    entities, grid, wheel, base_bundle, accounts, social, advanced = make_env(tmp_path)
    grid.ensure_chunk((0, 0))
    objs = {
        **base_bundle.objects,
        50: msgspec.structs.replace(make_obj(50, "Heavy Rock"), speed_mult=0.5),
        60: make_obj(60, "Berry"),
        192: make_obj(192, "Sterile Wool Pad"),
        900: make_obj(900, "Custom Antivenom"),
        901: make_obj(901, "Used Antivenom Bottle"),
        3290: msgspec.structs.replace(make_obj(3290, "Pine Floor"), floor=True),
    }
    bundle = msgspec.structs.replace(base_bundle, objects=objs, transitions=transitions)
    return entities, grid, wheel, bundle, accounts, social, advanced


def _schedule_simple(grid: ChunkGrid, x: int, y: int, oid: int, _now_ms: int) -> int:
    prev = grid.get_tile(x, y)
    grid.set_tile(
        x,
        y,
        TileState(
            object_id=oid, floor_id=prev.floor_id, floor_decay_eta_ms=prev.floor_decay_eta_ms
        ),
    )
    return 0


def _run_admin(
    actor: PlayerEntity,
    raw_command: str,
    *,
    entities: EntityTable,
    grid: ChunkGrid,
    wheel: DecayTimingWheel,
    bundle: ServerWorldBundle,
    accounts: AccountStore,
    now_ms: int,
    per_session: dict[int, list[bytes]],
    append_events: list[AppendEvent],
    changed: dict[ChunkCoord, list[TileDelta]],
) -> tuple[bool, tuple[int, ...]]:
    return handle_admin_command(
        actor,
        raw_command,
        entities=entities,
        grid=grid,
        timing_wheel=wheel,
        world_bundle=bundle,
        world_seed=1,
        schedule_tile_fn=lambda x, y, oid, ms: _schedule_simple(grid, x, y, oid, ms),
        account_store=accounts,
        now_ms=now_ms,
        per_session=per_session,
        append_events=append_events,
        changed_tiles_by_chunk=changed,
    )


def test_p1_give_target_player_hand_and_ground_and_admin_heal_clears_attacker(
    tmp_path: Path,
) -> None:
    entities, grid, wheel, bundle, accounts, _social, _adv = _make_test_env(tmp_path)
    admin = entities.spawn_player(
        1, "admin", x=0, y=0, age=25.0, role=RoleLevel.ADMIN, character_name="GM"
    )
    alice = entities.spawn_player(
        2, "alice", x=10, y=10, age=25.0, role=RoleLevel.PLAYER, character_name="Alice Smith"
    )
    per_session: dict[int, list[bytes]] = {}
    append_events: list[AppendEvent] = []
    changed: dict[ChunkCoord, list[TileDelta]] = {}

    def _cmd(cmd_str: str, now_ms: int) -> tuple[bool, tuple[int, ...]]:
        return _run_admin(
            admin,
            cmd_str,
            entities=entities,
            grid=grid,
            wheel=wheel,
            bundle=bundle,
            accounts=accounts,
            now_ms=now_ms,
            per_session=per_session,
            append_events=append_events,
            changed=changed,
        )

    # 1. /give <multi-word player> <object_id> puts into target's hand & recomputes speed_mult
    dirty, _ = _cmd("/give Alice Smith 50", 1_000)
    assert dirty is True
    assert alice.held_object_id == 50
    assert alice.speed_mult == pytest.approx(0.5)
    assert admin.held_object_id == 0

    # 2. /give <id> <object_id> when target hand is full drops near target, not admin
    per_session.clear()
    changed.clear()
    dirty2, _ = _cmd(f"/give {alice.entity_id} 60", 2_000)
    assert dirty2 is False
    assert grid.get_tile(11, 10).object_id == 60
    assert grid.get_tile(1, 0).object_id == 0

    # 3. /give <object_id> still gives to admin self
    dirty3, _ = _cmd("/give 50", 3_000)
    assert dirty3 is True
    assert admin.held_object_id == 50
    assert admin.speed_mult == pytest.approx(0.5)

    # 4. Admin /heal resets target.last_attacker_entity_id
    alice.bleeding_until_ms = 50_000
    alice.bleed_lethal_at_ms = 50_000
    alice.last_attacker_entity_id = 99
    dirty4, _ = _cmd("/heal Alice Smith", 4_000)
    assert dirty4 is True
    assert alice.bleeding_until_ms == 0
    assert alice.bleed_lethal_at_ms == 0
    assert alice.last_attacker_entity_id == 0


def test_p1_chat_heal_admin_passthrough_and_transition_index_antivenom(tmp_path: Path) -> None:
    custom_rule = TransitionRule(
        actor=900,
        target=0,
        new_actor=901,
        new_target=0,
        auto_decay_seconds=0,
        epoch_auto_decay=0,
        actor_min_use_fraction=0.0,
        target_min_use_fraction=0.0,
        reverse_use_actor=False,
        reverse_use_target=False,
        no_use_actor=False,
        no_use_target=False,
        last_use_actor=False,
        last_use_target=False,
        move=0,
        desired_move_dist=0,
    )
    entities, grid, wheel, bundle, accounts, social, advanced = _make_test_env(
        tmp_path, transitions=(custom_rule,)
    )
    tr_idx = build_transition_index(bundle.transitions)
    admin = entities.spawn_player(
        1, "admin", x=0, y=0, age=25.0, role=RoleLevel.ADMIN, character_name="GM"
    )
    patient = entities.spawn_player(
        2, "patient", x=1, y=0, age=25.0, role=RoleLevel.PLAYER, character_name="Bob"
    )
    healer = entities.spawn_player(
        3, "healer", x=2, y=0, age=25.0, role=RoleLevel.PLAYER, character_name="Doc"
    )
    per_session: dict[int, list[bytes]] = {}
    append_events: list[AppendEvent] = []
    changed: dict[ChunkCoord, list[TileDelta]] = {}

    def _sched(x: int, y: int, oid: int, now_ms: int) -> int:
        return _schedule_simple(grid, x, y, oid, now_ms)

    # Admin holding bandage typing /heal in chat passes through to admin_ops
    admin.held_object_id = 192
    admin.max_food = 20
    admin.food = 4
    admin.bleeding_until_ms = 50_000
    admin.bleed_lethal_at_ms = 50_000
    admin.last_attacker_entity_id = 77
    dirty, _ = dispatch_chat_social_admin(
        [(1, SayChat(text="/heal"))],
        entities=entities,
        grid=grid,
        timing_wheel=wheel,
        world_bundle=bundle,
        world_seed=1,
        schedule_tile_fn=_sched,
        account_store=accounts,
        social=social,
        now_ms=10_000,
        per_session=per_session,
        append_events=append_events,
        changed_tiles_by_chunk=changed,
        advanced=advanced,
        transition_index=tr_idx,
    )
    assert dirty is True
    assert admin.held_object_id == 192
    assert admin.food == 20
    assert admin.last_attacker_entity_id == 0

    # Player healing with custom antivenom passes transition_index & used_antivenom
    per_session.clear()
    healer.held_object_id = 900
    patient.bleeding_until_ms = 50_000
    patient.bleed_lethal_at_ms = 50_000
    dirty2, _ = dispatch_chat_social_admin(
        [(3, SayChat(text="/bandage Bob"))],
        entities=entities,
        grid=grid,
        timing_wheel=wheel,
        world_bundle=bundle,
        world_seed=1,
        schedule_tile_fn=_sched,
        account_store=accounts,
        social=social,
        now_ms=10_000,
        per_session=per_session,
        append_events=append_events,
        changed_tiles_by_chunk=changed,
        advanced=advanced,
        transition_index=tr_idx,
    )
    assert dirty2 is True
    assert healer.held_object_id == 901
    patient_msgs = [decode_server_msg(raw) for raw in per_session.get(2, [])]
    assert any(
        isinstance(m, ChatEvent) and "抗蛇毒道具" in m.text and "解毒止血" in m.text
        for m in patient_msgs
    )


def test_p1_social_command_name_sets_entity_dirty(tmp_path: Path) -> None:
    entities, grid, wheel, bundle, accounts, social, advanced = _make_test_env(tmp_path)
    player = entities.spawn_player(1, "p1", x=0, y=0, age=20.0, role=RoleLevel.PLAYER)
    per_session: dict[int, list[bytes]] = {}
    append_events: list[AppendEvent] = []
    changed: dict[ChunkCoord, list[TileDelta]] = {}
    dirty, _ = dispatch_chat_social_admin(
        [(1, SocialCommand(op="name", target="LINA"))],
        entities=entities,
        grid=grid,
        timing_wheel=wheel,
        world_bundle=bundle,
        world_seed=1,
        schedule_tile_fn=lambda x, y, oid, ms: _schedule_simple(grid, x, y, oid, ms),
        account_store=accounts,
        social=social,
        now_ms=1_000,
        per_session=per_session,
        append_events=append_events,
        changed_tiles_by_chunk=changed,
        advanced=advanced,
    )
    assert dirty is True
    assert player.character_name == "LINA"


def test_p2_ws_gateway_backpressure_normalizes_fullwidth_slash_and_space() -> None:
    class _FullPersistence(PersistenceWorker):
        def __init__(self) -> None:
            pass

        def can_accept_event(self) -> bool:
            return False

    class _DummyEngine(TickEngine):
        def __init__(self) -> None:
            self.enqueued: list[tuple[int, object]] = []

        def enqueue_command(self, session_id: int, msg: object) -> bool:
            self.enqueued.append((session_id, msg))
            return True

    async def _run() -> None:
        log = structlog.get_logger("test_ws_bp")
        limiter = LoginRateLimiter()
        for text, should_reject in [
            ("hello world", False),
            ("／tp 1 2", True),
            ("\u3000／heal", True),
            ("\u3000I AM ALICE", True),
            ("\u3000CURSE BOB", True),
        ]:
            send_tx, _send_rx = anyio.create_memory_object_stream[bytes](8)
            slot = _SessionSlot(
                session_id=1,
                send_stream=send_tx,
                cancel_scope=anyio.CancelScope(),
                peer_ip="127.0.0.1",
                authenticated=True,
            )
            closed_reasons: list[str] = []

            async def _ws_send(
                ev: wsproto.events.Event, _reasons: list[str] = closed_reasons
            ) -> None:
                if isinstance(ev, wsproto.events.CloseConnection):
                    _reasons.append(ev.reason or "")

            engine = _DummyEngine()
            keep_open = await handle_client_payload(
                payload=encode_msg(SayChat(text=text)),
                slot=slot,
                ws_send=_ws_send,
                expected_protocol_version=1,
                expected_data_version=1,
                persistence=_FullPersistence(),
                tick_engine=engine,
                login_rate_limiter=limiter,
                log=log,
            )
            if should_reject:
                assert keep_open is False
                assert "persistence_backpressure" in closed_reasons
                assert engine.enqueued == []
            else:
                assert keep_open is True
                assert closed_reasons == []
                assert len(engine.enqueued) == 1

    anyio.run(_run)


def test_p2_social_expire_notify_clear_invite_and_golden_rebond(tmp_path: Path) -> None:
    entities, _grid, _wheel, _bundle, _accounts, social, _adv = _make_test_env(tmp_path)
    p1 = entities.spawn_player(
        1, "p1", x=0, y=0, age=55.0, role=RoleLevel.PLAYER, character_name="EVA", soul_id="s1"
    )
    p2 = entities.spawn_player(
        2, "p2", x=1, y=0, age=55.0, role=RoleLevel.PLAYER, character_name="ADAM", soul_id="s2"
    )
    per_session: dict[int, list[bytes]] = {}
    append_events: list[AppendEvent] = []

    # 1. Expired invite notifies online sender
    inv_cmd = SocialCommand(op="invite", bond_type="lover", target="ADAM")
    social.handle_command(p1, inv_cmd, entities, 1_000, per_session, append_events)
    per_session.clear()
    social.step_tick(entities, 1_000 + INVITE_EXPIRE_MS + 1, per_session, append_events)
    p1_msgs = [decode_server_msg(raw) for raw in per_session.get(1, [])]
    assert any(isinstance(m, ChatEvent) and "超时" in m.text for m in p1_msgs)

    # 2. accept failing can_form_bond returns SocialUpdate with clear_invite=True
    per_session.clear()
    social.handle_command(p1, inv_cmd, entities, 2_000, per_session, append_events)
    p2.age = 10.0
    per_session.clear()
    social.handle_command(
        p2, SocialCommand(op="accept"), entities, 2_500, per_session, append_events
    )
    found_clear_invite = any(
        isinstance(decode_server_msg(raw), SocialUpdate)
        and msgspec.msgpack.decode(raw, type=dict[str, object]).get("clear_invite") is True
        for raw in per_session.get(2, [])
    )
    assert found_clear_invite is True

    # 3. Golden couple dissolve + re-bond pushes SocialUpdate to both sides without spam
    p2.age = 55.0
    per_session.clear()
    append_events.clear()
    social.handle_command(p1, inv_cmd, entities, 3_000, per_session, append_events)
    social.handle_command(
        p2, SocialCommand(op="accept"), entities, 3_100, per_session, append_events
    )
    social.step_tick(entities, 3_200, per_session, append_events)
    social.handle_command(
        p1, SocialCommand(op="unrel", target="ADAM"), entities, 3_300, per_session, append_events
    )
    social.handle_command(p1, inv_cmd, entities, 3_400, per_session, append_events)
    social.handle_command(
        p2, SocialCommand(op="accept"), entities, 3_500, per_session, append_events
    )
    per_session.clear()
    append_events.clear()
    social.step_tick(entities, 3_600, per_session, append_events)
    assert append_events == []
    for sid in (1, 2):
        updates = [
            m
            for raw in per_session.get(sid, [])
            if isinstance(m := decode_server_msg(raw), SocialUpdate)
        ]
        assert any(u.bonds and u.bonds[0].is_golden_couple for u in updates)
    per_session.clear()
    social.step_tick(entities, 3_700, per_session, append_events)
    assert per_session == {}


def test_p2_tp_error_spawn_floor_decay_and_curse_no_empty_dict(tmp_path: Path) -> None:
    entities, grid, wheel, bundle, accounts, _social, adv = _make_test_env(tmp_path)
    admin = entities.spawn_player(
        1, "admin", x=0, y=0, age=25.0, role=RoleLevel.ADMIN, character_name="GM", soul_id="s_gm"
    )
    victim = entities.spawn_player(
        2, "v", x=2, y=0, age=25.0, role=RoleLevel.PLAYER, character_name="Vic", soul_id="s_vic"
    )
    per_session: dict[int, list[bytes]] = {}
    append_events: list[AppendEvent] = []
    changed: dict[ChunkCoord, list[TileDelta]] = {}

    def _cmd(cmd_str: str, now_ms: int) -> tuple[bool, tuple[int, ...]]:
        return _run_admin(
            admin,
            cmd_str,
            entities=entities,
            grid=grid,
            wheel=wheel,
            bundle=bundle,
            accounts=accounts,
            now_ms=now_ms,
            per_session=per_session,
            append_events=append_events,
            changed=changed,
        )

    # 1. /tp with 3 args or unknown target returns "Target not found"
    for cmd_str in ("/tp 1 2 3", "/tp nobody", "/tp foo bar"):
        per_session.clear()
        dirty, _ = _cmd(cmd_str, 1_000)
        assert dirty is False
        resps = [
            m
            for raw in per_session.get(1, [])
            if isinstance(m := decode_server_msg(raw), AdminResponse)
        ]
        assert resps and resps[0].ok is False and resps[0].text == "Target not found"

    # 2. /spawn preserves FLOOR_DECAY_SLOT_INDEX and sets contained_sub_ids on TileDelta
    grid.set_tile(1, 0, TileState(object_id=0, floor_id=3290, floor_decay_eta_ms=50_000))
    wheel.schedule_tile(1, 0, 3290, 50_000, slot_index=FLOOR_DECAY_SLOT_INDEX)
    changed.clear()
    _cmd("/spawn 60", 1_000)
    assert grid.get_tile(1, 0).object_id == 60
    assert grid.get_tile(1, 0).floor_id == 3290
    assert grid.get_tile(1, 0).floor_decay_eta_ms == 50_000
    due_floor = wheel.pop_due(60_000)
    assert any(
        e.x == 1
        and e.y == 0
        and e.slot_index == FLOOR_DECAY_SLOT_INDEX
        and e.expected_object_id == 3290
        for e in due_floor
    )
    deltas = changed.get((0, 0), [])
    assert deltas and deltas[-1].contained_sub_ids == ()

    # 3. apply_curse with curse_tokens <= 0 leaves no empty dict in curse_givers_by_target
    admin.curse_tokens = 0
    ok, msg = adv.apply_curse(admin, victim, delta=1)
    assert ok is False
    assert "代币" in msg
    assert "s_vic" not in adv.curse_givers_by_target
