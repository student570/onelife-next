"""Round 5 Track D regression tests: property lifecycle, offline untrust, soul awaken & social."""

from __future__ import annotations

import msgspec
from onelife_schema import ServerObjectDef, SocialCommand, SocialUpdate, SoulAwaken
from onelife_server.persistence.sqlite_writer import AppendEvent
from onelife_server.world.chunk_grid import ChunkGrid, TileState
from onelife_server.world.entities import EntityTable
from onelife_server.world.property_ops_chat import format_property_info, handle_property_chat
from onelife_server.world.property_ops_manager import PropertyManager
from onelife_server.world.property_ops_models import PropertyRecord
from onelife_server.world.social_ops import SocialManager
from onelife_server.world.soul_ops import check_soul_awakening


def _make_obj(oid: int, name: str) -> ServerObjectDef:
    return ServerObjectDef(
        id=oid,
        raw_description=name,
        base_name=name,
        biomes=(),
        permanent=True,
        min_pickup_age=0,
        max_pickup_age=100,
        containable=False,
        contain_size=1.0,
        vert_slot_rot=0.0,
        held_in_hand=False,
        rideable=False,
        blocks_walking=True,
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
        become_use_target=False,
        var_is_numeral=False,
        use_var_serial_numbers=False,
    )


def _solid_fence() -> ServerObjectDef:
    return _make_obj(2959, "Property Fence")


def _shaky_fence() -> ServerObjectDef:
    return _make_obj(2982, "Shaky Property Fence")


def test_r5_d1_clear_account_grace_expiry_on_unloaded_chunk() -> None:
    """Heirless grace expiry on an unloaded chunk must be cleared on owner respawn,
    while native shaky-fence expiry on an unloaded chunk must stay intact."""
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0))
    grid.set_tile(2, 2, TileState(object_id=2959))
    grid.set_tile(3, 2, TileState(object_id=2982))
    objs = {2959: _solid_fence(), 2982: _shaky_fence()}

    entities = EntityTable()
    owner = entities.spawn_player(1, "Eve", x=2, y=2, age=20.0, soul_id="SOUL_OWNER")
    pm = PropertyManager()
    pm.claim_tile(2, 2, owner, object_id=2959, world_objects=objs, now_ms=1_000, grid=grid)
    pm.claim_tile(3, 2, owner, object_id=2982, world_objects=objs, now_ms=1_000, grid=grid)

    # Simulate heirless death -> solid fence gets grace_expiry=True; shaky keeps native TTL
    pm.handle_owner_death(owner, entities, now_ms=2_000, grace_ms=600_000)
    solid_rec = pm.get_record(2, 2)
    shaky_rec = pm.get_record(3, 2)
    assert (
        solid_rec is not None and solid_rec.grace_expiry is True and solid_rec.expires_ms == 602_000
    )
    assert (
        shaky_rec is not None
        and shaky_rec.grace_expiry is False
        and shaky_rec.expires_ms == 602_000
    )

    # Round-trip through SQLite row serialization
    reloaded = PropertyManager()
    reloaded.load_persisted([solid_rec.to_row(), shaky_rec.to_row()])
    assert reloaded.get_record(2, 2) is not None and reloaded.get_record(2, 2).grace_expiry is True  # type: ignore[union-attr]

    # Separate native shaky fence with grace_expiry=False on an unloaded chunk
    native_shaky = PropertyRecord(
        x=99,
        y=99,
        owner_account_id="soul_owner",
        owner_entity_id=owner.entity_id,
        owner_lineage_id=owner.lineage_eve_id,
        expires_ms=500_000,
        grace_expiry=False,
    )
    reloaded._claims[(99, 99)] = native_shaky  # pyright: ignore[reportPrivateUsage]

    # Evict chunk (0, 0) so all claims are on unloaded chunks
    empty_grid = ChunkGrid()
    reborn = entities.spawn_player(2, "Eve2", x=500, y=500, age=14.0, soul_id="SOUL_OWNER")
    cleared = reloaded.clear_account_grace_expiry(
        reborn, now_ms=10_000, grid=empty_grid, world_objects=objs
    )
    assert cleared == 1
    rec_solid = reloaded.get_record(2, 2)
    rec_native = reloaded.get_record(99, 99)
    assert rec_solid is not None and rec_solid.expires_ms == 0 and rec_solid.grace_expiry is False
    assert rec_native is not None and rec_native.expires_ms == 500_000


