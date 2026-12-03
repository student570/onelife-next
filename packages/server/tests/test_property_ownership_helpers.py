"""Shared builders and fixtures for property ownership tests."""

from __future__ import annotations

import msgspec
from onelife_schema import (
    SERVER_WORLD_SCHEMA_VERSION,
    ChatEvent,
    ServerObjectDef,
    ServerWorldBundle,
    TransitionRule,
)
from onelife_server.world.chunk_grid import TileState
from onelife_server.world.entities import PlayerEntity
from onelife_server.world.tick_engine import TickEngine


def obj(
    oid: int,
    name: str,
    *,
    raw_description: str | None = None,
    permanent: bool = False,
    blocks_walking: bool = False,
    num_slots: int = 0,
    slot_size: float = 1.0,
    contain_size: float = 1.0,
    food_value: int = 0,
) -> ServerObjectDef:
    return ServerObjectDef(
        id=oid,
        raw_description=raw_description if raw_description is not None else name,
        base_name=name,
        biomes=(0,),
        permanent=permanent,
        min_pickup_age=3,
        max_pickup_age=-1,
        containable=True,
        contain_size=contain_size,
        vert_slot_rot=0.0,
        held_in_hand=True,
        rideable=False,
        blocks_walking=blocks_walking,
        left_blocking_radius=0,
        right_blocking_radius=0,
        map_chance=0.0,
        heat_value=0,
        r_value=0.0,
        food_value=food_value,
        speed_mult=1.0,
        clothing="n",
        deadly_distance=0,
        use_distance=1,
        num_slots=num_slots,
        slot_size=slot_size,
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


def rule(
    actor: int,
    target: int,
    new_actor: int,
    new_target: int,
    *,
    auto_decay_seconds: int = 0,
) -> TransitionRule:
    return TransitionRule(
        actor=actor,
        target=target,
        new_actor=new_actor,
        new_target=new_target,
        auto_decay_seconds=auto_decay_seconds,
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
        desired_move_dist=1,
    )


def decode_system_chats(per_session: dict[int, list[bytes]], session_id: int) -> list[str]:
    out: list[str] = []
    for raw in per_session.get(session_id, ()):
        try:
            ev = msgspec.msgpack.decode(raw, type=ChatEvent)
            if ev.is_system:
                out.append(ev.text)
        except msgspec.DecodeError:
            pass
    return out


def make_independent_adult(*players: PlayerEntity) -> None:
    """Reset lineage so spawned test players are unrelated adults (not Eve's babies)."""
    for ent in players:
        ent.age = 20.0
        ent.mother_entity_id = None
        ent.ancestor_ids = ()
        ent.lineage_eve_id = ent.entity_id


def build_property_bundle() -> ServerWorldBundle:
    objects: dict[int, ServerObjectDef] = {
        # Tools / normal items
        10: obj(10, "Hammer"),
        11: obj(11, "Apple", food_value=4),
        12: obj(12, "Berry", food_value=2),
        13: obj(13, "Basket", num_slots=2, slot_size=1.0),
        14: obj(14, "Stone"),
        15: obj(15, "ShakyFenceKit"),
        16: obj(16, "RenewKit"),
        17: obj(17, "Campfire", permanent=True),
        18: obj(18, "Ash", permanent=True),
        # v437 Property Fence family
        2965: obj(2965, "Proposed Property Fence", permanent=True),
        2966: obj(2966, "Proposed Property Gate", permanent=True),
        2970: obj(2970, "Approved Property Fence", permanent=True),
        2974: obj(2974, "Approved Property Gate", permanent=True),
        2959: obj(2959, "Property Fence", permanent=True, blocks_walking=True),
        2962: obj(
            2962,
            "Property Gate",
            raw_description="Property Gate +owned",
            permanent=True,
            blocks_walking=True,
        ),
        2963: obj(
            2963,
            "Property Gate Open",
            raw_description="Property Gate Open +owned",
            permanent=True,
            blocks_walking=False,
        ),
        3148: obj(
            3148,
            "Property Fence Box",
            permanent=True,
            blocks_walking=True,
            num_slots=2,
            slot_size=1.0,
        ),
        2982: obj(2982, "Shaky Property Fence", permanent=True, blocks_walking=True),
        2983: obj(
            2983,
            "Shaky Property Gate",
            raw_description="Shaky Property Gate +tempOwned",
            permanent=True,
            blocks_walking=True,
        ),
        2984: obj(
            2984,
            "Shaky Property Gate Open",
            raw_description="Shaky Property Gate Open +tempOwned",
            permanent=True,
            blocks_walking=False,
        ),
        4025: obj(4025, "Shaky Property Fence Box", permanent=True, blocks_walking=True),
        3093: obj(3093, "Renewed Property Fence", permanent=True, blocks_walking=True),
        3150: obj(3150, "Renewed Property Fence Box", permanent=True, blocks_walking=True),
        2976: obj(2976, "Rickety Property Fence", permanent=True, blocks_walking=True),
        3114: obj(3114, "Removal Notice", permanent=True, blocks_walking=False),
    }
    transitions = (
        # Build solid fence via use: Hammer(10) + Proposed(2965) -> Hammer(10) + Solid(2959)
        rule(10, 2965, 10, 2959),
        # Build shaky fence via drop: ShakyFenceKit(15) on empty(-1) -> 0 + Shaky(2982)
        rule(15, -1, 0, 2982),
        # Renew shaky fence via use: RenewKit(16) + Shaky(2982) -> 0 + Renewed(3093)
        rule(16, 2982, 0, 3093),
        # Toggle solid gate (bare-hand use): 0 + 2962 -> 0 + 2963 and back
        rule(0, 2962, 0, 2963),
        rule(0, 2963, 0, 2962),
        # Toggle shaky gate (bare-hand use): 0 + 2983 -> 0 + 2984 and back
        rule(0, 2983, 0, 2984),
        rule(0, 2984, 0, 2983),
        # Dismantle fence/rickety via Hammer(10)
        rule(10, 2959, 10, 0),
        rule(10, 2976, 10, 0),
        rule(10, 3114, 10, 0),
        # Normal interior use: Hammer(10) + Campfire(17) -> Hammer(10) + Ash(18)
        rule(10, 17, 10, 18),
        # Auto-decay solid fence (2959) -> rickety (2976) after 5s
        rule(-1, 2959, 0, 2976, auto_decay_seconds=5),
    )
    return ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=437,
        source_commit="property-test",
        objects=objects,
        categories={},
        transitions=transitions,
        ground_heat={0: 0.0},
    )


def build_5x5_enclosure(
    eng: TickEngine,
    owner_eid: int,
    world_objects: dict[int, ServerObjectDef],
    *,
    cx: int = 10,
    cy: int = 10,
    gate_oid: int = 2962,
    box_oid: int = 3148,
    now_ms: int = 100_000,
) -> list[tuple[int, int]]:
    """Build a 5x5 closed property ring centered at (cx, cy) with south gate & east box."""
    owner = eng.entities.get_by_entity_id(owner_eid)
    assert owner is not None
    ring: list[tuple[int, int]] = []
    for x in range(cx - 2, cx + 3):
        for y in range(cy - 2, cy + 3):
            if x in (cx - 2, cx + 2) or y in (cy - 2, cy + 2):
                if (x, y) == (cx, cy + 2):
                    oid = gate_oid
                elif (x, y) == (cx + 2, cy):
                    oid = box_oid
                else:
                    oid = 2959
                eng.grid.set_tile(x, y, TileState(object_id=oid))
                eng.property_manager.claim_tile(
                    x,
                    y,
                    owner,
                    object_id=oid,
                    world_objects=world_objects,
                    now_ms=now_ms,
                )
                ring.append((x, y))
    return ring
