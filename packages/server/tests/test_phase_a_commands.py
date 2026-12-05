"""Phase A tests: character_name lookup, social/admin command feedback, VOG /tp sync, naming."""

from __future__ import annotations

from pathlib import Path

from onelife_schema import (
    SERVER_WORLD_SCHEMA_VERSION,
    AdminCommand,
    AdminResponse,
    ChatEvent,
    RoleLevel,
    SayChat,
    ServerObjectDef,
    ServerWorldBundle,
    SocialCommand,
    SocialInviteEvent,
    SocialUpdate,
    VogStateUpdate,
    decode_server_msg,
)
from onelife_server.auth.account_store import AccountStore
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.tick_engine import TickBroadcast, TickEngine


def _obj(oid: int, name: str) -> ServerObjectDef:
    return ServerObjectDef(
        id=oid,
        raw_description=name,
        base_name=name,
        biomes=(0,),
        permanent=False,
        min_pickup_age=3,
        max_pickup_age=-1,
        containable=True,
        contain_size=1.0,
        vert_slot_rot=0.0,
        held_in_hand=True,
        rideable=False,
        blocks_walking=False,
        left_blocking_radius=0,
        right_blocking_radius=0,
        map_chance=0.0,
        heat_value=0,
        r_value=0.0,
        food_value=0,
        speed_mult=1.0,
        clothing="n",
        deadly_distance=0,
        use_distance=1,
        num_slots=0,
        slot_size=1.0,
        slot_time_stretch=1.0,
        slots_locked=False,
        num_uses=1,
        use_chance=1.0,
        is_person=(oid == 19),
        race=0,
        person_no_spawn=False,
        male=False,
        death_marker=False,
        home_marker=False,
        floor=False,
        floor_hugging=False,
        wall_layer=False,
        apocalypse_trigger=False,
        monument_step=False,
        monument_done=False,
        monument_call=False,
        become_use_target=-1,
        var_is_numeral=False,
        use_var_serial_numbers=False,
    )


def _bundle() -> ServerWorldBundle:
    return ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=441,
        source_commit="phase_a",
        objects={19: _obj(19, "Person")},
        categories={},
        transitions=(),
        ground_heat={0: 0.0},
    )


def _decode_all(batch: TickBroadcast, sid: int) -> list[object]:
    return [decode_server_msg(raw) for raw in batch.per_session_packets.get(sid, ())]


def test_social_commands_resolve_character_name_and_feedback(tmp_path: Path) -> None:
    worker = PersistenceWorker(tmp_path / "world.sqlite", flush_interval_sec=5.0)
    worker.start()
    persisted: dict[tuple[int, int], bytes] = {}
    clk = [1000.0]
    try:
        engine = TickEngine(
            world_bundle=_bundle(),
            persistence=worker,
            persisted_chunks=persisted,
            clock_fn=lambda: clk[0],
        )
        alice, _ = engine.spawn_player_session(1, "acct_a", soul_id="SOUL_A")
        bob, _ = engine.spawn_player_session(2, "acct_b", soul_id="SOUL_B")
        alice.age = 20.0
        bob.age = 20.0
        alice.character_name = "ALICE"
        bob.character_name = "BOBBY"
        bob.x = alice.x + 1
        bob.y = alice.y

        # /invite by character_name (case-insensitive)
        engine.enqueue_command(1, SayChat(text="/invite lover bobby"))
        clk[0] += 0.05
        out1 = engine.step_once()
        assert any(isinstance(m, SocialInviteEvent) for m in _decode_all(out1, 2))

        # /decline sends feedback to both sender and decliner
        engine.enqueue_command(2, SocialCommand(op="decline"))
        clk[0] += 0.05
        out2 = engine.step_once()
        s2_msgs = _decode_all(out2, 2)
        assert any(
            isinstance(m, SocialUpdate) and m.status_message == "已拒绝邀约" for m in s2_msgs
        )
        assert any(
            isinstance(m, ChatEvent) and "BOBBY 拒绝了邀约" in m.text for m in _decode_all(out2, 1)
        )

        # Re-invite and accept, then /find shows character_name, /unrel with empty target unbonds
        engine.enqueue_command(1, SayChat(text="/invite bestie bobby"))
        clk[0] += 0.05
        engine.step_once()
        engine.enqueue_command(2, SayChat(text="/accept"))
        clk[0] += 0.05
        engine.step_once()

        engine.enqueue_command(1, SayChat(text="/find"))
        clk[0] += 0.05
        out3 = engine.step_once()
        assert any(isinstance(m, ChatEvent) and "BOBBY" in m.text for m in _decode_all(out3, 1))

        engine.enqueue_command(1, SocialCommand(op="unrel", target=""))
        clk[0] += 0.05
        out4 = engine.step_once()
        assert any(
            isinstance(m, SocialUpdate) and m.status_message == "已解除关系"
            for m in _decode_all(out4, 1)
        )
        # Second /unrel reports no active bonds
        engine.enqueue_command(1, SocialCommand(op="unrel", target=""))
        clk[0] += 0.05
        out5 = engine.step_once()
        assert any(
            isinstance(m, ChatEvent) and m.is_system and "没有可解除" in m.text
            for m in _decode_all(out5, 1)
        )
    finally:
        worker.shutdown_and_flush()