def test_r5_d2_disconnect_timeout_and_offline_heir_skipped() -> None:
    """Offline kin must not inherit; disconnect timeout enters grace instead of transfer."""
    entities = EntityTable()
    owner = entities.spawn_player(
        1, "Owner", x=0, y=0, age=25.0, soul_id="SOUL_A", lineage_eve_id=10
    )
    offline_child = entities.spawn_player(
        2,
        "Child",
        x=1,
        y=0,
        age=10.0,
        soul_id="SOUL_B",
        mother_entity_id=owner.entity_id,
        lineage_eve_id=10,
    )
    entities.detach_session(2, 1_000)
    online_kin = entities.spawn_player(
        3, "Kin", x=50, y=50, age=20.0, soul_id="SOUL_C", lineage_eve_id=10
    )

    pm = PropertyManager()
    objs = {2959: _solid_fence()}
    pm.claim_tile(0, 0, owner, object_id=2959, world_objects=objs, now_ms=1_000)

    # Disconnect timeout: must NOT transfer to online distant kin or offline child
    heir_disc = pm.handle_owner_death(owner, entities, now_ms=5_000, is_disconnect_timeout=True)
    assert heir_disc is None
    rec = pm.get_record(0, 0)
    assert rec is not None and rec.owner_account_id == "soul_a" and rec.grace_expiry is True

    # Real death: offline child is skipped, online kin inherits
    heir_real = pm.handle_owner_death(owner, entities, now_ms=6_000, is_disconnect_timeout=False)
    assert heir_real is not None and heir_real.entity_id == online_kin.entity_id
    assert offline_child.session_id == 0


def test_r5_d3_untrust_offline_member_by_name_or_all() -> None:
    """Owners can untrust offline/dead/reborn players by last name, account_id, or `all`."""
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0))
    grid.set_tile(0, 0, TileState(object_id=2959))
    objs = {2959: _solid_fence()}

    entities = EntityTable()
    owner = entities.spawn_player(1, "Alice", x=0, y=0, age=20.0, soul_id="SOUL_ALICE")
    owner.character_name = "ALICE"
    bob = entities.spawn_player(2, "Bob", x=1, y=0, age=20.0, soul_id="SOUL_BOB")
    bob.character_name = "BOB"
    pm = PropertyManager()
    pm.claim_tile(0, 0, owner, object_id=2959, world_objects=objs, now_ms=1_000, grid=grid)

    ok, _ = pm.trust_player(owner, bob, now_ms=1_500)
    assert ok
    # Bob goes offline / dies and is removed
    entities.remove_entity(bob.entity_id)

    info = format_property_info(pm, owner, grid, objs, entities=entities, now_ms=2_000)
    assert "BOB(离线)" in info

    handled, reply = handle_property_chat(
        pm,
        owner,
        "/untrust BOB",
        entities,
        grid,
        lambda _a, _q, _e: None,
        world_objects=objs,
        now_ms=2_500,
    )
    assert handled and reply is not None and "已撤销" in reply
    rec = pm.get_record(0, 0)
    assert rec is not None and not rec.trusted_account_ids

    # Re-trust and test `/untrust all`
    charlie = entities.spawn_player(3, "Charlie", x=1, y=0, age=20.0, soul_id="SOUL_CHARLIE")
    charlie.character_name = "CHARLIE"
    pm.trust_player(owner, charlie, now_ms=3_000)
    entities.remove_entity(charlie.entity_id)
    handled_all, reply_all = handle_property_chat(
        pm,
        owner,
        "/untrust all",
        entities,
        grid,
        lambda _a, _q, _e: None,
        world_objects=objs,
        now_ms=3_500,
    )
    assert handled_all and reply_all is not None and "全部授权成员" in reply_all
    assert not rec.trusted_account_ids and not rec.trusted_entity_ids


