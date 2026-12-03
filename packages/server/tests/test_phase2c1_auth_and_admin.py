"""Phase 2C-1.5 tests: AccountStore auth/TSV persistence, admin hardening, credential masking."""

from __future__ import annotations

from pathlib import Path

import msgspec
import pytest
from onelife_schema import (
    SERVER_WORLD_SCHEMA_VERSION,
    AdminCommand,
    AdminResponse,
    EntityDeltaBatch,
    RoleLevel,
    SayChat,
    ServerObjectDef,
    ServerWorldBundle,
    SocialCommand,
    SocialUpdate,
    TransitionRule,
    VogStateUpdate,
    decode_server_msg,
)
from onelife_server.auth.account_store import MAX_ADMIN_ACCOUNTS, AccountStore
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.tick_engine import TickEngine


def _obj(oid: int, name: str, **kw: object) -> ServerObjectDef:
    base = ServerObjectDef(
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
        slot_size=0.0,
        slot_time_stretch=1.0,
        slots_locked=False,
        num_uses=1,
        use_chance=1.0,
        is_person=False,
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
    return msgspec.structs.replace(base, **kw)  # type: ignore[arg-type]


def test_account_store_privilege_guard_tsv_reload_and_admin_cap(tmp_path: Path) -> None:
    """require_local_auth=False allows guests as PLAYER, rejects wrong key on registered."""
    tsv = tmp_path / "accounts.tsv"
    tsv.write_text(
        "email\tpure_key\trole\tstatus\tcreated_at\tnote\tsoul_id\n"
        "adm@test.com\tkey1\tadmin\tactive\t1000\towner\tAdminSoul\n"
        "p1@test.com\tkey2\tplayer\tactive\t1001\t\tAliceSoul\n",
        encoding="utf-8",
    )
    # Default require_local_auth=False: unregistered guest allowed as PLAYER
    open_store = AccountStore(tsv, require_local_auth=False)
    guest = open_store.authenticate("unregistered_guest", "anything")
    assert guest.ok and guest.role == RoleLevel.PLAYER and guest.soul_id is None
    # Registered ADMIN or soul_id with wrong key MUST be rejected!
    assert not open_store.authenticate("adm@test.com", "wrong").ok
    assert not open_store.authenticate("AdminSoul", "wrong").ok
    assert not open_store.authenticate("AliceSoul", "wrong").ok
    assert open_store.authenticate("AdminSoul", "key1").ok

    # /ban persisted atomically to TSV and survives reload_if_changed()
    open_store.set_status("p1@test.com", "banned")
    reloaded = AccountStore(tsv, require_local_auth=False)
    assert not reloaded.authenticate("p1@test.com", "key2").ok

    # Admin cap (<= 5) & unique soul_id
    for i in range(4):
        open_store.upsert_account(f"adm{i}@test.com", "k", role=RoleLevel.ADMIN)
    assert open_store.admin_count() == MAX_ADMIN_ACCOUNTS
    with pytest.raises(ValueError, match="Maximum admin"):
        open_store.upsert_account("adm_over@test.com", "k", role=RoleLevel.ADMIN)
    with pytest.raises(ValueError, match="already bound"):
        open_store.bind_soul_id("p1@test.com", "adminsoul")


def test_admin_safety_bounds_spawn_timer_tp_aoi_and_ban_kick_cleanup(tmp_path: Path) -> None:
    """Verify malformed admin args don't crash, /spawn schedules decay, /tp gens AOI, /ban kicks."""
    decay_rule = TransitionRule(
        actor=-1,
        target=20,
        new_actor=0,
        new_target=21,
        auto_decay_seconds=5,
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
    bundle = ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=441,
        source_commit="admin2",
        objects={
            20: _obj(20, "Berry"),
            21: _obj(21, "Rot"),
            100: _obj(100, "Pine", biomes=(0,), map_chance=1.0, permanent=True),
        },
        categories={},
        transitions=(decay_rule,),
        ground_heat={0: 0.0},
    )
    store = AccountStore()
    store.upsert_account("gm@test.com", "k", role=RoleLevel.ADMIN, soul_id="GMSoul")
    store.upsert_account("u@test.com", "k", role=RoleLevel.PLAYER, soul_id="SecretSoul")
    store.upsert_account("p2@test.com", "k", role=RoleLevel.PLAYER, soul_id="PartnerSoul")
    worker = PersistenceWorker(tmp_path / "admin.sqlite", flush_interval_sec=5.0)
    persisted = worker.start()
    try:
        engine = TickEngine(
            world_bundle=bundle, persistence=worker, persisted_chunks=persisted, account_store=store
        )
        gm, _ = engine.spawn_player_session(1, "gm", role=RoleLevel.ADMIN, soul_id="GMSoul")
        user, _ = engine.spawn_player_session(
            2, "SecretSoul", role=RoleLevel.PLAYER, soul_id="SecretSoul", account_email="u@test.com"
        )
        partner, _ = engine.spawn_player_session(
            3, "Partner", role=RoleLevel.PLAYER, soul_id="PartnerSoul", account_email="p2@test.com"
        )
        gm.food = user.food = partner.food = 18

        # Credential masking & single-life naming: born unnamed ("") and never leaks email/soul_id
        assert "secretsoul" not in user.identifier.lower()
        assert user.to_delta().name == ""
        assert user.to_delta().soul_id is None

        # Malformed admin inputs never crash
        for bad in ("/tp abc 1", "/spawn not_an_id", "/spawn 999999", "/age nan", "/age inf"):
            engine.enqueue_command(1, AdminCommand(raw_command=bad))
        b_bad = engine.step_once()
        bad_resps = [
            m
            for r in b_bad.per_session_packets.get(1, ())
            if isinstance(m := decode_server_msg(r), AdminResponse)
        ]
        assert len(bad_resps) == 5 and all(not m.ok for m in bad_resps)

        # /tp generates target AOI chunks; /spawn registers decay timer on empty tile
        engine.enqueue_command(1, AdminCommand(raw_command="/tp 100 100"))
        engine.step_once()
        assert engine.grid.has_chunk((3, 3))
        from onelife_server.world.chunk_grid import TileState

        engine.grid.set_tile(gm.x + 1, gm.y, TileState(object_id=0))
        engine.enqueue_command(1, AdminCommand(raw_command="/spawn 20"))
        engine.enqueue_command(1, AdminCommand(raw_command="/vog"))
        b_ok = engine.step_once()
        assert engine.grid.get_tile(gm.x + 1, gm.y).decay_eta_ms > 0
        assert any(
            isinstance(decode_server_msg(r), VogStateUpdate)
            for r in b_ok.per_session_packets.get(1, ())
        )

        # Bond user & partner, rename user via I AM at age 20, then /ban u@test.com
        user.age = 20.0
        partner.x, partner.y = user.x + 1, user.y
        partner.character_name = "Partner"
        engine.enqueue_command(2, SayChat(text="I AM RENAMED"))
        engine.enqueue_command(2, SocialCommand(op="invite", bond_type="bestie", target="Partner"))
        engine.step_once()
        engine.enqueue_command(3, SocialCommand(op="accept"))
        engine.step_once()
        assert engine.social.are_bonded(user.entity_id, partner.entity_id)

        engine.enqueue_command(1, AdminCommand(raw_command="/ban u@test.com"))
        b_ban = engine.step_once()
        assert 2 in b_ban.disconnect_session_ids
        assert not store.authenticate("u@test.com", "k").ok
        # Ghost entity removed in same tick + surviving partner receives SocialUpdate
        p_msgs = [decode_server_msg(r) for r in b_ban.per_session_packets.get(3, ())]
        assert any(
            isinstance(m, EntityDeltaBatch) and user.entity_id in m.removed_ids for m in p_msgs
        )
        assert any(isinstance(m, SocialUpdate) and "解除" in m.status_message for m in p_msgs)
    finally:
        worker.shutdown_and_flush()
