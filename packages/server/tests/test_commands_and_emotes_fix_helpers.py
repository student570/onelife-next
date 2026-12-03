"""Shared helpers for commands and emotes fix tests."""

from __future__ import annotations

from pathlib import Path

from onelife_schema import (
    SERVER_WORLD_SCHEMA_VERSION,
    ChatEvent,
    SayChat,
    ServerObjectDef,
    ServerWorldBundle,
    TileDelta,
    decode_server_msg,
)
from onelife_server.auth.account_store import AccountStore
from onelife_server.persistence.sqlite_writer import AppendEvent
from onelife_server.world.advanced_ops import (
    AdvancedWorldState,
)
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid
from onelife_server.world.entities import EntityTable, PlayerEntity
from onelife_server.world.property_ops import PropertyManager
from onelife_server.world.social_ops import (
    SocialManager,
    dispatch_chat_social_admin,
)
from onelife_server.world.timing_wheel import DecayTimingWheel


def make_obj(oid: int, name: str) -> ServerObjectDef:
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


def make_env(
    tmp_path: Path,
) -> tuple[
    EntityTable,
    ChunkGrid,
    DecayTimingWheel,
    ServerWorldBundle,
    AccountStore,
    SocialManager,
    AdvancedWorldState,
]:
    bundle = ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=441,
        source_commit="cmd-fix-test",
        objects={19: make_obj(19, "Person")},
        categories={},
        transitions=(),
        ground_heat={0: 0.0},
    )
    entities = EntityTable()
    grid = ChunkGrid()
    wheel = DecayTimingWheel()
    accounts = AccountStore(tmp_path / "accounts.sqlite")
    social = SocialManager()
    advanced = AdvancedWorldState()
    return entities, grid, wheel, bundle, accounts, social, advanced


def dispatch_cmd(
    sid: int,
    text: str,
    *,
    entities: EntityTable,
    grid: ChunkGrid,
    wheel: DecayTimingWheel,
    bundle: ServerWorldBundle,
    accounts: AccountStore,
    social: SocialManager,
    advanced: AdvancedWorldState,
    now_ms: int = 10_000,
    property_manager: PropertyManager | None = None,
) -> tuple[bool, dict[int, list[object]]]:
    per_session: dict[int, list[bytes]] = {}
    append_events: list[AppendEvent] = []
    changed: dict[ChunkCoord, list[TileDelta]] = {}
    dirty, _ = dispatch_chat_social_admin(
        [(sid, SayChat(text=text))],
        entities=entities,
        grid=grid,
        timing_wheel=wheel,
        world_bundle=bundle,
        world_seed=1,
        schedule_tile_fn=lambda _x, _y, _oid, _ms: 0,
        account_store=accounts,
        social=social,
        now_ms=now_ms,
        per_session=per_session,
        append_events=append_events,
        changed_tiles_by_chunk=changed,
        advanced=advanced,
        property_manager=property_manager,
    )
    decoded: dict[int, list[object]] = {
        s: [decode_server_msg(raw) for raw in pkts] for s, pkts in per_session.items()
    }
    return dirty, decoded


def chat_texts(decoded: dict[int, list[object]], sid: int) -> list[str]:
    return [m.text for m in decoded.get(sid, []) if isinstance(m, ChatEvent)]


def spawn_player(
    entities: EntityTable,
    sid: int,
    ident: str,
    *,
    name: str,
    x: int = 0,
    y: int = 0,
    age: float = 20.0,
    soul_id: str | None = None,
) -> PlayerEntity:
    ent = entities.spawn_player(
        sid,
        ident,
        x=x,
        y=y,
        age=age,
        character_name=name,
        soul_id=soul_id,
    )
    ent.curse_tokens = 2
    return ent