def test_r5_d4_soul_awaken_notifies_bonded_partners() -> None:
    """Turning 18 pushes SocialUpdate with newly revealed partner_soul_id to bonded partners."""
    entities = EntityTable()
    a = entities.spawn_player(1, "A", x=0, y=0, age=17.5, soul_id="SOUL_A")
    b = entities.spawn_player(2, "B", x=100, y=100, age=25.0, soul_id="SOUL_B")
    b.soul_awakened = True
    sm = SocialManager()
    sm._bonds[a.entity_id] = {b.entity_id: "bestie"}  # pyright: ignore[reportPrivateUsage]
    sm._bonds[b.entity_id] = {a.entity_id: "bestie"}  # pyright: ignore[reportPrivateUsage]

    a.age = 18.0
    per_session: dict[int, list[bytes]] = {}
    assert check_soul_awakening(entities, per_session, social=sm) is True
    # A gets SoulAwaken; distant bonded partner B gets SocialUpdate with partner_soul_id="SOUL_A"
    b_pkts = [msgspec.msgpack.decode(raw, type=SocialUpdate) for raw in per_session.get(2, ())]
    assert len(b_pkts) == 1
    assert b_pkts[0].bonds[0].partner_soul_id == "SOUL_A"
    a_awaken = [msgspec.msgpack.decode(raw, type=SoulAwaken) for raw in per_session.get(1, ())]
    assert len(a_awaken) == 1 and a_awaken[0].soul_id == "SOUL_A"


def test_r5_d5_d6_social_clear_invite_and_accept_distance_gate() -> None:
    """/accept checks SOCIAL_RADIUS; /accept & /decline set clear_invite=True on actor only."""
    entities = EntityTable()
    adult1 = entities.spawn_player(2, "Adult1", x=1, y=0, age=20.0, soul_id="SOUL_1")
    adult2 = entities.spawn_player(3, "Adult2", x=1, y=1, age=20.0, soul_id="SOUL_2")
    sm = SocialManager()
    appends: list[AppendEvent] = []
    per_s: dict[int, list[bytes]] = {}

    # Invite succeeds in range, then target walks away -> accept rejected with clear_invite=True
    sm.handle_command(
        adult1,
        SocialCommand(op="invite", bond_type="bestie", target=str(adult2.entity_id)),
        entities,
        1_000,
        per_s,
        appends,
    )
    adult2.x = 50
    per_s.clear()
    sm.handle_command(adult2, SocialCommand(op="accept"), entities, 1_100, per_s, appends)
    assert not sm.are_bonded(adult1.entity_id, adult2.entity_id)
    far_updates = [
        msgspec.msgpack.decode(raw, type=SocialUpdate)
        for raw in per_s.get(adult2.session_id, ())
        if b"bonds" in raw
    ]
    assert len(far_updates) == 1 and far_updates[0].clear_invite is True
    adult2.x = 1

    # Adult1 invites Adult2 -> Adult2 declines -> clear_invite=True
    per_s.clear()
    sm.handle_command(
        adult1,
        SocialCommand(op="invite", bond_type="bestie", target=str(adult2.entity_id)),
        entities,
        2_000,
        per_s,
        appends,
    )
    per_s.clear()
    sm.handle_command(adult2, SocialCommand(op="decline"), entities, 2_100, per_s, appends)
    dec_updates = [
        msgspec.msgpack.decode(raw, type=SocialUpdate)
        for raw in per_s.get(adult2.session_id, ())
        if b"clear_invite" in raw or b"bonds" in raw
    ]
    assert len(dec_updates) == 1 and dec_updates[0].clear_invite is True

    # Adult1 invites Adult2 -> Adult2 accepts -> actor gets clear_invite=True, sender gets False
    per_s.clear()
    sm.handle_command(
        adult1,
        SocialCommand(op="invite", bond_type="bestie", target=str(adult2.entity_id)),
        entities,
        3_000,
        per_s,
        appends,
    )
    per_s.clear()
    sm.handle_command(adult2, SocialCommand(op="accept"), entities, 3_100, per_s, appends)
    a2_updates = [
        msgspec.msgpack.decode(raw, type=SocialUpdate)
        for raw in per_s.get(adult2.session_id, ())
        if b"bonds" in raw
    ]
    a1_updates = [
        msgspec.msgpack.decode(raw, type=SocialUpdate)
        for raw in per_s.get(adult1.session_id, ())
        if b"bonds" in raw
    ]
    assert len(a2_updates) == 1 and a2_updates[0].clear_invite is True
    assert len(a1_updates) == 1 and a1_updates[0].clear_invite is False
