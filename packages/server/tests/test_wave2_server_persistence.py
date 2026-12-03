"""Wave 2 regression tests: grace-period death, timing rebuild, delta applier, SQLite & R2."""

from __future__ import annotations

import datetime as dt
import io
import random
import sqlite3
import threading
import urllib.error
from pathlib import Path
from typing import cast

import msgspec
import pytest
from onelife_schema import (
    SERVER_WORLD_SCHEMA_VERSION,
    EntityDeltaBatch,
    ServerMsg,
    ServerObjectDef,
    ServerWorldBundle,
)
from onelife_server.core.step_kernel import AuditEventDelta, StepDeltas, TileChangedDelta
from onelife_server.core.transition_engine import build_transition_index
from onelife_server.persistence.r2_backup import (
    R2BackupClient,
    R2Config,
    R2ObjectInfo,
    run_r2_backup,
)
from onelife_server.persistence.sqlite_writer import PersistenceWorker, PropertyClaimRow
from onelife_server.world.animal_motion import AnimalMotionManager
from onelife_server.world.chunk_grid import ChunkGrid, TileState
from onelife_server.world.delta_applier import apply_step_deltas
from onelife_server.world.entities import EntityTable
from onelife_server.world.property_ops import SOLID_FENCE_IDS, PropertyManager
from onelife_server.world.tick_engine import TickEngine
from onelife_server.world.timing_wheel import DecayTimingWheel


def _obj(
    oid: int,
    name: str,
    *,
    permanent: bool = False,
    food_value: int = 0,
) -> ServerObjectDef:
    return ServerObjectDef(
        id=oid,
        raw_description=name,
        base_name=name,
        biomes=(0,),
        permanent=permanent,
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
        food_value=food_value,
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


def _bundle(objects: dict[int, ServerObjectDef]) -> ServerWorldBundle:
    return ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=1,
        source_commit="test",
        objects=objects,
        transitions=(),
        categories={},
        ground_heat={0: 0.0},
    )


# P1-3: Disconnected grace-period player (session_id == 0) death full cleanup


def test_p1_3_disconnected_grace_player_death_cleans_up_all_state(tmp_path: Path) -> None:
    objs = {
        31: _obj(31, "Wild Gooseberry", food_value=4),
        87: _obj(87, "Fresh Grave", permanent=True),
    }
    bundle = _bundle(objs)
    now_sec = 1_000.0
    worker = PersistenceWorker(tmp_path / "p1_3.sqlite")
    worker.start()
    try:
        engine = TickEngine(
            world_bundle=bundle,
            persistence=worker,
            clock_fn=lambda: now_sec,
            reconnect_grace_ms=60_000,
        )
        ent, _ = engine.spawn_player_session(
            10, "GracePlayer", soul_id="grace_soul", account_email="grace@test.local"
        )
        obs, _ = engine.spawn_player_session(
            11, "Observer", soul_id="obs_soul", account_email="obs@test.local"
        )
        obs.x, obs.y = ent.x + 1, ent.y
        obs.aoi_chunks = set(ent.aoi_chunks)
        eid = ent.entity_id
        # Step once so Observer receives GracePlayer into its known entities
        engine.step_once()

        # Detach into reconnect grace period (session_id becomes 0)
        engine.handle_player_disconnect(10)
        assert ent.session_id == 0
        assert engine.entities.get_by_entity_id(eid) is not None

        # Force death by old age on next tick
        ent.age = 60.0
        now_sec += 1.0
        broadcast = engine.step_once()

        assert engine.entities.get_by_entity_id(eid) is None
        assert 0 not in broadcast.per_session_packets
        assert 0 not in broadcast.disconnect_session_ids
        assert not ent.aoi_chunks

        # Observer must receive EntityDeltaBatch removing the dead grace entity exactly once
        removed_seen: list[int] = []
        for raw in broadcast.per_session_packets.get(11, ()):
            msg = msgspec.msgpack.decode(raw, type=ServerMsg)
            if isinstance(msg, EntityDeltaBatch):
                removed_seen.extend(msg.removed_ids)
        assert removed_seen.count(eid) == 1
    finally:
        worker.shutdown_and_flush()


# P2-6: sqlite_writer shutdown_and_flush _dirty_lock TOCTOU guard


