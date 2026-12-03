"""Property Fence Ownership System: v437 classification, BFS enclosure, access & commands."""

from __future__ import annotations

from onelife_server.world.property_ops_chat import (
    TickPropertyGuard,
    handle_property_chat,
)
from onelife_server.world.property_ops_chat import (
    format_property_info as _format_property_info,
)
from onelife_server.world.property_ops_chat import (
    format_public_trusted_list as _format_public_trusted_list,
)
from onelife_server.world.property_ops_chat import (
    is_safe_public_owner_name as _is_safe_public_owner_name,
)
from onelife_server.world.property_ops_chat import (
    resolve_public_owner_label as _resolve_public_owner_label,
)
from onelife_server.world.property_ops_manager import PropertyManager
from onelife_server.world.property_ops_models import (
    ACTIVE_PROPERTY_IDS,
    APPROVED_FENCE_IDS,
    APPROVED_GATE_IDS,
    DEFAULT_HEIRLESS_GRACE_MS,
    DEFAULT_RENEWED_TTL_MS,
    DEFAULT_SHAKY_TTL_MS,
    DEGRADED_PROPERTY_IDS,
    ENCLOSURE_CACHE_TTL_MS,
    MAX_ENCLOSURE_CACHE_ENTRIES,
    MAX_ENCLOSURE_RADIUS,
    MAX_ENCLOSURE_TILES,
    PROPERTY_BOX_IDS,
    PROPERTY_GATE_IDS,
    PROPOSED_FENCE_IDS,
    PROPOSED_GATE_IDS,
    PROPOSED_OR_APPROVED_IDS,
    REMOVAL_NOTICE_IDS,
    RENEWED_BOX_IDS,
    RENEWED_FENCE_IDS,
    RENEWED_PROPERTY_IDS,
    RICKETY_PROPERTY_IDS,
    SHAKY_BOX_IDS,
    SHAKY_FENCE_IDS,
    SHAKY_GATE_IDS,
    SOLID_BOX_IDS,
    SOLID_FENCE_IDS,
    SOLID_GATE_IDS,
    TEMPORARY_PROPERTY_IDS,
    PropertyRecord,
    is_active_property_object,
    is_degraded_property_object,
    is_pending_property_object,
    is_property_box,
    is_property_gate,
    is_renewed_property_object,
    is_temporary_property_object,
    resolve_player_account_id,
)
from onelife_server.world.property_ops_models import (
    PROTECTED_TILE_ACTIONS as _PROTECTED_TILE_ACTIONS,
)
from onelife_server.world.property_ops_models import (
    obj_text as _obj_text,
)
from onelife_server.world.property_ops_models import (
    player_display_name as _player_display_name,
)

__all__ = [
    "ACTIVE_PROPERTY_IDS",
    "APPROVED_FENCE_IDS",
    "APPROVED_GATE_IDS",
    "DEFAULT_HEIRLESS_GRACE_MS",
    "DEFAULT_RENEWED_TTL_MS",
    "DEFAULT_SHAKY_TTL_MS",
    "DEGRADED_PROPERTY_IDS",
    "ENCLOSURE_CACHE_TTL_MS",
    "MAX_ENCLOSURE_CACHE_ENTRIES",
    "MAX_ENCLOSURE_RADIUS",
    "MAX_ENCLOSURE_TILES",
    "PROPERTY_BOX_IDS",
    "PROPERTY_GATE_IDS",
    "PROPOSED_FENCE_IDS",
    "PROPOSED_GATE_IDS",
    "PROPOSED_OR_APPROVED_IDS",
    "REMOVAL_NOTICE_IDS",
    "RENEWED_BOX_IDS",
    "RENEWED_FENCE_IDS",
    "RENEWED_PROPERTY_IDS",
    "RICKETY_PROPERTY_IDS",
    "SHAKY_BOX_IDS",
    "SHAKY_FENCE_IDS",
    "SHAKY_GATE_IDS",
    "SOLID_BOX_IDS",
    "SOLID_FENCE_IDS",
    "SOLID_GATE_IDS",
    "TEMPORARY_PROPERTY_IDS",
    "_PROTECTED_TILE_ACTIONS",
    "PropertyManager",
    "PropertyRecord",
    "TickPropertyGuard",
    "_format_property_info",
    "_format_public_trusted_list",
    "_is_safe_public_owner_name",
    "_obj_text",
    "_player_display_name",
    "_resolve_public_owner_label",
    "handle_property_chat",
    "is_active_property_object",
    "is_degraded_property_object",
    "is_pending_property_object",
    "is_property_box",
    "is_property_gate",
    "is_renewed_property_object",
    "is_temporary_property_object",
    "resolve_player_account_id",
]
