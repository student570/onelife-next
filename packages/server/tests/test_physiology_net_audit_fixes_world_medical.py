"""Unit tests for server audit fixes items 01-09 (world, medical, indoors, drops)."""

from __future__ import annotations

from pathlib import Path

from onelife_schema import (
    TileAction,
)
from onelife_server.world.advanced_ops import (
    is_healing_item,
)
from onelife_server.world.chunk_grid import ChunkGrid, TileState
from onelife_server.world.indoors_ops import compute_indoors_status
from onelife_server.world.lifecycle_ops import drop_player_belongings

from packages.server.tests.test_physiology_net_audit_fixes_helpers import (
    bundle as _bundle,
)
from packages.server.tests.test_physiology_net_audit_fixes_helpers import (
    make_engine as _make_engine,
)
from packages.server.tests.test_physiology_net_audit_fixes_helpers import (
    obj as _obj,
)
from packages.server.tests.test_physiology_net_audit_fixes_helpers import (
    rule as _rule,
)


def test_item01_seed_chunk_auto_decays_writes_eta_to_tile(tmp_path: Path) -> None:
    auto_rule = _rule(-1, 500, 0, 501, auto_decay_seconds=1)
    back_rule = _rule(-1, 501, 0, 500, auto_decay_seconds=2)
    eng, worker, clk = _make_engine(tmp_path, transitions=[auto_rule, back_rule])
    try:
        eng.grid.set_tile(2, 2, TileState(object_id=500, decay_eta_ms=0))
        eng._seed_chunk_auto_decays((0, 0), now_ms=int(clk.t * 1000))  # pyright: ignore[reportPrivateUsage]

        tile = eng.grid.get_tile(2, 2)
        assert tile.decay_eta_ms > int(clk.t * 1000)
        assert tile.decay_eta_ms <= int(clk.t * 1000) + 1_000

        clk.advance(1.5)
        eng.step_once()
        tile_after = eng.grid.get_tile(2, 2)
        assert tile_after.object_id == 501
    finally:
        worker.shutdown_and_flush()


def test_item02_evict_cold_chunks_protects_active_animal_motion(tmp_path: Path) -> None:
    move_rule = _rule(-1, 501, 0, 501, auto_decay_seconds=1, move=1, desired_move_dist=3)
    eng, worker, clk = _make_engine(tmp_path, transitions=[move_rule])
    try:
        eng.grid.set_tile(320, 320, TileState(object_id=501, decay_eta_ms=0))
        eng._animal_motion.start_motion(  # pyright: ignore[reportPrivateUsage]
            x=320,
            y=320,
            object_id=501,
            path=[(321, 320), (322, 320)],
            now_ms=int(clk.t * 1000),
            time_stretch=1.0,
            ephemeral=False,
            grid=eng.grid,
            timing_wheel=eng.timing_wheel,
            transition_index=eng._transition_index,  # pyright: ignore[reportPrivateUsage]
            world_bundle=eng._world_bundle,  # pyright: ignore[reportPrivateUsage]
            epoch_seconds=3600,
            changed_tiles_by_chunk={},
            decay_events=[],
        )
        assert eng._animal_motion.active_count() > 0  # pyright: ignore[reportPrivateUsage]
        eng.grid.clear_dirty([(10, 10)])
        eng.grid.touch_chunk((10, 10), now_ms=1)

        far_future_ms = 1_000_000
        eng._evict_cold_chunks(now_ms=far_future_ms)  # pyright: ignore[reportPrivateUsage]
        assert eng.grid.has_chunk((10, 10))

        eng._animal_motion.cancel_chunk((10, 10))  # pyright: ignore[reportPrivateUsage]
        eng._evict_cold_chunks(now_ms=far_future_ms)  # pyright: ignore[reportPrivateUsage]
        assert not eng.grid.has_chunk((10, 10))
    finally:
        worker.shutdown_and_flush()


