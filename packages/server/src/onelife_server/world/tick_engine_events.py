"""Tick command filtering, monument/apocalypse detection, and deadly hazard checks."""

from __future__ import annotations

from typing import TYPE_CHECKING

import msgspec
from onelife_schema import ChatEvent, TileAction, TileDelta

from onelife_server.core.step_kernel import SimInputCommand
from onelife_server.world.advanced_ops_hazards import (
    pop_last_hazard_kind,
    try_heal_tile_action_impl,
)
from onelife_server.world.chunk_grid import ChunkCoord
from onelife_server.world.entities import PlayerEntity
from onelife_server.world.timing_wheel import DEFAULT_EPOCH_SECONDS

if TYPE_CHECKING:
    from onelife_server.world.tick_engine import TickEngine

_EXILE_ALLOWED_ACTIONS: frozenset[str] = frozenset({"eat", "wear", "unwear", "drop", "dismount"})
_COLD_HINT_TEXT: str = "体温过低，饥饿消耗加快！请尽快靠近火源、进入室内或穿戴保暖衣物"
_HOT_HINT_TEXT: str = "体温过高，饥饿消耗加快！请脱下厚重衣物或移步阴凉地形散热"


def emit_throttled_system_hint(
    ent: PlayerEntity,
    text: str,
    now_ms: int,
    per_session: dict[int, list[bytes]],
    *,
    cooldown_ms: int = 2500,
) -> bool:
    """Send a system ChatEvent to `ent`, suppressing identical text within `cooldown_ms`."""
    if ent.session_id <= 0 or not text:
        return False
    if ent.last_sys_hint_text == text and 0 < (now_ms - ent.last_sys_hint_ms) < cooldown_ms:
        return False
    ent.last_sys_hint_text = text
    ent.last_sys_hint_ms = now_ms
    per_session.setdefault(ent.session_id, []).append(
        msgspec.msgpack.encode(ChatEvent(0, "SYSTEM", text, is_system=True))
    )
    return True


def emit_physiology_edge_hints(
    ent: PlayerEntity,
    *,
    prev_dying: bool,
    cur_dying: bool,
    satisfied_craving: bool,
    now_ms: int,
    per_session: dict[int, list[bytes]],
) -> None:
    """Emit edge-triggered hints for starvation danger, craving bonus, and extreme temp."""
    if ent.session_id <= 0:
        return
    if cur_dying and not prev_dying:
        emit_throttled_system_hint(
            ent,
            "饥饿濒死警报！请立刻进食，否则数秒内将饿死",
            now_ms,
            per_session,
            cooldown_ms=10_000,
        )
    if satisfied_craving:
        emit_throttled_system_hint(
            ent,
            f"渴望达成（YUM）！当前美味加成 +{ent.yum_bonus}，连击 x{ent.yum_chain}",
            now_ms,
            per_session,
            cooldown_ms=500,
        )
    if ent.temperature <= 0.12:
        emit_throttled_system_hint(ent, _COLD_HINT_TEXT, now_ms, per_session, cooldown_ms=20_000)
    elif ent.temperature >= 0.88:
        emit_throttled_system_hint(ent, _HOT_HINT_TEXT, now_ms, per_session, cooldown_ms=20_000)


def filter_tick_commands(
    engine: TickEngine,
    raw_commands: tuple[SimInputCommand, ...],
    now_ms: int,
    epoch_seconds: int = DEFAULT_EPOCH_SECONDS,
) -> tuple[tuple[SimInputCommand, ...], bool]:
    filtered_cmds: list[SimInputCommand] = []
    heal_action_dirty = False
    for c in raw_commands:
        if isinstance(c.msg, TileAction):
            act = engine.entities.get_by_entity_id(c.entity_id)
            if (
                act is not None
                and c.msg.action not in _EXILE_ALLOWED_ACTIONS
                and engine._advanced.is_exiled_near_leader(act, engine.entities)  # pyright: ignore[reportPrivateUsage]
            ):
                emit_throttled_system_hint(
                    act,
                    "你已被附近领袖流放，无法在此处执行该操作",
                    now_ms,
                    engine._pending_social_packets,  # pyright: ignore[reportPrivateUsage]
                )
                continue
            if act is not None:
                handled_heal, heal_ok = try_heal_tile_action_impl(
                    act,
                    c.msg.action,
                    c.msg.x,
                    c.msg.y,
                    engine.entities,
                    engine._world_bundle.objects,  # pyright: ignore[reportPrivateUsage]
                    now_ms,
                    engine._pending_social_packets,  # pyright: ignore[reportPrivateUsage]
                    grid=engine.grid,
                    transition_index=engine._transition_index,  # pyright: ignore[reportPrivateUsage]
                    epoch_seconds=epoch_seconds,
                )
                if handled_heal:
                    act.last_seq = max(act.last_seq, c.msg.seq)
                    if heal_ok:
                        heal_action_dirty = True
                    continue
        filtered_cmds.append(c)
    return tuple(filtered_cmds), heal_action_dirty


