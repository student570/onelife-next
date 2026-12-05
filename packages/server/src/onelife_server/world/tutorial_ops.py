"""Isolated tutorial world loader, spawn, anti-softlock fire rules, and completion tracking."""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, cast

import msgspec
from onelife_schema import (
    ChatEvent,
    ChunkDeltaBatch,
    RoleLevel,
    ServerObjectDef,
    ServerWorldBundle,
    TileDelta,
    TutorialStateUpdate,
    TutorialTileSpec,
)

from onelife_server.core.container_slot_meta import use_contained_metadata_store
from onelife_server.persistence.sqlite_writer import (
    AppendEvent,
    PersistenceWorker,
    PropertyClaimRow,
    WriterHealth,
)
from onelife_server.world.advanced_ops_hazards import use_hazard_kinds_store
from onelife_server.world.biome_gen import derive_biome_quads_from_grid
from onelife_server.world.broadcaster import TickBroadcast
from onelife_server.world.chunk_grid import (
    CHUNK_SIZE,
    ChunkCoord,
    ChunkGrid,
    TileState,
    world_to_chunk,
)
from onelife_server.world.entities import PlayerEntity

if TYPE_CHECKING:
    from onelife_server.core.transition_lookup import TransitionIndex
    from onelife_server.world.tick_engine import TickEngine

FINAL_TUTORIAL_TORCH_UNLIT_OID: int = 1415
FINAL_TUTORIAL_TORCH_LIT_OID: int = 1416
TUTORIAL_HOT_COALS_OID: int = 1417
TUTORIAL2_SLOW_FIRE_OID: int = 346
TUTORIAL_FIREBRAND_OID: int = 248
TUTORIAL_ASHES_OID: int = 86
TUTORIAL_FIRE_OID: int = 82
TUTORIAL_NORMAL_COALS_OID: int = 85
TUTORIAL_STONE_RADIUS: int = 4
TUTORIAL_BOUND_HINT_COOLDOWN_MS: int = 3000
TUTORIAL_BOUND_HINT_MESSAGE: str = "已到达教程区域边界，请沿指引方向继续探索"
_TUTORIAL_BOUND_HINT_PKT: bytes = msgspec.msgpack.encode(
    ChatEvent(0, "SYSTEM", TUTORIAL_BOUND_HINT_MESSAGE, is_system=True)
)
TUTORIAL_COMPLETE_MESSAGE: str = "恭喜完成新手教程！你已掌握基础生存技能。"
TUTORIAL1_WELCOME_MESSAGE: str = (
    "欢迎来到新手生存教程！请向右沿途靠近指引石碑学习采集、制作与生火，最终点燃终点火炬完成教程。"
)
TUTORIAL2_WELCOME_MESSAGE: str = (
    "欢迎来到进阶生存教程！请向西避开响尾蛇，前往慢火堆旁取火点亮终点火炬即可通关。"
)
_EMPTY_TUTORIAL_BIOME_GRID: bytes = bytes(CHUNK_SIZE * CHUNK_SIZE)
_EMPTY_TUTORIAL_BIOME_QUADS: tuple[int, ...] = derive_biome_quads_from_grid(
    _EMPTY_TUTORIAL_BIOME_GRID
)
_TUTORIAL_MAP_FILE_CACHE: dict[tuple[str, int], tuple[TutorialTileSpec, ...]] = {}


class NullPersistenceWorker:
    """In-memory no-op persistence stub for isolated ephemeral tutorial engines."""

    health: WriterHealth = WriterHealth.STOPPED
    fatal_error: BaseException | None = None

    def load_world_meta(self) -> dict[str, str]:
        return {}

    def load_advanced_state(self) -> tuple[dict[int, str], list[tuple[str, str]]]:
        return {}, []

    def load_property_claims(self) -> list[PropertyClaimRow]:
        return []

    def load_chunk_on_demand(self, coord: ChunkCoord) -> bytes | None:
        return None

    def enqueue_metadata_text(self, metadata_id: int, text: str) -> None:
        return None

    def enqueue_curse_change(self, target_key: str, giver_key: str, active: bool) -> None:
        return None

    def enqueue_world_meta(self, key: str, value: str) -> None:
        return None

    def enqueue_property_claim(self, row: PropertyClaimRow) -> None:
        return None

    def enqueue_property_claim_delete(self, x: int, y: int) -> None:
        return None

    def enqueue_chunk_snapshot(self, coord: ChunkCoord, raw_snap: bytes) -> None:
        return None

    def enqueue_accepted_event(self, event: AppendEvent) -> None:
        return None

    def enqueue_critical_event(self, event: AppendEvent) -> bool:
        return True

    def try_enqueue_event(self, event: AppendEvent, *, respect_high_watermark: bool = True) -> bool:
        return True