def test_admin_commands_character_name_ban_and_vog_tp(tmp_path: Path) -> None:
    worker = PersistenceWorker(tmp_path / "world.sqlite", flush_interval_sec=5.0)
    worker.start()
    tsv = tmp_path / "accounts.tsv"
    store = AccountStore(tsv, require_local_auth=False)
    store.upsert_account("user@example.com", "key1", role=RoleLevel.PLAYER, soul_id="SOUL_U")
    persisted: dict[tuple[int, int], bytes] = {}
    clk = [2000.0]
    try:
        engine = TickEngine(
            world_bundle=_bundle(),
            persistence=worker,
            persisted_chunks=persisted,
            account_store=store,
            clock_fn=lambda: clk[0],
        )
        _adm, _ = engine.spawn_player_session(1, "adm@example.com", role=RoleLevel.ADMIN)
        usr, _ = engine.spawn_player_session(
            2, "user@example.com", account_email="user@example.com", soul_id="SOUL_U"
        )
        usr.character_name = "HERO"

        # /ban nonexistent returns ok=False
        engine.enqueue_command(1, AdminCommand(raw_command="/ban nobody_missing"))
        clk[0] += 0.05
        out1 = engine.step_once()
        resps1 = [m for m in _decode_all(out1, 1) if isinstance(m, AdminResponse)]
        assert resps1 and resps1[0].ok is False

        # /vog ON + /tp syncs VogStateUpdate
        engine.enqueue_command(1, AdminCommand(raw_command="/vog"))
        clk[0] += 0.05
        engine.step_once()
        engine.enqueue_command(1, AdminCommand(raw_command="/tp 15 -8"))
        clk[0] += 0.05
        out2 = engine.step_once()
        vogs = [m for m in _decode_all(out2, 1) if isinstance(m, VogStateUpdate)]
        assert (
            vogs and vogs[-1].enabled is True and (vogs[-1].center_x, vogs[-1].center_y) == (15, -8)
        )

        # /ban by character_name bans underlying account_email
        engine.enqueue_command(1, AdminCommand(raw_command="/ban hero"))
        clk[0] += 0.05
        out3 = engine.step_once()
        resps3 = [m for m in _decode_all(out3, 1) if isinstance(m, AdminResponse)]
        assert resps3 and resps3[0].ok is True
        rec = store.get_by_identifier("user@example.com")
        assert rec is not None and rec.status == "banned"
    finally:
        worker.shutdown_and_flush()


def test_naming_usage_and_errors_do_not_leak_to_public_chat(tmp_path: Path) -> None:
    worker = PersistenceWorker(tmp_path / "world.sqlite", flush_interval_sec=5.0)
    worker.start()
    persisted: dict[tuple[int, int], bytes] = {}
    clk = [3000.0]
    try:
        engine = TickEngine(
            world_bundle=_bundle(),
            persistence=worker,
            persisted_chunks=persisted,
            clock_fn=lambda: clk[0],
        )
        p1, _ = engine.spawn_player_session(1, "p1")
        p2, _ = engine.spawn_player_session(2, "p2")
        p1.age = 20.0
        p2.x = p1.x + 20
        clk[0] += 0.05
        engine.step_once()

        engine.enqueue_command(1, SayChat(text="I AM "))
        engine.enqueue_command(1, SayChat(text="YOU ARE CHILD"))
        clk[0] += 0.05
        out = engine.step_once()
        assert [m for m in _decode_all(out, 2) if isinstance(m, ChatEvent)] == []
        p1_chats = [m for m in _decode_all(out, 1) if isinstance(m, ChatEvent)]
        assert len(p1_chats) == 2 and all(c.is_system for c in p1_chats)
    finally:
        worker.shutdown_and_flush()
