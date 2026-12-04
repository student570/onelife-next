"""Shared builders for R5 server game-command & admin-audit tests."""

from __future__ import annotations

from onelife_schema import (
    SERVER_WORLD_SCHEMA_VERSION,
    ServerObjectDef,
    ServerWorldBundle,
    decode_server_msg,
)
from onelife_server.world.entities import EntityTable, PlayerEntity


def obj(oid: int, name: str) -> ServerObjectDef:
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


def bundle(extra: dict[int, ServerObjectDef] | None = None) -> ServerWorldBundle:
    objs: dict[int, ServerObjectDef] = {
        191: obj(191, "Bone Needle"),
        192: obj(192, "Needle and Thread"),
        1126: obj(1126, "Needle and Ball of Thread"),
        1378: obj(1378, "Sterile Wool Pad"),
        31: obj(31, "Wild Gooseberry"),
    }
    if extra:
        objs.update(extra)
    return ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=437,
        source_commit="r5-audit",
        objects=objs,
        categories={},
        transitions=(),
        ground_heat={0: 0.0},
    )


def decode_session(per_session: dict[int, list[bytes]], sid: int) -> list[object]:
    return [decode_server_msg(raw) for raw in per_session.get(sid, ())]


def find_by_name(actor: PlayerEntity, token: str, entities: EntityTable) -> PlayerEntity | None:
    low = token.strip().lower()
    if token.strip().isdigit():
        found = entities.get_by_entity_id(int(token.strip()))
        return found if found is not None and found.entity_id != actor.entity_id else None
    for ent in entities.all_entities():
        if ent.entity_id != actor.entity_id and ent.character_name.lower() == low:
            return ent
    return None