@contextmanager
def use_engine_stores(engine: TickEngine) -> Generator[None]:
    with (
        use_contained_metadata_store(engine._contained_meta_store),  # pyright: ignore[reportPrivateUsage]
        use_hazard_kinds_store(engine._hazard_kinds_store),  # pyright: ignore[reportPrivateUsage]
    ):
        yield


def make_null_persistence() -> PersistenceWorker:
    return cast(PersistenceWorker, NullPersistenceWorker())


def resolve_tutorial_map_name(tutorial_mode: int) -> str:
    return "tutorial2" if tutorial_mode == 2 else "tutorial1"


def resolve_tutorial_welcome_message(map_name: str) -> str:
    return TUTORIAL2_WELCOME_MESSAGE if map_name == "tutorial2" else TUTORIAL1_WELCOME_MESSAGE


def ensure_empty_tutorial_chunk(grid: ChunkGrid, coord: ChunkCoord, now_ms: int) -> None:
    if not grid.has_chunk(coord):
        grid.ensure_chunk(coord, mark_dirty=False)
    if not grid.has_biome_grid(coord):
        grid.set_chunk_biome_grid(coord, _EMPTY_TUTORIAL_BIOME_GRID)
    if not grid.has_biome_quads(coord):
        grid.set_chunk_biome_quads(coord, _EMPTY_TUTORIAL_BIOME_QUADS)
    grid.touch_chunk(coord, now_ms)


def _candidate_data7_dirs(data7_dir: Path | None) -> list[Path]:
    candidates: list[Path] = []
    if data7_dir is not None:
        candidates.append(data7_dir)
    if env_dir := os.environ.get("ONELIFE_DATA7_DIR", "").strip():
        candidates.append(Path(env_dir))
    parents = Path(__file__).resolve().parents
    if len(parents) > 5:
        candidates.append(parents[5] / "OneLifeData7")
    return candidates


def _parse_tutorial_map_file(path: Path) -> tuple[TutorialTileSpec, ...]:
    cache_key = (str(path), path.stat().st_mtime_ns)
    if (cached := _TUTORIAL_MAP_FILE_CACHE.get(cache_key)) is not None:
        return cached
    tiles: list[TutorialTileSpec] = []
    for raw_line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        parts = raw_line.split()
        if len(parts) < 5:
            continue
        x, y, biome, fid = int(parts[0]), int(parts[1]), max(0, int(parts[2])), int(parts[3])
        toks = [int(t) for t in parts[4].split(",") if t.strip()]
        tiles.append(TutorialTileSpec(x, y, biome, fid, toks[0] if toks else 0, tuple(toks[1:])))
    result = tuple(tiles)
    if len(_TUTORIAL_MAP_FILE_CACHE) >= 32:
        _TUTORIAL_MAP_FILE_CACHE.clear()
    _TUTORIAL_MAP_FILE_CACHE[cache_key] = result
    return result


def load_tutorial_map_tiles(
    bundle: ServerWorldBundle, map_name: str, data7_dir: Path | None = None
) -> tuple[TutorialTileSpec, ...]:
    """Load tutorial map tiles from compiled bundle or read-only `OneLifeData7/tutorialMaps`."""
    if bundled := bundle.tutorial_maps.get(map_name):
        return tuple(
            TutorialTileSpec(t.x, t.y, max(0, t.biome), t.floor_id, t.object_id, t.contained_ids)
            for t in bundled
        )
    for root in _candidate_data7_dirs(data7_dir):
        map_path = root / "tutorialMaps" / f"{map_name}.txt"
        if map_path.is_file():
            return _parse_tutorial_map_file(map_path)
    return ()


def extract_tutorial_step_tag(obj: ServerObjectDef | None) -> str:
    """Extract the `tutorial ...` step tag from `inline_tags` or `#`-delimited description."""
    if obj is None:
        return ""
    inline_tags: object = getattr(obj, "inline_tags", ())
    if isinstance(inline_tags, (tuple, list)):
        for raw_tag in cast(tuple[object, ...] | list[object], inline_tags):
            if isinstance(raw_tag, str) and (tag := raw_tag.strip()).lower().startswith(
                "tutorial "
            ):
                return tag
    if "#" in obj.raw_description:
        for seg in obj.raw_description.split("#")[1:]:
            if (tag := seg.strip()).lower().startswith("tutorial "):
                return tag
    return ""


