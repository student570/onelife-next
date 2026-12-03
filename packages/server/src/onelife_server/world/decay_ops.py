"""World decay ops: tile, floor, contained-slot, held/mounted/clothing decays & drops."""

from __future__ import annotations

from onelife_server.world.decay_ops_drop import (
    DEFAULT_DROP_SEARCH_RADIUS,
    DEFAULT_MAX_DECAYS_PER_TICK,
    FLOOR_DECAY_SLOT_INDEX,
    drop_item_to_world,
    find_nearest_empty_tile,
)
from onelife_server.world.decay_ops_drop import (
    normalize_sub_tuples as _normalize_sub_tuples,
)
from onelife_server.world.decay_ops_drop import (
    schedule_tile_slot_timers as _schedule_tile_slot_timers,
)
from onelife_server.world.decay_ops_player import process_player_item_decays
from onelife_server.world.decay_ops_player_slots import (
    decay_slot_sequence as _decay_slot_sequence,
)
from onelife_server.world.decay_ops_tile import process_due_decays
from onelife_server.world.decay_ops_tile_slots import (
    process_contained_slot_decay as _process_contained_slot_decay,
)
from onelife_server.world.decay_ops_tile_slots import (
    process_contained_sub_slot_decay as _process_contained_sub_slot_decay,
)
from onelife_server.world.decay_ops_tile_slots import (
    process_floor_decay as _process_floor_decay,
)

__all__ = [
    "DEFAULT_DROP_SEARCH_RADIUS",
    "DEFAULT_MAX_DECAYS_PER_TICK",
    "FLOOR_DECAY_SLOT_INDEX",
    "_decay_slot_sequence",
    "_normalize_sub_tuples",
    "_process_contained_slot_decay",
    "_process_contained_sub_slot_decay",
    "_process_floor_decay",
    "_schedule_tile_slot_timers",
    "drop_item_to_world",
    "find_nearest_empty_tile",
    "process_due_decays",
    "process_player_item_decays",
]
