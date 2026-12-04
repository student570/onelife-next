"""Regression tests for Round 2 commands, social, session, protocol & sync review fixes."""

from __future__ import annotations

import time
from pathlib import Path

import anyio
import msgspec
import wsproto.events
from onelife_schema import (
    AuthLogin,
    ChatEvent,
    RoleLevel,
    SayChat,
    ServerWorldBundle,
    SocialCommand,
    SocialInviteEvent,
    SocialUpdate,
    TransitionRule,
    VogStateUpdate,
    decode_server_msg,
    encode_msg,
)
from onelife_server.auth.account_store import AccountStore
from onelife_server.core.social import INVITE_EXPIRE_MS
from onelife_server.core.transition_lookup import build_transition_index
from onelife_server.net.ws_auth import LoginRateLimiter, handle_unauthenticated_login
from onelife_server.persistence.sqlite_writer import AppendEvent, PersistenceWorker
from onelife_server.world import social_ops as social_ops_mod
from onelife_server.world.advanced_ops import AdvancedWorldState
from onelife_server.world.broadcaster import build_tick_broadcast
from onelife_server.world.chunk_grid import ChunkGrid, TileState
from onelife_server.world.entities import EntityTable
from onelife_server.world.social_ops import SocialManager, dispatch_chat_social_admin
from onelife_server.world.soul_ops import (
    LifeHistoryRecord,
    check_soul_awakening,
    encode_life_history,
    handle_say_or_self_name,
)
from onelife_server.world.tick_engine import TickEngine
from onelife_server.world.timing_wheel import DecayTimingWheel
from test_commands_and_emotes_fix_helpers import make_env, make_obj


def _make_rule(
    actor: int,
    target: int,
    new_actor: int,
    new_target: int,
    *,
    epoch_auto_decay: int = 0,
) -> TransitionRule:
    return TransitionRule(
        actor=actor,
        target=target,
        new_actor=new_actor,
        new_target=new_target,
        auto_decay_seconds=0,
        epoch_auto_decay=epoch_auto_decay,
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
        900: make_obj(900, "Custom Antivenom"),
        901: make_obj(901, "Used Antivenom Bottle"),
    }
    bundle = msgspec.structs.replace(base_bundle, objects=objs, transitions=transitions)
    return entities, grid, wheel, bundle, accounts, social, advanced


def _make_tick_engine(
    tmp_path: Path, *, reconnect_grace_ms: int = 30_000, now_sec: float = 1_000.0
) -> tuple[TickEngine, PersistenceWorker, list[float]]:
    _e, _g, _w, bundle, _a, _s, _adv = _make_test_env(tmp_path)
    clock = [now_sec]
    persistence = PersistenceWorker(tmp_path / "world.db")
    persistence.start()
    engine = TickEngine(
        world_bundle=bundle,
        persistence=persistence,
        clock_fn=lambda: clock[0],
        reconnect_grace_ms=reconnect_grace_ms,
    )
    return engine, persistence, clock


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


def test_p1_admin_demotion_clears_vog_on_takeover_and_grace_reconnect(tmp_path: Path) -> None:
    engine, persistence, clock = _make_tick_engine(tmp_path)
    try:
        # 1. Same-account takeover with demoted role resets vog_enabled
        ent1, _ = engine.spawn_player_session(
            1, "gm1", role=RoleLevel.ADMIN, soul_id="soul_gm", account_email="gm@example.com"
        )
        ent1.vog_enabled = True
        ent2, _ = engine.spawn_player_session(
            2, "gm1", role=RoleLevel.PLAYER, soul_id="soul_gm", account_email="gm@example.com"
        )
        assert ent2.entity_id == ent1.entity_id
        assert ent2.role == RoleLevel.PLAYER
        assert ent2.vog_enabled is False

        # 2. Same-account takeover keeping ADMIN preserves vog_enabled
        ent2.role = RoleLevel.ADMIN
        ent2.vog_enabled = True
        ent3, _ = engine.spawn_player_session(
            3, "gm1", role=RoleLevel.ADMIN, soul_id="soul_gm", account_email="gm@example.com"
        )
        assert ent3.entity_id == ent1.entity_id
        assert ent3.role == RoleLevel.ADMIN
        assert ent3.vog_enabled is True

        # 3. Grace-period reconnect with demoted role resets vog_enabled
        engine.handle_player_disconnect(3)
        clock[0] += 5.0
        ent4, _ = engine.spawn_player_session(
            4, "gm1", role=RoleLevel.PLAYER, soul_id="soul_gm", account_email="gm@example.com"
        )
        assert ent4.entity_id == ent1.entity_id
        assert ent4.role == RoleLevel.PLAYER
        assert ent4.vog_enabled is False
    finally:
        persistence.shutdown_and_flush()