def override_tutorial_fire_decay(cur_oid: int, new_target: int, *, is_tutorial: bool) -> int:
    """Prevent tutorial fires/coals/firebrands from extinguishing and softlocking progression."""
    if not is_tutorial:
        return new_target
    if cur_oid in (TUTORIAL_FIREBRAND_OID, TUTORIAL2_SLOW_FIRE_OID):
        return cur_oid
    if new_target == TUTORIAL_ASHES_OID and cur_oid in (
        TUTORIAL_FIRE_OID,
        TUTORIAL_NORMAL_COALS_OID,
        TUTORIAL_HOT_COALS_OID,
    ):
        return TUTORIAL_HOT_COALS_OID
    return new_target


def _pick_tutorial_eve_oid(bundle: ServerWorldBundle) -> int:
    for oid, obj in bundle.objects.items():
        if obj.is_person and not obj.male and not obj.person_no_spawn:
            return oid
    for oid, obj in bundle.objects.items():
        if obj.is_person:
            return oid
    return 19


def create_tutorial_engine(
    bundle: ServerWorldBundle,
    tutorial_mode: int = 1,
    data7_dir: Path | None = None,
    on_tutorial_completed: Callable[[str], None] | None = None,
    *,
    clock_fn: Callable[[], float] = time.time,
    transition_index: TransitionIndex | None = None,
    edible_canonical_ids: tuple[int, ...] | None = None,
) -> TickEngine:
    """Create a fully isolated, non-persisted TickEngine preloaded with a tutorial map."""
    from onelife_server.world.tick_engine import TickEngine

    map_name = resolve_tutorial_map_name(tutorial_mode)
    engine = TickEngine(
        world_bundle=bundle,
        persistence=None,
        chunk_idle_unload_ms=0,
        clock_fn=clock_fn,
        is_tutorial=True,
        tutorial_map=map_name,
        isolated_stores=True,
        on_tutorial_completed=on_tutorial_completed,
        transition_index=transition_index,
        edible_canonical_ids=edible_canonical_ids,
    )
    tiles = load_tutorial_map_tiles(bundle, map_name, data7_dir=data7_dir)
    if tiles:
        xs, ys = [s.x for s in tiles], [s.y for s in tiles]
        engine._tutorial_bounds = (min(xs), max(xs), min(ys), max(ys))  # pyright: ignore[reportPrivateUsage]
    now_ms = int(clock_fn() * 1000.0)
    by_chunk: dict[ChunkCoord, list[TutorialTileSpec]] = {}
    for spec in tiles:
        cc, _ = world_to_chunk(spec.x, spec.y)
        by_chunk.setdefault(cc, []).append(spec)

    with use_contained_metadata_store(engine._contained_meta_store):  # pyright: ignore[reportPrivateUsage]
        for cc, chunk_specs in by_chunk.items():
            engine.grid.ensure_chunk(cc, mark_dirty=False)
            bgrid = bytearray(CHUNK_SIZE * CHUNK_SIZE)
            for spec in chunk_specs:
                _, (lx, ly) = world_to_chunk(spec.x, spec.y)
                bgrid[ly * CHUNK_SIZE + lx] = max(0, min(255, spec.biome))
                if spec.object_id > 0 or spec.floor_id > 0:
                    st = TileState(spec.object_id, spec.contained_ids, floor_id=spec.floor_id)
                    engine.grid.set_tile(spec.x, spec.y, st, mark_dirty=False)
                if spec.object_id == FINAL_TUTORIAL_TORCH_UNLIT_OID:
                    engine._tutorial_torch_coords.add((spec.x, spec.y))  # pyright: ignore[reportPrivateUsage]
                if spec.object_id > 0 and (
                    tag := extract_tutorial_step_tag(bundle.objects.get(spec.object_id))
                ):
                    engine._tutorial_stone_coords[(spec.x, spec.y)] = tag  # pyright: ignore[reportPrivateUsage]
            raw_bgrid = bytes(bgrid)
            engine.grid.set_chunk_biome_grid(cc, raw_bgrid)
            engine.grid.set_chunk_biome_quads(cc, derive_biome_quads_from_grid(raw_bgrid))
            engine.grid.touch_chunk(cc, now_ms)
        if not engine.grid.has_chunk((0, 0)):
            ensure_empty_tutorial_chunk(engine.grid, (0, 0), now_ms)
    return engine


