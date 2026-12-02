"""World state runtime (ChunkGrid, EntityTable, DecayTimingWheel, TickEngine)."""

from __future__ import annotations

from onelife_server.world.broadcaster import TickBroadcast, build_tick_broadcast
from onelife_server.world.chunk_grid import (
    CHUNK_SIZE,
    ChunkCoord,
    ChunkCorruptError,
    ChunkGrid,
    LocalCoord,
    TileState,
    world_to_chunk,
)
from onelife_server.world.entities import (
    CLOTHING_SLOT_ORDER,
    DEFAULT_PLAYER_OBJECT_ID,
    EntityTable,
    PlayerEntity,
)
from onelife_server.world.lineage import LineageBirthResult, LineageManager
from onelife_server.world.social_ops import SocialManager
from onelife_server.world.tick_engine import BirthContext, TickEngine
from onelife_server.world.timing_wheel import (
    DEFAULT_EPOCH_SECONDS,
    DecayTimerEntry,
    DecayTimingWheel,
    compute_decay_duration_ms,
)

__all__ = [
    "CHUNK_SIZE",
    "CLOTHING_SLOT_ORDER",
    "DEFAULT_EPOCH_SECONDS",
    "DEFAULT_PLAYER_OBJECT_ID",
    "BirthContext",
    "ChunkCoord",
    "ChunkCorruptError",
    "ChunkGrid",
    "DecayTimerEntry",
    "DecayTimingWheel",
    "EntityTable",
    "LineageBirthResult",
    "LineageManager",
    "LocalCoord",
    "PlayerEntity",
    "SocialManager",
    "TickBroadcast",
    "TickEngine",
    "TileState",
    "build_tick_broadcast",
    "compute_decay_duration_ms",
    "world_to_chunk",
]