def test_p1_vog_gates_tightened_in_broadcaster_and_soul_ops(tmp_path: Path) -> None:
    entities, grid, _w, _b, _a, _s, _adv = _make_test_env(tmp_path)
    demoted = entities.spawn_player(
        1, "demoted", x=0, y=0, age=25.0, role=RoleLevel.PLAYER, character_name="DEMOTED"
    )
    demoted.vog_enabled = True
    admin = entities.spawn_player(
        2, "admin", x=0, y=0, age=25.0, role=RoleLevel.ADMIN, character_name="ADMIN"
    )
    admin.vog_enabled = True
    far_player = entities.spawn_player(
        3,
        "far",
        x=200,
        y=200,
        age=18.5,
        role=RoleLevel.PLAYER,
        character_name="FAR",
        soul_id="soul_far",
    )

    bcast = build_tick_broadcast(
        tick_number=1,
        grid=grid,
        entities=entities,
        entity_dirty=True,
        removed_ids=(),
        changed_tiles_by_chunk={},
        per_session={},
    )
    assert far_player.entity_id not in demoted.visible_entity_ids
    assert far_player.entity_id in admin.visible_entity_ids
    assert 1 in bcast.per_session_packets and 2 in bcast.per_session_packets

    awaken_pkts: dict[int, list[bytes]] = {}
    assert check_soul_awakening(entities, awaken_pkts) is True
    assert 1 not in awaken_pkts and 2 in awaken_pkts and 3 in awaken_pkts

    chat_pkts: dict[int, list[bytes]] = {}
    handle_say_or_self_name(far_player, "hello from afar", entities, chat_pkts)
    assert 1 not in chat_pkts and 2 in chat_pkts and 3 in chat_pkts


def test_p1_ws_auth_reconnect_resends_pending_invite_and_blocks_non_admin_vog(
    tmp_path: Path,
) -> None:
    now_sec = time.time()
    engine, persistence, _clock = _make_tick_engine(tmp_path, now_sec=now_sec)
    try:
        alice, _ = engine.spawn_player_session(
            1, "alice", role=RoleLevel.PLAYER, soul_id="s_alice", account_email="alice@example.com"
        )
        alice.character_name, alice.age = "ALICE", 20.0
        bob, _ = engine.spawn_player_session(
            2, "bob", role=RoleLevel.PLAYER, soul_id="s_bob", account_email="bob@example.com"
        )
        bob.character_name, bob.age, bob.x, bob.y = "BOB", 20.0, alice.x, alice.y
        carol, _ = engine.spawn_player_session(
            3, "carol", role=RoleLevel.PLAYER, soul_id="s_carol", account_email="carol@example.com"
        )
        carol.character_name, carol.age, carol.x, carol.y = "CAROL", 20.0, alice.x, alice.y

        now_ms = int(now_sec * 1000)
        ps: dict[int, list[bytes]] = {}
        ev: list[AppendEvent] = []
        engine.social.handle_command(
            carol,
            SocialCommand(op="invite", bond_type="bro", target="ALICE"),
            engine.entities,
            now_ms,
            ps,
            ev,
        )
        engine.social.handle_command(
            alice, SocialCommand(op="accept"), engine.entities, now_ms + 100, ps, ev
        )
        engine.social.handle_command(
            bob,
            SocialCommand(op="invite", bond_type="lover", target="ALICE"),
            engine.entities,
            now_ms - 500,
            ps,
            ev,
        )

        # Unit checks on build_pending_invite_event
        assert (
            engine.social.build_pending_invite_event(alice.entity_id, engine.entities, now_ms)
            is not None
        )
        assert (
            engine.social.build_pending_invite_event(
                alice.entity_id, engine.entities, now_ms - 500 + INVITE_EXPIRE_MS + 1
            )
            is None
        )
        bob.session_id = 0
        assert (
            engine.social.build_pending_invite_event(alice.entity_id, engine.entities, now_ms + 500)
            is None
        )
        bob.session_id = 2

        engine.account_store.upsert_account(
            "alice@example.com", "secret", soul_id="s_alice", role=RoleLevel.PLAYER
        )
        alice.vog_enabled = True
        engine.handle_player_disconnect(1)

        async def _login() -> list[object]:
            send_tx, send_rx = anyio.create_memory_object_stream[bytes](64)

            async def _ws_send(_ev: wsproto.events.Event) -> None:
                return None

            async def _close(_fn: object, _reason: object, _text: str) -> None:
                return None

            ok = await handle_unauthenticated_login(
                msg=AuthLogin(
                    protocol_version=1,
                    data_version=1,
                    identifier="alice@example.com",
                    key="secret",
                ),
                session_id=10,
                send_stream=send_tx,
                ws_send=_ws_send,
                send_close_bounded=_close,
                expected_protocol_version=1,
                expected_data_version=1,
                persistence=persistence,
                tick_engine=engine,
                peer_ip="127.0.0.1",
                rate_limiter=LoginRateLimiter(),
            )
            assert ok is True
            send_tx.close()
            return [decode_server_msg(raw) async for raw in send_rx]

        msgs = anyio.run(_login)
        assert not any(isinstance(m, VogStateUpdate) for m in msgs)
        social_idx = next(i for i, m in enumerate(msgs) if isinstance(m, SocialUpdate))
        invite_idx = next(i for i, m in enumerate(msgs) if isinstance(m, SocialInviteEvent))
        assert invite_idx > social_idx
        inv_msg = msgs[invite_idx]
        assert isinstance(inv_msg, SocialInviteEvent)
        assert inv_msg.from_entity_id == bob.entity_id
        assert inv_msg.from_label == "BOB"
        assert inv_msg.bond_type == "lover"
        assert 0.0 < inv_msg.expires_in_sec <= INVITE_EXPIRE_MS / 1000.0
    finally:
        persistence.shutdown_and_flush()