def clamp_tutorial_player_bounds(
    engine: TickEngine,
    broadcast: TickBroadcast | None = None,
    *,
    now_ms: int | None = None,
    per_session: dict[int, list[bytes]] | None = None,
) -> set[int]:
    """Clamp tutorial players inside `_tutorial_bounds`, mark dirty, and emit 3s-cooldown hint."""
    bounds = engine._tutorial_bounds  # pyright: ignore[reportPrivateUsage]
    if not engine.is_tutorial or bounds is None:
        return set()
    min_x, max_x, min_y, max_y = bounds
    ts_ms = now_ms if now_ms is not None else int(engine._clock_fn() * 1000.0)  # pyright: ignore[reportPrivateUsage]
    last_hints = engine._tutorial_bound_hint_ms  # pyright: ignore[reportPrivateUsage]
    target = (
        per_session
        if per_session is not None
        else (
            broadcast.per_session_packets
            if broadcast is not None
            else engine._pending_social_packets  # pyright: ignore[reportPrivateUsage]
        )
    )
    clamped: set[int] = set()
    for ent in engine.entities.all_entities():
        cx, cy = max(min_x, min(max_x, ent.x)), max(min_y, min(max_y, ent.y))
        if cx != ent.x or cy != ent.y:
            ent.x, ent.y = cx, cy
            clamped.add(ent.entity_id)
            sid = ent.session_id
            if sid > 0 and (
                (prev_ms := last_hints.get(sid)) is None
                or ts_ms - prev_ms >= TUTORIAL_BOUND_HINT_COOLDOWN_MS
            ):
                last_hints[sid] = ts_ms
                target.setdefault(sid, []).append(_TUTORIAL_BOUND_HINT_PKT)
    if clamped:
        engine._pending_dirty_eids.update(clamped)  # pyright: ignore[reportPrivateUsage]
    return clamped


def _find_nearest_tutorial_step_tag(
    engine: TickEngine, px: int, py: int, prev_tag: str = ""
) -> str:
    best_key: tuple[int, int, int, int] | None = None
    best_tag, prev_min_cheb = "", None

    def _consider(sx: int, sy: int, tag: str) -> None:
        nonlocal best_key, best_tag, prev_min_cheb
        cheb = max(abs(sx - px), abs(sy - py))
        if cheb > TUTORIAL_STONE_RADIUS:
            return
        if prev_tag and tag == prev_tag and (prev_min_cheb is None or cheb < prev_min_cheb):
            prev_min_cheb = cheb
        cand = (cheb, abs(sx - px) + abs(sy - py), sx, sy)
        if best_key is None or cand < best_key:
            best_key, best_tag = cand, tag

    if stones := engine._tutorial_stone_coords:  # pyright: ignore[reportPrivateUsage]
        for (sx, sy), tag in stones.items():
            _consider(sx, sy, tag)
    if best_key is None:
        wo = engine._world_bundle.objects  # pyright: ignore[reportPrivateUsage]
        for dy in range(-TUTORIAL_STONE_RADIUS, TUTORIAL_STONE_RADIUS + 1):
            for dx in range(-TUTORIAL_STONE_RADIUS, TUTORIAL_STONE_RADIUS + 1):
                sx, sy = px + dx, py + dy
                oid = engine.grid.get_tile(sx, sy).object_id
                if oid > 0 and (tag := extract_tutorial_step_tag(wo.get(oid))):
                    _consider(sx, sy, tag)
    if best_key is None:
        return ""
    if (
        prev_tag
        and best_tag != prev_tag
        and prev_min_cheb is not None
        and best_key[0] + 1 > prev_min_cheb
    ):
        return prev_tag
    return best_tag


