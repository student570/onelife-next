"""Regression tests for R7 Wave 2 server VoG AOI recovery and container metadata retention."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

import msgspec
from onelife_schema import (
    ChunkDeltaBatch,
    RoleLevel,
    ServerObjectDef,
    ServerWorldBundle,
    TileAction,
    TileDelta,
    VogStateUpdate,
    decode_server_msg,
)
from onelife_server.auth.account_store import AccountStore
from onelife_server.core.container_mount_ops import (
    handle_dismount,
    handle_mount,
    try_put_mounted,
    try_take_mounted,
)
from onelife_server.core.container_transfer_ops import handle_put, handle_take
from onelife_server.core.container_wear_ops import (
    handle_unwear,
    handle_wear,
    try_put_worn,
    try_take_worn,
)
from onelife_server.core.containers import clear_contained_metadata_store
from onelife_server.core.step_types import (
    AuditEventDelta,
    ClothingChangedDelta,
    HeldChangedDelta,
    MountChangedDelta,
    PlayerSnapshot,
    TileChangedDelta,
    TileSnapshot,
)
from onelife_server.persistence.sqlite_writer import AppendEvent
from onelife_server.world.admin_ops import handle_admin_command
from onelife_server.world.broadcaster import build_tick_broadcast
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, TileState
from onelife_server.world.entities import EntityTable
from onelife_server.world.timing_wheel import DecayTimingWheel

_FALSE_FIELDS = (
    "permanent rideable blocks_walking slots_locked is_person person_no_spawn male "
    "death_marker home_marker floor floor_hugging wall_layer apocalypse_trigger "
    "monument_step monument_done monument_call var_is_numeral use_var_serial_numbers"
).split()
_ZERO_FIELDS = (
    "min_pickup_age left_blocking_radius right_blocking_radius heat_value "
    "food_value deadly_distance num_slots race become_use_target"
).split()
_ONE_FIELDS = (
    "contain_size speed_mult use_distance slot_size slot_time_stretch num_uses use_chance".split()
)
_ZERO_FLOAT_FIELDS = "vert_slot_rot map_chance r_value".split()


def _obj(oid: int, name: str, **ov: object) -> ServerObjectDef:
    base: dict[str, object] = {
        **dict.fromkeys(_FALSE_FIELDS, False),
        **dict.fromkeys(_ZERO_FIELDS, 0),
        **dict.fromkeys(_ONE_FIELDS, 1),
        **dict.fromkeys(_ZERO_FLOAT_FIELDS, 0.0),
        "id": oid,
        "raw_description": name,
        "base_name": name.split("#", 1)[0].strip(),
        "biomes": (0,),
        "max_pickup_age": -1,
        "containable": True,
        "held_in_hand": True,
        "clothing": "n",
    }
    base.update(ov)
    return msgspec.convert(base, ServerObjectDef)


def _zero_eta(_oid: int) -> int:
    return 0


def _act(action: str, x: int, y: int, slot_index: int = -1) -> TileAction:
    return TileAction(seq=1, action=action, x=x, y=y, slot_index=slot_index)


@dataclass
class _Harness:
    objs: Mapping[int, ServerObjectDef]
    players: dict[int, PlayerSnapshot]
    tiles: dict[tuple[int, int], TileSnapshot] = field(default_factory=dict)
    t_ch: list[TileChangedDelta] = field(default_factory=list)
    h_ch: list[HeldChangedDelta] = field(default_factory=list)
    c_ch: list[ClothingChangedDelta] = field(default_factory=list)
    m_ch: list[MountChangedDelta] = field(default_factory=list)
    aud: list[AuditEventDelta] = field(default_factory=list)

    def put(self, eid: int, x: int, y: int, now_ms: int = 100) -> bool:
        return handle_put(
            msg=_act("put", x, y),
            p=self.players[eid],
            coord=(x, y),
            tile=self.tiles[(x, y)],
            world_objects=self.objs,
            now_ms=now_ms,
            auto_decay_eta_fn=_zero_eta,
            local_players=self.players,
            local_tiles=self.tiles,
            tile_changes=self.t_ch,
            held_changes=self.h_ch,
            clothing_changes=self.c_ch,
            mount_changes=self.m_ch,
            audit_events=self.aud,
        )

    def take(self, eid: int, x: int, y: int, slot: int = -1, now_ms: int = 110) -> bool:
        return handle_take(
            msg=_act("take", x, y, slot),
            p=self.players[eid],
            coord=(x, y),
            tile=self.tiles[(x, y)],
            world_objects=self.objs,
            now_ms=now_ms,
            auto_decay_eta_fn=_zero_eta,
            local_players=self.players,
            local_tiles=self.tiles,
            tile_changes=self.t_ch,
            held_changes=self.h_ch,
            clothing_changes=self.c_ch,
            mount_changes=self.m_ch,
            audit_events=self.aud,
        )


def test_r7_p0_1_vog_toggle_clears_aoi_and_resends_full_chunks(tmp_path: Path) -> None:
    """R2-P0-1: /vog toggle clears actor.aoi_chunks so exiting VoG resends biome_grid & tiles."""
    entities = EntityTable()
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0))
    grid.set_chunk_biome_grid((0, 0), bytes([2] * 1024))
    grid.set_tile(3, 4, TileState(object_id=101))
    grid.set_tile(5, 6, TileState(object_id=102))

    wheel = DecayTimingWheel()
    bundle = ServerWorldBundle(
        schema_version=1,
        data_version=1,
        source_commit="test",
        objects={101: _obj(101, "Pine Tree"), 102: _obj(102, "Boulder")},
        transitions=(),
        categories={},
        ground_heat={0: 0.5},
    )
    accounts = AccountStore(tmp_path / "accounts.tsv")
    admin = entities.spawn_player(session_id=7, identifier="admin", x=3, y=4, role=RoleLevel.ADMIN)

    b0 = build_tick_broadcast(
        tick_number=1,
        grid=grid,
        entities=entities,
        entity_dirty=False,
        removed_ids=(),
        changed_tiles_by_chunk={},
        per_session={},
    )
    assert (0, 0) in admin.aoi_chunks
    assert 7 in b0.per_session_packets

    def _sched(_x: int, _y: int, _oid: int, _eta: int) -> int:
        return 0

    appends: list[AppendEvent] = []
    changed: dict[ChunkCoord, list[TileDelta]] = {}
    per_on: dict[int, list[bytes]] = {}
    handle_admin_command(
        admin,
        "/vog",
        entities=entities,
        grid=grid,
        timing_wheel=wheel,
        world_bundle=bundle,
        world_seed=1,
        schedule_tile_fn=_sched,
        account_store=accounts,
        now_ms=1_000,
        per_session=per_on,
        append_events=appends,
        changed_tiles_by_chunk=changed,
    )
    assert admin.vog_enabled is True
    assert admin.aoi_chunks == set()
    assert any(
        isinstance(m, VogStateUpdate) and m.enabled
        for m in (decode_server_msg(p) for p in per_on[7])
    )

    admin.aoi_chunks.update({(0, 0), (5, 5)})
    per_off: dict[int, list[bytes]] = {}
    handle_admin_command(
        admin,
        "/vog",
        entities=entities,
        grid=grid,
        timing_wheel=wheel,
        world_bundle=bundle,
        world_seed=1,
        schedule_tile_fn=_sched,
        account_store=accounts,
        now_ms=2_000,
        per_session=per_off,
        append_events=appends,
        changed_tiles_by_chunk=changed,
    )
    assert admin.vog_enabled is False
    assert admin.aoi_chunks == set()

    b_after = build_tick_broadcast(
        tick_number=2,
        grid=grid,
        entities=entities,
        entity_dirty=False,
        removed_ids=(),
        changed_tiles_by_chunk={},
        per_session={},
    )
    batches = [
        m
        for pkt in b_after.per_session_packets.get(7, [])
        if isinstance((m := decode_server_msg(pkt)), ChunkDeltaBatch)
        and (m.chunk_x, m.chunk_y) == (0, 0)
    ]
    assert len(batches) >= 1
    assert batches[0].biome_grid == bytes([2] * 1024)
    tile_map = {(td.x, td.y): td.object_id for batch in batches for td in batch.tiles}
    assert tile_map[(3, 4)] == 101
    assert tile_map[(5, 6)] == 102


def test_r7_p1_4_ground_and_held_container_preserve_note_metadata() -> None:
    """R2-P1-4: written note metadata_id survives ground basket and held basket put/take."""
    clear_contained_metadata_store()
    basket = _obj(292, "Basket", num_slots=3, slot_size=2.0, contain_size=2.0)
    note = _obj(840, "Written Note", contain_size=1.0, written=True)
    stone = _obj(33, "Sharp Stone", contain_size=1.0)
    h = _Harness(
        objs={292: basket, 840: note, 33: stone},
        players={
            1: PlayerSnapshot(
                entity_id=1, x=0, y=0, facing=1, held_object_id=840, held_metadata_id=42
            ),
            2: PlayerSnapshot(entity_id=2, x=5, y=5, facing=1, held_object_id=292),
        },
        tiles={
            (1, 0): TileSnapshot(object_id=292),
            (6, 5): TileSnapshot(object_id=840, metadata_id=108),
            (4, 5): TileSnapshot(object_id=0),
        },
    )

    # Ground basket: put note(42), stone(0), note(77)
    assert h.put(1, 1, 0, 100)
    assert h.players[1].held_metadata_id == 0
    h.players[1] = msgspec.structs.replace(h.players[1], held_object_id=33, held_metadata_id=0)
    assert h.put(1, 1, 0, 110)
    h.players[1] = msgspec.structs.replace(h.players[1], held_object_id=840, held_metadata_id=77)
    assert h.put(1, 1, 0, 120)

    # Take slot 0 -> note(42); take last slot -> note(77)
    assert h.take(1, 1, 0, slot=0, now_ms=130)
    assert h.players[1].held_metadata_id == 42
    assert h.h_ch[-1].held_metadata_id == 42

    h.players[1] = msgspec.structs.replace(h.players[1], held_object_id=0, held_metadata_id=0)
    assert h.take(1, 1, 0, slot=-1, now_ms=140)
    assert h.players[1].held_metadata_id == 77
    assert h.h_ch[-1].held_metadata_id == 77

    # Held basket: load ground note(108), unload to empty tile (4, 5)
    assert h.put(2, 6, 5, 200)
    assert h.players[2].held_contained_ids == (840,)
    assert h.take(2, 4, 5, slot=-1, now_ms=210)
    assert h.tiles[(4, 5)].object_id == 840
    assert h.tiles[(4, 5)].metadata_id == 108
    assert h.t_ch[-1].metadata_id == 108


def test_r7_p1_4_mounted_cart_preserves_note_metadata_across_mount_dismount() -> None:
    """R2-P1-4: written note metadata_id persists in horse-cart put/take and mount/dismount."""
    clear_contained_metadata_store()
    cart = _obj(
        778,
        "Horse-Drawn Cart",
        permanent=True,
        rideable=True,
        speed_mult=2.0,
        num_slots=4,
        slot_size=2.0,
    )
    note = _obj(840, "Written Note", contain_size=1.0, written=True)
    h = _Harness(
        objs={778: cart, 840: note},
        players={
            10: PlayerSnapshot(
                entity_id=10,
                x=0,
                y=0,
                facing=1,
                held_object_id=840,
                held_metadata_id=205,
                mounted_object_id=778,
            )
        },
        tiles={(1, 0): TileSnapshot(object_id=0)},
    )

    def _mput(ms: int) -> bool:
        return try_put_mounted(
            p=h.players[10],
            i_obj=note,
            has_sub=False,
            world_objects=h.objs,
            now_ms=ms,
            auto_decay_eta_fn=_zero_eta,
            local_players=h.players,
            held_changes=h.h_ch,
            mount_changes=h.m_ch,
            audit_events=h.aud,
        )

    assert _mput(300)
    assert h.players[10].mounted_contained_ids == (840,)
    assert try_take_mounted(
        msg=_act("take_mounted", 0, 0),
        p=h.players[10],
        world_objects=h.objs,
        now_ms=310,
        auto_decay_eta_fn=_zero_eta,
        local_players=h.players,
        held_changes=h.h_ch,
        mount_changes=h.m_ch,
        audit_events=h.aud,
    )
    assert h.players[10].held_metadata_id == 205
    assert h.h_ch[-1].held_metadata_id == 205

    # Put note(309) -> dismount -> mount -> take back
    h.players[10] = msgspec.structs.replace(h.players[10], held_object_id=840, held_metadata_id=309)
    assert _mput(320)
    assert handle_dismount(
        msg=_act("dismount", 1, 0),
        p=h.players[10],
        coord=(1, 0),
        tile=h.tiles[(1, 0)],
        world_objects=h.objs,
        now_ms=330,
        auto_decay_eta_fn=_zero_eta,
        local_players=h.players,
        local_tiles=h.tiles,
        tile_changes=h.t_ch,
        mount_changes=h.m_ch,
        audit_events=h.aud,
    )
    assert handle_mount(
        msg=_act("mount", 1, 0),
        p=h.players[10],
        coord=(1, 0),
        tile=h.tiles[(1, 0)],
        world_objects=h.objs,
        now_ms=340,
        auto_decay_eta_fn=_zero_eta,
        local_players=h.players,
        local_tiles=h.tiles,
        tile_changes=h.t_ch,
        mount_changes=h.m_ch,
        audit_events=h.aud,
    )
    assert try_take_mounted(
        msg=_act("take_mounted", 0, 0),
        p=h.players[10],
        world_objects=h.objs,
        now_ms=350,
        auto_decay_eta_fn=_zero_eta,
        local_players=h.players,
        held_changes=h.h_ch,
        mount_changes=h.m_ch,
        audit_events=h.aud,
    )
    assert h.players[10].held_metadata_id == 309
    assert h.h_ch[-1].held_metadata_id == 309


def test_r7_p1_4_worn_backpack_preserves_note_metadata_across_wear_swap_unwear() -> None:
    """R2-P1-4: written note metadata_id survives backpack put/take, wear swap, and unwear."""
    clear_contained_metadata_store()
    pack = _obj(500, "Backpack", clothing="p", num_slots=4, slot_size=1.0, contain_size=2.0)
    note = _obj(840, "Written Note", contain_size=1.0, written=True)
    h = _Harness(
        objs={500: pack, 840: note},
        players={
            20: PlayerSnapshot(
                entity_id=20,
                x=0,
                y=0,
                facing=1,
                held_object_id=840,
                held_metadata_id=411,
                clothing_slots=(("p", 500),),
            )
        },
        tiles={
            (1, 0): TileSnapshot(object_id=840, metadata_id=512),
            (2, 0): TileSnapshot(object_id=0),
            (3, 0): TileSnapshot(object_id=0),
        },
    )

    assert try_put_worn(
        msg=_act("put_worn", 0, 0),
        p=h.players[20],
        i_obj=note,
        has_sub=False,
        world_objects=h.objs,
        now_ms=400,
        auto_decay_eta_fn=_zero_eta,
        local_players=h.players,
        held_changes=h.h_ch,
        clothing_changes=h.c_ch,
        audit_events=h.aud,
    )
    assert try_take_worn(
        msg=_act("take_worn", 0, 0),
        p=h.players[20],
        world_objects=h.objs,
        now_ms=410,
        auto_decay_eta_fn=_zero_eta,
        local_players=h.players,
        held_changes=h.h_ch,
        clothing_changes=h.c_ch,
        audit_events=h.aud,
    )
    assert h.players[20].held_metadata_id == 411
    assert h.h_ch[-1].held_metadata_id == 411

    # Put note(613) into worn pack, load note(512) into held pack, then wear-swap & unwear
    h.players[20] = msgspec.structs.replace(h.players[20], held_object_id=840, held_metadata_id=613)
    assert try_put_worn(
        msg=_act("put_worn", 0, 0),
        p=h.players[20],
        i_obj=note,
        has_sub=False,
        world_objects=h.objs,
        now_ms=420,
        auto_decay_eta_fn=_zero_eta,
        local_players=h.players,
        held_changes=h.h_ch,
        clothing_changes=h.c_ch,
        audit_events=h.aud,
    )
    h.players[20] = msgspec.structs.replace(h.players[20], held_object_id=500, held_metadata_id=0)
    assert h.put(20, 1, 0, 430)
    assert handle_wear(
        msg=_act("wear", 0, 0),
        p=h.players[20],
        world_objects=h.objs,
        now_ms=440,
        auto_decay_eta_fn=_zero_eta,
        local_players=h.players,
        held_changes=h.h_ch,
        clothing_changes=h.c_ch,
        audit_events=h.aud,
    )
    assert h.take(20, 2, 0, now_ms=450)
    assert h.tiles[(2, 0)].metadata_id == 613

    h.players[20] = msgspec.structs.replace(h.players[20], held_object_id=0, held_contained_ids=())
    assert handle_unwear(
        msg=_act("unwear", 0, 0),
        p=h.players[20],
        world_objects=h.objs,
        now_ms=460,
        auto_decay_eta_fn=_zero_eta,
        local_players=h.players,
        held_changes=h.h_ch,
        clothing_changes=h.c_ch,
        audit_events=h.aud,
    )
    assert h.take(20, 3, 0, now_ms=470)
    assert h.tiles[(3, 0)].metadata_id == 512