def test_p2_6_sqlite_writer_rejects_dirty_writes_after_stop_requested(tmp_path: Path) -> None:
    worker = PersistenceWorker(tmp_path / "p2_6.sqlite")
    worker.start()
    try:
        # Simulate the TOCTOU window: _health is still HEALTHY, but _stop_requested is True
        with worker._dirty_lock, worker._append_lock:  # type: ignore[reportPrivateUsage]
            worker._stop_requested = True  # type: ignore[reportPrivateUsage]

        with pytest.raises(RuntimeError, match="stopping"):
            worker.enqueue_chunk_snapshot((0, 0), b"snap")
        with pytest.raises(RuntimeError, match="stopping"):
            worker.enqueue_metadata_text(1, "hello")
        with pytest.raises(RuntimeError, match="stopping"):
            worker.enqueue_world_meta("k", "v")
        with pytest.raises(RuntimeError, match="stopping"):
            worker.enqueue_curse_change("t", "g", True)
        with pytest.raises(RuntimeError, match="stopping"):
            worker.enqueue_property_claim(PropertyClaimRow(0, 0, "a", 1, 1))
        with pytest.raises(RuntimeError, match="stopping"):
            worker.enqueue_property_claim_delete(0, 0)
    finally:
        stats = worker.shutdown_and_flush()
        assert stats.remaining_dirty_chunks == 0


def test_p2_6_sqlite_writer_concurrent_enqueue_during_shutdown(tmp_path: Path) -> None:
    db_path = tmp_path / "p2_6_race.sqlite"
    worker = PersistenceWorker(db_path)
    worker.start()
    accepted: set[tuple[int, int]] = set()
    lock = threading.Lock()
    stop_writers = threading.Event()

    def _writer_fn(tid: int) -> None:
        i = 0
        while not stop_writers.is_set() and i < 200:
            coord = (tid, i)
            try:
                worker.enqueue_chunk_snapshot(coord, f"p-{tid}-{i}".encode())
                with lock:
                    accepted.add(coord)
            except RuntimeError:
                break
            i += 1

    threads = [threading.Thread(target=_writer_fn, args=(t,)) for t in range(4)]
    for t in threads:
        t.start()
    stats = worker.shutdown_and_flush()
    stop_writers.set()
    for t in threads:
        t.join(timeout=5.0)

    assert stats.remaining_dirty_chunks == 0
    conn = sqlite3.connect(db_path)
    try:
        persisted = {(int(r[0]), int(r[1])) for r in conn.execute("SELECT cx, cy FROM chunks")}
    finally:
        conn.close()
    assert accepted.issubset(persisted)


# P2-9: delta_applier early-continue notifies property_manager & collects motion_events


def test_p2_9_delta_applier_motion_branch_notifies_property_and_collects_events() -> None:
    fence_id = next(iter(SOLID_FENCE_IDS))
    wolf_id = 700
    objs = {
        fence_id: _obj(fence_id, "Property Fence", permanent=True),
        wolf_id: _obj(wolf_id, "Wolf"),
    }
    bundle = _bundle(objs)
    t_index = build_transition_index(())
    grid = ChunkGrid()
    wheel = DecayTimingWheel()
    entities = EntityTable()
    owner = entities.spawn_player(
        1, "Owner", x=5, y=5, age=20.0, soul_id="s1", account_email="o@test.local"
    )
    pm = PropertyManager()
    motion = AnimalMotionManager()

    # Put an owned fence at (0, 0) and claim it
    grid.set_tile(0, 0, TileState(object_id=fence_id))
    pm.claim_tile(0, 0, owner, object_id=fence_id, world_objects=objs, now_ms=100)
    assert pm.claim_count() == 1

    # Delta transforms (0, 0) into moving wolf_id with move_mode=1
    deltas = StepDeltas(
        moves=(),
        tile_changes=(
            TileChangedDelta(
                x=0,
                y=0,
                new_object_id=wolf_id,
                move_mode=1,
                desired_move_dist=2,
                actor_entity_id=owner.entity_id,
            ),
        ),
        held_changes=(),
        food_changes=(),
        clothing_changes=(),
        mount_changes=(),
        audit_events=(),
    )
    audit_out: list[AuditEventDelta] = []
    apply_step_deltas(
        deltas=deltas,
        entities=entities,
        grid=grid,
        timing_wheel=wheel,
        transition_index=t_index,
        world_bundle=bundle,
        rng_seed=42,
        epoch_seconds=3600,
        now_ms=1_000,
        changed_tiles_by_chunk={},
        tick_rng=random.Random(42),  # noqa: S311
        animal_motion=motion,
        property_manager=pm,
        audit_events_out=audit_out,
    )
    # Property claim at (0, 0) must have been removed via on_tile_changed
    assert pm.claim_count() == 0
    # Wolf must have stepped off (0, 0) without spamming animal_step audit events
    assert grid.get_tile(0, 0).object_id == 0
    assert not any(ev.event_type == "animal_step" for ev in audit_out)