def spawn_tutorial_player(
    engine: TickEngine,
    session_id: int,
    identifier: str,
    *,
    role: RoleLevel = RoleLevel.PLAYER,
    soul_id: str | None = None,
    account_email: str = "",
) -> tuple[PlayerEntity, list[ChunkDeltaBatch]]:
    """Spawn a tutorial player at `(0, 0)` as an adult Eve without touching main lineage/DB."""
    now_ms = int(engine._clock_fn() * 1000.0)  # pyright: ignore[reportPrivateUsage]
    if engine._last_tick_ms is not None and now_ms < engine._last_tick_ms:  # pyright: ignore[reportPrivateUsage]
        now_ms = engine._last_tick_ms  # pyright: ignore[reportPrivateUsage]
    next_eid = engine.entities.peek_next_id()
    safe_name = identifier.strip() or f"TUTORIAL_{next_eid}"
    if "@" in safe_name:
        safe_name = f"TUTORIAL_{next_eid}"
    eve_oid = _pick_tutorial_eve_oid(engine._world_bundle)  # pyright: ignore[reportPrivateUsage]
    ent = engine.entities.spawn_player(
        session_id,
        safe_name,
        x=0,
        y=0,
        object_id=eve_oid,
        age=14.0,
        food=18,
        max_food=18,
        is_eve=True,
        mother_entity_id=None,
        mother_name="",
        lineage_eve_id=next_eid,
        ancestor_ids=(),
        role=role,
        soul_id=soul_id,
        account_email=account_email,
    )
    ent.home_x, ent.home_y, ent.has_home = 0, 0, True
    ent.hazard_immune_until_ms = now_ms + 3_600_000
    ready_aoi = engine._prepare_login_aoi(0, 0, now_ms)  # pyright: ignore[reportPrivateUsage]
    ent.aoi_chunks = ready_aoi
    engine._pending_dirty_eids.add(ent.entity_id)  # pyright: ignore[reportPrivateUsage]

    init_tag = _find_nearest_tutorial_step_tag(engine, ent.x, ent.y)
    engine._tutorial_last_step_by_sid[session_id] = init_tag  # pyright: ignore[reportPrivateUsage]
    init_upd = TutorialStateUpdate(
        active=True,
        map_name=engine.tutorial_map,
        step_tag=init_tag,
        completed=engine.tutorial_completed,
        message=resolve_tutorial_welcome_message(engine.tutorial_map),
    )
    engine._pending_social_packets.setdefault(session_id, []).append(  # pyright: ignore[reportPrivateUsage]
        msgspec.msgpack.encode(init_upd)
    )
    return ent, [engine.grid.build_chunk_delta_batch(c) for c in sorted(ready_aoi)]


def _has_lit_final_torch(
    engine: TickEngine,
    changed_tiles_by_chunk: Mapping[ChunkCoord, list[TileDelta]] | None,
) -> bool:
    if changed_tiles_by_chunk:
        for deltas in changed_tiles_by_chunk.values():
            for td in deltas:
                if td.object_id == FINAL_TUTORIAL_TORCH_LIT_OID:
                    return True
    return any(
        engine.grid.get_tile(tx, ty).object_id == FINAL_TUTORIAL_TORCH_LIT_OID
        for tx, ty in engine._tutorial_torch_coords  # pyright: ignore[reportPrivateUsage]
    )


def step_tutorial_progress(
    engine: TickEngine,
    broadcast: TickBroadcast,
    changed_tiles_by_chunk: Mapping[ChunkCoord, list[TileDelta]] | None = None,
) -> None:
    """Push `TutorialStateUpdate` on Tutorial Stone proximity changes or final torch lighting."""
    if not engine.is_tutorial or engine._tutorial_completed:  # pyright: ignore[reportPrivateUsage]
        return
    if _has_lit_final_torch(engine, changed_tiles_by_chunk):
        engine._tutorial_completed = True  # pyright: ignore[reportPrivateUsage]
        done_pkt = msgspec.msgpack.encode(
            TutorialStateUpdate(
                active=True,
                map_name=engine.tutorial_map,
                step_tag="tutorial 21 done",
                completed=True,
                message=TUTORIAL_COMPLETE_MESSAGE,
            )
        )
        cb, notified = engine._on_tutorial_completed, False  # pyright: ignore[reportPrivateUsage]
        for ent in engine.entities.all_entities():
            if ent.session_id > 0:
                broadcast.per_session_packets.setdefault(ent.session_id, []).append(done_pkt)
                engine._tutorial_last_step_by_sid[ent.session_id] = "tutorial 21 done"  # pyright: ignore[reportPrivateUsage]
            if cb is not None and not notified:
                cb(ent.account_email or ent.soul_id or "")
                notified = True
        return

    for ent in engine.entities.all_entities():
        sid = ent.session_id
        if sid <= 0:
            continue
        prev = engine._tutorial_last_step_by_sid.get(sid, "")  # pyright: ignore[reportPrivateUsage]
        tag = _find_nearest_tutorial_step_tag(engine, ent.x, ent.y, prev_tag=prev)
        if tag and tag != prev:
            engine._tutorial_last_step_by_sid[sid] = tag  # pyright: ignore[reportPrivateUsage]
            upd = TutorialStateUpdate(
                active=True,
                map_name=engine.tutorial_map,
                step_tag=tag,
                completed=engine.tutorial_completed,
            )
            broadcast.per_session_packets.setdefault(sid, []).append(msgspec.msgpack.encode(upd))