def test_p1_formal_clear_invite_field_and_receiver_notifications(tmp_path: Path) -> None:
    assert not hasattr(social_ops_mod, "_SocialUpdateWithClearInvite")
    roundtrip = decode_server_msg(encode_msg(SocialUpdate(bonds=(), clear_invite=True)))
    assert isinstance(roundtrip, SocialUpdate) and roundtrip.clear_invite is True
    assert SocialUpdate(bonds=()).clear_invite is False

    entities, _g, _w, _b, _a, social, _adv = _make_test_env(tmp_path)
    p1 = entities.spawn_player(
        1, "p1", x=0, y=0, age=20.0, role=RoleLevel.PLAYER, character_name="EVA"
    )
    entities.spawn_player(2, "p2", x=1, y=0, age=20.0, role=RoleLevel.PLAYER, character_name="ADAM")
    per_session: dict[int, list[bytes]] = {}
    append_events: list[AppendEvent] = []

    # 1. step_tick expiry pushes SocialUpdate(clear_invite=True) to online receiver
    social.handle_command(
        p1,
        SocialCommand(op="invite", bond_type="bro", target="ADAM"),
        entities,
        1_000,
        per_session,
        append_events,
    )
    per_session.clear()
    social.step_tick(entities, 1_000 + INVITE_EXPIRE_MS + 1, per_session, append_events)
    assert any(
        isinstance(m := decode_server_msg(raw), SocialUpdate) and m.clear_invite is True
        for raw in per_session.get(2, [])
    )

    # 2. clear_entity(sender) pushes SocialUpdate(clear_invite=True) to online receiver
    per_session.clear()
    social.handle_command(
        p1,
        SocialCommand(op="invite", bond_type="bro", target="ADAM"),
        entities,
        5_000,
        per_session,
        append_events,
    )
    per_session.clear()
    social.clear_entity(p1.entity_id, entities, per_session)
    assert any(
        isinstance(m := decode_server_msg(raw), SocialUpdate) and m.clear_invite is True
        for raw in per_session.get(2, [])
    )