def check_monuments_and_hazards(
    engine: TickEngine,
    *,
    tile_changes: tuple[object, ...],
    changed_tiles_by_chunk: dict[ChunkCoord, list[TileDelta]],
    now_ms: int,
    per_session: dict[int, list[bytes]],
    dirty_entity_ids: set[int],
) -> tuple[int, int, int] | None:
    monument_candidates: list[tuple[int, int, int]] = []
    seen_monument_keys: set[tuple[int, int, int]] = set()
    for td_list in changed_tiles_by_chunk.values():
        for td in td_list:
            key = (td.x, td.y, td.object_id)
            if key not in seen_monument_keys:
                seen_monument_keys.add(key)
                monument_candidates.append(key)
    for tc in tile_changes:
        new_oid = int(getattr(tc, "new_object_id", 0))
        key = (int(getattr(tc, "x", 0)), int(getattr(tc, "y", 0)), new_oid)
        if key not in seen_monument_keys:
            seen_monument_keys.add(key)
            monument_candidates.append(key)
    apocalypse_trigger_pos: tuple[int, int, int] | None = None
    world_objects = engine._world_bundle.objects  # pyright: ignore[reportPrivateUsage]
    for mx, my, m_oid in monument_candidates:
        m_obj = world_objects.get(m_oid) if m_oid > 0 else None
        if m_obj is None:
            engine._advanced.clear_monument_tile((mx, my))  # pyright: ignore[reportPrivateUsage]
            continue
        was_apoc = engine._advanced.apocalypse_triggered  # pyright: ignore[reportPrivateUsage]
        announce = engine._advanced.record_monument_or_apocalypse(  # pyright: ignore[reportPrivateUsage]
            m_obj, now_ms=now_ms, pos=(mx, my)
        )
        if announce:
            ann_pkt = msgspec.msgpack.encode(ChatEvent(0, "SYSTEM", announce, is_system=True))
            for sid in engine.entities.session_ids():
                per_session.setdefault(sid, []).append(ann_pkt)
            if (
                m_obj.apocalypse_trigger and not was_apoc and engine._advanced.apocalypse_triggered  # pyright: ignore[reportPrivateUsage]
            ):
                apocalypse_trigger_pos = (mx, my, m_oid)

    if not engine.is_tutorial:
        injured = engine._advanced.check_deadly_hazards(  # pyright: ignore[reportPrivateUsage]
            engine.entities,
            engine.grid,
            world_objects,
            now_ms,
            transition_index=engine._transition_index,  # pyright: ignore[reportPrivateUsage]
            schedule_tile_fn=lambda x, y, oid, ts: engine.schedule_tile_with_decay(
                x, y, oid, now_ms=ts, ephemeral_if_cyclic=True
            ),
            changed_tiles_by_chunk=changed_tiles_by_chunk,
            animal_motion=engine._animal_motion,  # pyright: ignore[reportPrivateUsage]
        )
        if injured:
            for inj in injured:
                dirty_entity_ids.add(inj.entity_id)
            for inj in injured:
                kind = pop_last_hazard_kind(inj.entity_id)
                if inj.session_id > 0:
                    if kind == "fever" or (
                        not kind
                        and not (inj.bleed_lethal_at_ms > 0 or inj.bleeding_until_ms > now_ms)
                    ):
                        warn_text = (
                            "你被蚊虫叮咬感染了黄热病 (Yellow Fever)！"
                            "体温升高且饥饿加快，注意进食，稍后会自然恢复。"
                        )
                    elif inj.last_hazard_object_id == 764:
                        warn_text = (
                            "你被响尾蛇咬伤中毒流血！请在 30 秒内手持抗蛇毒道具"
                            "点击自己或让同伴为你解毒止血！"
                        )
                    else:
                        warn_text = (
                            "你被危险生物咬伤流血！请在 30 秒内手持绷带/无菌羊毛垫"
                            "点击自己或输入 /bandage 止血！"
                        )
                    warn_pkt = msgspec.msgpack.encode(
                        ChatEvent(0, "SYSTEM", warn_text, is_system=True)
                    )
                    per_session.setdefault(inj.session_id, []).append(warn_pkt)
    return apocalypse_trigger_pos