# P2-10: r2_backup prune filename sort, keep_latest upfront validation, HTTPError close


class _ClosableHTTPError(urllib.error.HTTPError):
    def __init__(self, url: str, code: int, msg: str) -> None:
        super().__init__(url, code, msg, cast("object", None), io.BytesIO(b"err"))  # type: ignore[arg-type]
        self.closed_count = 0

    def close(self) -> None:
        self.closed_count += 1
        super().close()


def test_p2_10_r2_backup_prune_sorts_by_filename_and_validates_keep_latest(tmp_path: Path) -> None:
    cfg = R2Config(
        endpoint_url="https://example.r2.cloudflarestorage.com",
        bucket="test-bucket",
        access_key_id="AKIA",
        secret_access_key="dummy-test-key",  # noqa: S106
        prefix="backups/",
    )
    client = R2BackupClient(cfg)

    # 1. prune_backups sorts by filename timestamp, not full key path
    listed = [
        R2ObjectInfo(
            key="backups/a_old/world_20260103T000000Z.sqlite.gz", size=10, last_modified=""
        ),
        R2ObjectInfo(
            key="backups/z_new/world_20260101T000000Z.sqlite.gz", size=10, last_modified=""
        ),
        R2ObjectInfo(
            key="backups/m_mid/world_20260102T000000Z.sqlite.gz", size=10, last_modified=""
        ),
    ]
    deleted_keys: list[str] = []
    client.list_objects = lambda _prefix=None: list(listed)  # type: ignore[method-assign]
    client.delete_object = lambda key: deleted_keys.append(key)  # type: ignore[method-assign]

    pruned = client.prune_backups(keep_latest=1)
    # Newest filename is 20260103 (under a_old/), so 20260102 and 20260101 must be pruned
    assert pruned == [
        "backups/m_mid/world_20260102T000000Z.sqlite.gz",
        "backups/z_new/world_20260101T000000Z.sqlite.gz",
    ]

    # 2. run_r2_backup validates keep_latest < 1 BEFORE snapshot or upload
    put_called = False

    def _fail_put(*_args: object, **_kwargs: object) -> None:
        nonlocal put_called
        put_called = True

    client.put_file = _fail_put  # type: ignore[method-assign]
    status_path = tmp_path / "status.json"
    with pytest.raises(ValueError, match="keep_latest"):
        run_r2_backup(
            db_path=tmp_path / "nonexistent.sqlite",
            client=client,
            status_path=status_path,
            keep_latest=0,
            now_utc=dt.datetime(2026, 1, 5, tzinfo=dt.UTC),
        )
    assert put_called is False
    assert not status_path.exists()


def test_p2_10_r2_backup_closes_http_error_on_non_retryable_failure(tmp_path: Path) -> None:
    cfg = R2Config(
        endpoint_url="https://example.r2.cloudflarestorage.com",
        bucket="test-bucket",
        access_key_id="AKIA",
        secret_access_key="dummy-test-key",  # noqa: S106
        prefix="backups/",
    )
    client = R2BackupClient(cfg)

    err_send = _ClosableHTTPError("https://example.r2.cloudflarestorage.com/b/k", 403, "Forbidden")

    class _FailOpener:
        def __init__(self, exc: _ClosableHTTPError) -> None:
            self._exc = exc

        def open(self, _req: object, timeout: float = 10.0) -> object:
            del timeout
            raise self._exc

    client._opener = _FailOpener(err_send)  # type: ignore[assignment,reportPrivateUsage]
    with pytest.raises(urllib.error.HTTPError):
        client.delete_object("backups/world_20260101T000000Z.sqlite.gz")
    assert err_send.closed_count >= 1

    err_put = _ClosableHTTPError("https://example.r2.cloudflarestorage.com/b/k", 403, "Forbidden")
    client._opener = _FailOpener(err_put)  # type: ignore[assignment,reportPrivateUsage]
    sample_file = tmp_path / "sample.bin"
    sample_file.write_bytes(b"hello")
    with pytest.raises(urllib.error.HTTPError):
        client.put_file("backups/sample.bin", sample_file)
    assert err_put.closed_count >= 1