def test_item03_player_clothing_contained_fields_and_lossless_drop(tmp_path: Path) -> None:
    eng, worker, clk = _make_engine(tmp_path)
    try:
        ent, _ = eng.spawn_player_session(1, "a1")
        ent.clothing_slots["b"] = 201
        ent.clothing_contained["b"] = [33, 40]
        ent.clothing_contained_etas_ms["b"] = [0, 0]

        drop_player_belongings(
            ent,
            grid=eng.grid,
            timing_wheel=eng.timing_wheel,
            transition_index=eng._transition_index,  # pyright: ignore[reportPrivateUsage]
            epoch_seconds=3600,
            now_ms=int(clk.t * 1000),
            changed_tiles_by_chunk={},
            world_objects=eng._world_bundle.objects,  # pyright: ignore[reportPrivateUsage]
        )

        assert ent.clothing_slots == {}
        assert ent.clothing_contained == {}
        assert ent.clothing_contained_etas_ms == {}

        found_objs: list[int] = []
        for dy in range(-5, 6):
            for dx in range(-5, 6):
                t = eng.grid.get_tile(ent.x + dx, ent.y + dy)
                if t.object_id in (201, 33, 40):
                    found_objs.append(t.object_id)
                    found_objs.extend(t.contained_ids)
        assert 201 in found_objs
        assert 33 in found_objs
        assert 40 in found_objs
    finally:
        worker.shutdown_and_flush()


def test_item04_is_healing_item_accepts_medical_and_rejects_false_positives() -> None:
    b = _bundle()
    assert is_healing_item(b.objects[1378]) is True
    assert is_healing_item(b.objects[1389]) is True
    assert is_healing_item(b.objects[1390]) is True

    for bad_oid in (96, 191, 58, 3248, 33, 40, 100):
        assert is_healing_item(b.objects[bad_oid]) is False

    assert is_healing_item(_obj(1379, "Soiled Wool Pad")) is False
    assert is_healing_item(_obj(1387, "Dirty Bandage")) is False
    assert is_healing_item(_obj(1388, "Needle and Thread")) is False


def test_item05_tile_action_bandage_heals_self_and_adjacent_teammate(tmp_path: Path) -> None:
    eng, worker, clk = _make_engine(tmp_path)
    try:
        healer, _ = eng.spawn_player_session(1, "a1")
        patient, _ = eng.spawn_player_session(2, "a2")
        patient.x = healer.x + 1
        patient.y = healer.y
        now_ms = int(clk.t * 1000)

        # Heal adjacent bleeding teammate via TileAction(action="use")
        patient.bleeding_until_ms = now_ms + 30_000
        patient.bleed_lethal_at_ms = now_ms + 30_000
        healer.held_object_id = 1378
        eng.enqueue_command(1, TileAction(seq=1, action="use", x=patient.x, y=patient.y))
        clk.advance(0.1)
        eng.step_once()

        assert patient.bleeding_until_ms == 0
        assert patient.bleed_lethal_at_ms == 0
        assert healer.held_object_id == 0

        # Heal self via TileAction(action="interact") on own tile
        now_ms = int(clk.t * 1000)
        healer.bleeding_until_ms = now_ms + 30_000
        healer.bleed_lethal_at_ms = now_ms + 30_000
        healer.held_object_id = 1389
        eng.enqueue_command(1, TileAction(seq=2, action="interact", x=healer.x, y=healer.y))
        clk.advance(0.1)
        eng.step_once()

        assert healer.bleeding_until_ms == 0
        assert healer.bleed_lethal_at_ms == 0
        assert healer.held_object_id == 0
    finally:
        worker.shutdown_and_flush()


def test_item06_mosquito_applies_non_lethal_yellow_fever_not_bleed(tmp_path: Path) -> None:
    eng, worker, clk = _make_engine(tmp_path)
    try:
        ent, _ = eng.spawn_player_session(1, "a1")
        ent.food = 18
        ent.hazard_immune_until_ms = 0
        eng.grid.set_tile(ent.x, ent.y, TileState(object_id=2156))

        for _ in range(12):
            clk.advance(0.05)
            eng.step_once()
        assert ent.fever_until_ms > int(clk.t * 1000)
        assert ent.fever_object_id == 2155
        assert ent.bleeding_until_ms == 0
        assert ent.bleed_lethal_at_ms == 0
        assert eng.entities.get_by_session(1) is ent

        # Remove mosquito and advance past 35s fever duration -> recovers alive
        eng.grid.set_tile(ent.x, ent.y, TileState(object_id=0))
        ent.food = 18
        clk.advance(36.0)
        eng.step_once()
        assert eng.entities.get_by_session(1) is ent
        assert ent.fever_until_ms == 0

        # Compare with Wolf (400): causes lethal bleeding
        eng.grid.set_tile(ent.x + 1, ent.y, TileState(object_id=400))
        for _ in range(12):
            clk.advance(0.05)
            eng.step_once()
        assert ent.bleeding_until_ms > 0
        assert ent.bleed_lethal_at_ms > 0
    finally:
        worker.shutdown_and_flush()