def test_p2_partner_rename_sync_across_all_naming_entries(tmp_path: Path) -> None:
    entities, grid, wheel, bundle, accounts, social, advanced = _make_test_env(tmp_path)
    mother = entities.spawn_player(
        11, "mother", x=0, y=0, age=25.0, role=RoleLevel.PLAYER, character_name="EVE SMITH"
    )

    def _dispatch(sid: int, msg: object, per_session: dict[int, list[bytes]]) -> bool:
        dirty, _ = dispatch_chat_social_admin(
            [(sid, msg)],
            entities=entities,
            grid=grid,
            timing_wheel=wheel,
            world_bundle=bundle,
            world_seed=1,
            schedule_tile_fn=lambda x, y, oid, ms: _schedule_simple(grid, x, y, oid, ms),
            account_store=accounts,
            social=social,
            now_ms=10_000,
            per_session=per_session,
            append_events=[],
            changed_tiles_by_chunk={},
            advanced=advanced,
        )
        return dirty

    cases: list[tuple[int, int, str, object, str, int | None]] = [
        (1, 21, "p1", SocialCommand(op="name", target="ALPHA"), "ALPHA", None),
        (2, 22, "p2", SayChat(text="/name BETA"), "BETA", None),
        (3, 23, "p3", SayChat(text="I AM GAMMA"), "GAMMA", None),
        (4, 24, "p4", SayChat(text="YOU ARE DELTA"), "DELTA SMITH", mother.entity_id),
    ]
    for sid, partner_sid, ident, msg, expected_name, mom_eid in cases:
        partner = entities.spawn_player(
            partner_sid,
            f"partner_{sid}",
            x=0,
            y=0,
            age=25.0,
            role=RoleLevel.PLAYER,
            character_name=f"PARTNER{sid}",
        )
        ent = entities.spawn_player(
            sid,
            ident,
            x=0,
            y=0,
            age=20.0 if mom_eid is None else 2.0,
            role=RoleLevel.PLAYER,
            mother_entity_id=mom_eid,
        )
        ps: dict[int, list[bytes]] = {}
        ev: list[AppendEvent] = []
        social.handle_command(
            partner,
            SocialCommand(op="invite", bond_type="bro", target=str(ent.entity_id)),
            entities,
            1_000,
            ps,
            ev,
        )
        social.handle_command(ent, SocialCommand(op="accept"), entities, 1_100, ps, ev)
        assert social.are_bonded(partner.entity_id, ent.entity_id)

        per_session: dict[int, list[bytes]] = {}
        actor_sid = mother.session_id if mom_eid is not None else sid
        assert _dispatch(actor_sid, msg, per_session) is True
        assert ent.character_name == expected_name
        partner_updates = [
            m
            for raw in per_session.get(partner.session_id, [])
            if isinstance(m := decode_server_msg(raw), SocialUpdate)
        ]
        assert any(
            any(
                b.partner_entity_id == ent.entity_id and b.partner_name == expected_name
                for b in u.bonds
            )
            for u in partner_updates
        )


def test_p2_life_history_age_years_truncates_like_death_summary(tmp_path: Path) -> None:
    entities, _g, _w, _b, _a, _s, _adv = _make_test_env(tmp_path)
    ent = entities.spawn_player(
        1, "p1", x=3, y=4, age=29.9, role=RoleLevel.PLAYER, character_name="LIN", soul_id="s_lin"
    )
    rec = msgspec.msgpack.decode(
        encode_life_history(ent, "starvation", 123_456), type=LifeHistoryRecord
    )
    assert rec.age_years == 29


def test_p2_chat_heal_forwards_custom_epoch_seconds(tmp_path: Path) -> None:
    use_rule = _make_rule(900, 0, 901, 0)
    decay_rule = _make_rule(-1, 901, 0, 0, epoch_auto_decay=1)
    entities, grid, wheel, bundle, accounts, social, advanced = _make_test_env(
        tmp_path, transitions=(use_rule, decay_rule)
    )
    tr_idx = build_transition_index(bundle.transitions)
    healer = entities.spawn_player(
        1, "healer", x=0, y=0, age=20.0, role=RoleLevel.PLAYER, character_name="DOC"
    )
    healer.held_object_id = 900
    healer.bleeding_until_ms = 50_000
    healer.bleed_lethal_at_ms = 50_000
    per_session: dict[int, list[bytes]] = {}
    now_ms = 10_000
    dirty, _ = dispatch_chat_social_admin(
        [(1, SayChat(text="/bandage"))],
        entities=entities,
        grid=grid,
        timing_wheel=wheel,
        world_bundle=bundle,
        world_seed=1,
        schedule_tile_fn=lambda x, y, oid, ms: _schedule_simple(grid, x, y, oid, ms),
        account_store=accounts,
        social=social,
        now_ms=now_ms,
        per_session=per_session,
        append_events=[],
        changed_tiles_by_chunk={},
        advanced=advanced,
        transition_index=tr_idx,
        epoch_seconds=120,
    )
    assert dirty is True
    assert healer.held_object_id == 901
    assert healer.held_decay_eta_ms == now_ms + 120_000
    assert any(isinstance(decode_server_msg(raw), ChatEvent) for raw in per_session.get(1, []))
