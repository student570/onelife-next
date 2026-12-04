"""Per-tick property guard and `/prop` / `/trust` / `/untrust` chat commands."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING

import msgspec
from onelife_schema import ChatEvent, ServerObjectDef

from onelife_server.core.social import can_reveal_soul
from onelife_server.world.chunk_grid import ChunkGrid, world_to_chunk
from onelife_server.world.entities import EntityTable, PlayerEntity
from onelife_server.world.property_ops_models import (
    PROTECTED_TILE_ACTIONS,
    PropertyRecord,
    is_property_gate,
    player_display_name,
    resolve_player_account_id,
)

if TYPE_CHECKING:
    from onelife_server.core.step_kernel import TileSnapshot
    from onelife_server.world.property_ops_manager import PropertyManager


class _LocalTilesGridView:
    """Lightweight read-only overlay applying same-tick `local_tiles` over `ChunkGrid`."""

    __slots__ = ("_grid", "_local_tiles")

    def __init__(
        self,
        grid: ChunkGrid,
        local_tiles: Mapping[tuple[int, int], TileSnapshot],
    ) -> None:
        self._grid = grid
        self._local_tiles = local_tiles

    def get_loaded_object_id(self, x: int, y: int) -> int | None:
        cc, _ = world_to_chunk(x, y)
        if not self._grid.has_chunk(cc):
            return None
        snap = self._local_tiles.get((x, y))
        if snap is not None:
            return snap.object_id
        return self._grid.get_tile(x, y).object_id


class TickPropertyGuard:
    """Read-only per-tick property access guard passed into step_kernel & container_actions."""

    __slots__ = ("_entities", "_grid", "_manager", "_now_ms", "_world_objects")

    def __init__(
        self,
        *,
        manager: PropertyManager,
        entities: EntityTable,
        grid: ChunkGrid,
        world_objects: Mapping[int, ServerObjectDef],
        now_ms: int,
    ) -> None:
        self._manager = manager
        self._entities = entities
        self._grid = grid
        self._world_objects = world_objects
        self._now_ms = now_ms

    def _resolve_grid_and_cache(
        self,
        local_tiles: Mapping[tuple[int, int], TileSnapshot] | None,
    ) -> tuple[ChunkGrid | _LocalTilesGridView, bool]:
        if not local_tiles:
            return self._grid, True
        has_changes = False
        for (lx, ly), snap in local_tiles.items():
            cc, _ = world_to_chunk(lx, ly)
            if (
                not self._grid.has_chunk(cc)
                or self._grid.get_tile(lx, ly).object_id != snap.object_id
            ):
                has_changes = True
                break
        return _LocalTilesGridView(self._grid, local_tiles), not has_changes

    def can_pass_gate(
        self,
        entity_id: int,
        x: int,
        y: int,
        local_tiles: Mapping[tuple[int, int], TileSnapshot] | None = None,
    ) -> bool | None:
        """Return True if authorized for owned gate, False if denied, None if not an owned gate."""
        if local_tiles is not None and (x, y) in local_tiles:
            oid = local_tiles[(x, y)].object_id
        else:
            oid = self._grid.get_tile(x, y).object_id
        obj = self._world_objects.get(oid) if oid > 0 else None
        if not is_property_gate(oid, obj):
            return None
        tile_grid, _ = self._resolve_grid_and_cache(local_tiles)
        rec = self._manager.get_active_record(
            x, y, now_ms=self._now_ms, grid=tile_grid, world_objects=self._world_objects
        )
        if rec is None:
            return None
        actor = self._entities.get_by_entity_id(entity_id)
        if actor is None:
            return False
        return self._manager.is_authorized(rec, actor, now_ms=self._now_ms)

    def check_tile_action(
        self,
        entity_id: int,
        action: str,
        x: int,
        y: int,
        local_tiles: Mapping[tuple[int, int], TileSnapshot] | None = None,
    ) -> str | None:
        """Return Chinese denial hint if action on `(x, y)` violates property ownership."""
        if action not in PROTECTED_TILE_ACTIONS:
            return None
        if self._manager.claim_count() == 0:
            return None
        actor = self._entities.get_by_entity_id(entity_id)
        if actor is None:
            return None

        if local_tiles is not None and (x, y) in local_tiles:
            oid = local_tiles[(x, y)].object_id
        else:
            oid = self._grid.get_tile(x, y).object_id
        obj = self._world_objects.get(oid) if oid > 0 else None
        tile_grid, use_cache = self._resolve_grid_and_cache(local_tiles)

        # 1. Direct property fence/gate/box protection
        direct = self._manager.get_active_record(
            x, y, now_ms=self._now_ms, grid=tile_grid, world_objects=self._world_objects
        )
        if direct is not None:
            if self._manager.is_authorized(direct, actor, now_ms=self._now_ms):
                return None
            if is_property_gate(oid, obj):
                return "该领地大门归他人所有，你没有开关或通行权限"
            return "该领地设施受所有权保护，你没有操作权限"

        # 2. Enclosed interior protection
        enclosed = self._manager.find_enclosing_record(
            x, y, tile_grid, self._world_objects, now_ms=self._now_ms, use_cache=use_cache
        )
        if enclosed is not None:
            if self._manager.is_authorized(enclosed, actor, now_ms=self._now_ms):
                return None
            return "该区域位于他人闭合领地内，你没有操作权限"
        return None


def is_safe_public_owner_name(
    owner_name: str,
    owner_account_id: str,
    entities: EntityTable | None,
) -> bool:
    """Return True if stored `owner_name` is safe to show without leaking email or underage soul."""
    cleaned = owner_name.strip()
    if not cleaned or "@" in cleaned:
        return False
    low = cleaned.lower()
    if owner_account_id and low == owner_account_id.strip().lower():
        return False
    if entities is not None:
        for ent in entities.all_entities():
            if ent.soul_id and not can_reveal_soul(ent.age) and ent.soul_id.strip().lower() == low:
                return False
    return True


def resolve_public_owner_label(rec: PropertyRecord, entities: EntityTable | None) -> str:
    """Resolve privacy-safe public display label for property owner."""
    if entities is not None:
        if rec.owner_entity_id > 0:
            owner_ent = entities.get_by_entity_id(rec.owner_entity_id)
            if owner_ent is not None and owner_ent.session_id > 0:
                return player_display_name(owner_ent)
        if rec.owner_account_id:
            for ent in entities.all_entities():
                if ent.session_id > 0 and resolve_player_account_id(ent) == rec.owner_account_id:
                    return player_display_name(ent)
    if is_safe_public_owner_name(rec.owner_name, rec.owner_account_id, entities):
        return rec.owner_name.strip()
    return "匿名领主"


def format_public_trusted_list(rec: PropertyRecord, entities: EntityTable | None) -> str:
    """Format trusted members using online public names and an offline count summary only."""
    online_labels: list[str] = []
    matched_accounts: set[str] = set()
    matched_eids: set[int] = set()
    if entities is not None:
        for ent in entities.all_entities():
            if ent.session_id <= 0:
                continue
            acc = resolve_player_account_id(ent)
            in_eids = ent.entity_id in rec.trusted_entity_ids
            in_accs = bool(acc and acc in rec.trusted_account_ids)
            if in_eids or in_accs:
                online_labels.append(player_display_name(ent))
                matched_eids.add(ent.entity_id)
                if acc:
                    matched_accounts.add(acc)
    unmatched_accounts = rec.trusted_account_ids - matched_accounts
    unmatched_eids = rec.trusted_entity_ids - matched_eids
    offline_named: list[str] = []
    unnamed_acc_count = 0
    for acc in sorted(unmatched_accounts):
        lbl = rec.trusted_labels.get(acc, "").strip()
        if lbl and is_safe_public_owner_name(lbl, acc, entities):
            offline_named.append(f"{lbl}(离线)")
        else:
            unnamed_acc_count += 1
    extra_offline = max(unnamed_acc_count, len(unmatched_eids) - len(offline_named))

    parts: list[str] = sorted(online_labels) + offline_named
    if extra_offline > 0:
        parts.append(f"离线成员 {extra_offline} 人")
    return "、".join(parts) if parts else "无"


def format_property_info(
    manager: PropertyManager,
    actor: PlayerEntity,
    grid: ChunkGrid,
    world_objects: Mapping[int, ServerObjectDef],
    *,
    entities: EntityTable | None = None,
    now_ms: int,
) -> str:
    """Format `/prop info` response for actor's tile or adjacent property."""
    target_rec: PropertyRecord | None = None
    is_enclosed = False

    # Prefer direct check on actor tile -> enclosed check -> adjacent fence tile
    direct, enclosed_flag = manager.get_effective_protection(
        actor.x, actor.y, grid, world_objects, now_ms=now_ms
    )
    if direct is not None:
        target_rec = direct
        is_enclosed = enclosed_flag
    else:
        for dy in (0, -1, 1):
            for dx in (0, -1, 1):
                if dx == 0 and dy == 0:
                    continue
                adj = manager.get_active_record(
                    actor.x + dx,
                    actor.y + dy,
                    now_ms=now_ms,
                    grid=grid,
                    world_objects=world_objects,
                )
                if adj is not None:
                    target_rec = adj
                    break
            if target_rec is not None:
                break

    if target_rec is None:
        return "当前位置及相邻格未检测到有效领地归属（闭合保护: 否）"

    owner_label = resolve_public_owner_label(target_rec, entities)
    trusted_str = format_public_trusted_list(target_rec, entities)
    enclosed_str = "是" if is_enclosed else "否"
    auth_str = (
        "有" if manager.is_authorized(target_rec, actor, now_ms=now_ms, entities=entities) else "无"
    )
    if target_rec.expires_ms > 0:
        rem_sec = max(0, (target_rec.expires_ms - now_ms) // 1000)
        status_str = f"限时保护（剩余 {rem_sec} 秒）"
    else:
        status_str = "稳固保护"
    return (
        f"领地归属: {owner_label} | 状态: {status_str} | 闭合保护: {enclosed_str} "
        f"| 你的权限: {auth_str} | 已授权: {trusted_str}"
    )


def _find_trusted_online_target(
    manager: PropertyManager,
    actor: PlayerEntity,
    arg: str,
    entities: EntityTable,
    *,
    now_ms: int,
) -> PlayerEntity | None:
    """Prefer an online entity matching `arg` who is trusted on `actor`'s active claims."""
    cleaned = arg.strip()
    if not cleaned or cleaned.isdigit():
        return None
    trusted_accs: set[str] = set()
    trusted_eids: set[int] = set()
    for rec in manager.all_records():
        if manager.is_owner(rec, actor) and not (now_ms > 0 and rec.is_expired(now_ms)):
            trusted_accs.update(rec.trusted_account_ids)
            trusted_eids.update(rec.trusted_entity_ids)
    if not trusted_accs and not trusted_eids:
        return None
    low = cleaned.lower()
    for ent in entities.all_entities():
        if ent.entity_id == actor.entity_id or ent.session_id <= 0:
            continue
        ent_acc = resolve_player_account_id(ent)
        in_trusted = ent.entity_id in trusted_eids or bool(ent_acc and ent_acc in trusted_accs)
        if not in_trusted:
            continue
        if (ent.character_name and ent.character_name.lower() == low) or (
            can_reveal_soul(ent.age) and ent.soul_id and ent.soul_id.lower() == low
        ):
            return ent
    return None


def handle_property_chat(
    manager: PropertyManager,
    actor: PlayerEntity,
    txt: str,
    entities: EntityTable,
    grid: ChunkGrid,
    find_target_fn: Callable[[PlayerEntity, str, EntityTable], PlayerEntity | None],
    *,
    world_objects: Mapping[int, ServerObjectDef],
    now_ms: int = 0,
    per_session: dict[int, list[bytes]] | None = None,
) -> tuple[bool, str | None]:
    """Handle `/prop info|trust|untrust|release`, `/trust`, and `/untrust` commands."""
    stripped = txt.strip()
    if not stripped.startswith("/"):
        return False, None

    parts = stripped.split()
    head = parts[0].lower()
    if head not in ("/prop", "/trust", "/untrust"):
        return False, None

    if head == "/trust":
        sub = "trust"
        arg = " ".join(parts[1:]).strip()
    elif head == "/untrust":
        sub = "untrust"
        arg = " ".join(parts[1:]).strip()
    else:
        if len(parts) < 2:
            return True, "用法: /prop <info|trust <名|ID>|untrust <名|ID>|release>"
        sub = parts[1].lower()
        arg = " ".join(parts[2:]).strip()

    if sub == "info":
        return True, format_property_info(
            manager, actor, grid, world_objects, entities=entities, now_ms=now_ms
        )

    if actor.age < 3.0:
        return True, "未满 3 岁无法执行领地管理指令"

    if sub == "trust":
        if not arg:
            return True, "用法: /prop trust <玩家名|ID> 或 /trust <玩家名|ID>"
        target = find_target_fn(actor, arg, entities)
        if not isinstance(target, PlayerEntity):
            return True, "未找到目标玩家"
        ok, count = manager.trust_player(actor, target, now_ms=now_ms)
        if not ok:
            return True, "你当前名下没有有效领地可授权"
        t_label = player_display_name(target)
        if per_session is not None and target.session_id > 0:
            notice = ChatEvent(
                speaker_entity_id=0,
                speaker_name="SYSTEM",
                text=f"{player_display_name(actor)} 已授予你领地通行与操作权限",
                is_system=True,
            )
            per_session.setdefault(target.session_id, []).append(msgspec.msgpack.encode(notice))
        return True, f"已授予 {t_label} 领地通行与操作权限（共 {count} 处领地）"

    if sub == "untrust":
        if not arg:
            return True, "用法: /prop untrust <玩家名|ID|all> 或 /untrust <玩家名|ID|all>"
        if arg.lower() == "all":
            ok_all, count_all, label_all = manager.untrust_by_query(actor, "all", now_ms=now_ms)
            if not ok_all:
                return True, "你的领地当前没有可撤销的授权成员"
            return True, f"已撤销 {label_all} 的领地权限（共 {count_all} 处领地）"
        target = _find_trusted_online_target(manager, actor, arg, entities, now_ms=now_ms)
        if target is None:
            target = find_target_fn(actor, arg, entities)
        if isinstance(target, PlayerEntity):
            ok, count = manager.untrust_player(actor, target, now_ms=now_ms)
            if ok:
                t_label = player_display_name(target)
                if per_session is not None and target.session_id > 0:
                    notice = ChatEvent(
                        speaker_entity_id=0,
                        speaker_name="SYSTEM",
                        text=f"{player_display_name(actor)} 已撤销你的领地通行与操作权限",
                        is_system=True,
                    )
                    per_session.setdefault(target.session_id, []).append(
                        msgspec.msgpack.encode(notice)
                    )
                return True, f"已撤销 {t_label} 的领地权限（共 {count} 处领地）"
        ok_off, count_off, label_off = manager.untrust_by_query(actor, arg, now_ms=now_ms)
        if ok_off:
            return True, f"已撤销 {label_off} 的领地权限（共 {count_off} 处领地）"
        if isinstance(target, PlayerEntity):
            return True, "该玩家不在你的领地授权列表中"
        return True, "未找到匹配的在线或离线授权成员"

    if sub == "release":
        released = manager.release_nearby_property(actor, grid, world_objects, now_ms=now_ms)
        if released <= 0:
            return True, "当前所在或相邻位置没有属于你的可放弃领地"
        return True, f"已放弃当前领地归属（共释放 {released} 格领地设施）"

    return True, "用法: /prop <info|trust <名|ID>|untrust <名|ID>|release>"