def test_item07_fresh_grave_epitaph_written_and_readable(tmp_path: Path) -> None:
    eng, worker, clk = _make_engine(tmp_path)
    try:
        ent, _ = eng.spawn_player_session(1, "a1")
        ent.character_name = "Alice Smith"
        ent.age = 59.9999
        gx, gy = ent.x, ent.y

        # Advance 10s so age exceeds 60 -> old-age death places Fresh Grave (87)
        clk.advance(10.0)
        eng.step_once()
        assert eng.entities.get_by_session(1) is None

        tile = eng.grid.get_tile(gx, gy)
        assert tile.object_id == 87
        assert tile.metadata_id > 0

        epitaph = eng._advanced.read_metadata(eng.grid, gx, gy)  # pyright: ignore[reportPrivateUsage]
        assert epitaph is not None
        assert "ALICE SMITH" in epitaph.upper()
    finally:
        worker.shutdown_and_flush()


def test_item08_indoors_without_floor_and_wide_room() -> None:
    b = _bundle()
    grid = ChunkGrid()

    # 9x9 enclosed room (x in 0..8, y in 0..8) with walls & 1 door, NO floors
    for x in range(0, 9):
        grid.set_tile(x, 0, TileState(object_id=100))
        grid.set_tile(x, 8, TileState(object_id=100))
    for y in range(0, 9):
        grid.set_tile(0, y, TileState(object_id=100))
        grid.set_tile(8, y, TileState(object_id=100))
    grid.set_tile(4, 0, TileState(object_id=101))

    is_in, r_val = compute_indoors_status(grid, b.objects, 4, 4)
    assert is_in is True
    assert r_val > 0.0

    # Open a gap -> no longer indoors
    grid.set_tile(4, 8, TileState(object_id=0))
    is_in_open, r_val_open = compute_indoors_status(grid, b.objects, 4, 4)
    assert is_in_open is False
    assert r_val_open == 0.0


def test_item09_drop_belongings_expanded_radius_and_wide_blocker_filter(tmp_path: Path) -> None:
    eng, worker, clk = _make_engine(tmp_path)
    try:
        ent, _ = eng.spawn_player_session(1, "a1")
        ent.held_object_id = 33

        # Block entire 5x5 around player
        for dy in range(-2, 3):
            for dx in range(-2, 3):
                eng.grid.set_tile(ent.x + dx, ent.y + dy, TileState(object_id=100))

        # Place wide blocker (left/right_blocking_radius=1) at (ent.x + 3, ent.y)
        eng.grid.set_tile(ent.x + 3, ent.y, TileState(object_id=102))

        drop_player_belongings(
            ent,
            grid=eng.grid,
            timing_wheel=eng.timing_wheel,
            transition_index=eng._transition_index,  # pyright: ignore[reportPrivateUsage]
            epoch_seconds=3600,
            now_ms=int(clk.t * 1000),
            changed_tiles_by_chunk={},
            world_objects=eng._world_bundle.objects,  # pyright: ignore[reportPrivateUsage]
        )

        assert ent.held_object_id == 0
        # Must NOT land on wide-blocked tile (ent.x + 4, ent.y)
        assert eng.grid.get_tile(ent.x + 4, ent.y).object_id != 33

        found_at: tuple[int, int] | None = None
        for dy in range(-8, 9):
            for dx in range(-8, 9):
                t = eng.grid.get_tile(ent.x + dx, ent.y + dy)
                if t.object_id == 33:
                    found_at = (ent.x + dx, ent.y + dy)
                    break
            if found_at is not None:
                break
        assert found_at is not None
        assert max(abs(found_at[0] - ent.x), abs(found_at[1] - ent.y)) >= 3
    finally:
        worker.shutdown_and_flush()
