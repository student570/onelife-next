"""Subprocess-isolated Asset Loading Benchmark for Phase 1.5 Engineering Gate.

Each of the 4 scenarios runs in a fresh Python child process to prevent memory/cache
cross-talk and accurately measure Artifact size, Decode time, Peak RSS, and integrity.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import msgspec
from onelife_schema import (
    ANIM_TRACK_FIELD_ORDER,
    ANIM_TRACK_SCHEMA_VERSION,
    CLIENT_ANIMATIONS_SCHEMA_VERSION,
    CLIENT_CATALOG_SCHEMA_VERSION,
    SERVER_WORLD_SCHEMA_VERSION,
    ClientAnimationsBundle,
    ClientBaseObjectDef,
    ClientCatalogBundle,
    ClientDummyOverride,
    InheritanceCycleError,
    ObjectTags,
    SchemaVersionError,
    ServerWorldBundle,
    decode_client_animations,
    decode_client_catalog,
    decode_server_world,
    resolve_all_client_objects,
    resolve_client_object,
    unpack_animation_track,
)
from onelife_schema.assets import I18nBundle

_SCENARIO_TIMEOUT_SEC = 120


def _peak_rss_mb() -> float:
    """Return Peak RSS in MiB across Linux, macOS, and Windows."""
    status_path = Path("/proc/self/status")
    if status_path.is_file():
        for line in status_path.read_text(encoding="utf-8").splitlines():
            if line.startswith("VmHWM:"):
                kb = int(line.split()[1])
                return round(kb / 1024.0, 2)
    if sys.platform == "win32":
        return 0.0
    import resource

    ru = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    if sys.platform == "darwin":
        return round(ru / (1024.0 * 1024.0), 2)
    return round(ru / 1024.0, 2)


def _resolve_data_version(bundle_dir: Path, explicit: int | None) -> int:
    if explicit is not None:
        return explicit
    manifest_path = bundle_dir / "manifest.json"
    if manifest_path.is_file():
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
        if "data_version" in payload:
            return int(payload["data_version"])
    return 441


def _run_scenario_1(bundle_dir: Path, data_version: int) -> dict[str, object]:
    p = bundle_dir / "server_world.msgpack"
    raw = p.read_bytes()
    t0 = time.perf_counter()
    world = decode_server_world(raw, expected_data_version=data_version)
    decode_ms = (time.perf_counter() - t0) * 1000.0

    # Referential & transition index integrity
    for tr in world.transitions:
        for ref in (tr.actor, tr.target, tr.new_actor, tr.new_target):
            if ref > 0 and ref not in world.objects and ref not in world.categories:
                raise AssertionError(f"Broken transition ref {ref}")
    index: dict[tuple[int, int, bool, bool], int] = {}
    for i, tr in enumerate(world.transitions):
        key = (tr.actor, tr.target, tr.last_use_actor, tr.last_use_target)
        index[key] = i

    return {
        "scenario": "1. Server load server_world.msgpack",
        "artifact_bytes": p.stat().st_size,
        "decode_ms": round(decode_ms, 2),
        "peak_rss_mb": _peak_rss_mb(),
        "object_count": len(world.objects),
        "transition_count": len(world.transitions),
        "transition_index_keys": len(index),
        "animation_count": 0,
        "status": "PASS",
    }


def _run_scenario_2(bundle_dir: Path, data_version: int) -> dict[str, object]:
    cat_path = bundle_dir / "client_catalog.msgpack"
    anim_path = bundle_dir / "client_animations.msgpack"
    cat_raw = cat_path.read_bytes()
    anim_raw = anim_path.read_bytes()

    t0 = time.perf_counter()
    catalog = decode_client_catalog(cat_raw, expected_data_version=data_version)
    anims = decode_client_animations(anim_raw, expected_data_version=data_version)
    decode_ms = (time.perf_counter() - t0) * 1000.0

    # Verify visual & animation frame integrity
    for base in catalog.base_objects.values():
        for lay in base.layers:
            if lay.sprite_id not in catalog.sprites:
                raise AssertionError(f"Missing sprite {lay.sprite_id} in client catalog")

    total_frames = 0
    for anim in anims.animations:
        if anim.object_id not in catalog.base_objects:
            raise AssertionError(f"Animation missing base object {anim.object_id}")
        for tr in anim.sprite_tracks:
            _ = unpack_animation_track(tr)
            total_frames += 1
        for tr in anim.slot_tracks:
            _ = unpack_animation_track(tr)
            total_frames += 1

    return {
        "scenario": "2. Client load client_catalog + client_animations",
        "artifact_bytes": cat_path.stat().st_size + anim_path.stat().st_size,
        "decode_ms": round(decode_ms, 2),
        "peak_rss_mb": _peak_rss_mb(),
        "object_count": len(catalog.base_objects) + len(catalog.dummy_overrides),
        "transition_count": 0,
        "animation_count": len(anims.animations),
        "animation_tracks_unpacked": total_frames,
        "status": "PASS",
    }


def _run_scenario_3(bundle_dir: Path, data_version: int) -> dict[str, object]:
    cat_path = bundle_dir / "client_catalog.msgpack"
    t0 = time.perf_counter()
    catalog = decode_client_catalog(cat_path.read_bytes(), expected_data_version=data_version)
    resolved = resolve_all_client_objects(catalog.base_objects, catalog.dummy_overrides)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    # Inject inheritance cycle and assert deterministic rejection
    cycle_ov = {
        990001: ClientDummyOverride(990001, 990002, "variable", 0, "C1", "C1"),
        990002: ClientDummyOverride(990002, 990001, "variable", 1, "C2", "C2"),
    }
    cycle_rejected = False
    try:
        resolve_client_object(990001, catalog.base_objects, cycle_ov)
    except InheritanceCycleError:
        cycle_rejected = True

    if not cycle_rejected:
        raise AssertionError("Cycle detector failed to raise InheritanceCycleError")

    return {
        "scenario": "3. Dummy parent inheritance + cycle detection",
        "artifact_bytes": cat_path.stat().st_size,
        "decode_ms": round(elapsed_ms, 2),
        "peak_rss_mb": _peak_rss_mb(),
        "object_count": len(resolved),
        "dummy_overrides_resolved": len(catalog.dummy_overrides),
        "cycle_rejected": cycle_rejected,
        "transition_count": 0,
        "animation_count": 0,
        "status": "PASS",
    }


def _run_scenario_4(bundle_dir: Path, data_version: int) -> dict[str, object]:
    _ = bundle_dir
    dummy_base = ClientBaseObjectDef(
        id=1,
        tags=ObjectTags(raw_description="X", base_name="X"),
        map_chance=0.0,
        food_value=0,
        speed_mult=1.0,
        held_offset_x=0.0,
        held_offset_y=0.0,
        clothing="n",
        clothing_offset_x=0.0,
        clothing_offset_y=0.0,
        num_slots=0,
        slot_size=1.0,
        slots=(),
        num_uses=1,
        layers=(),
    )
    bad_sw = msgspec.msgpack.encode(
        ServerWorldBundle(
            schema_version=SERVER_WORLD_SCHEMA_VERSION + 10,
            data_version=data_version,
            source_commit="test",
            objects={},
            categories={},
            transitions=(),
            ground_heat={},
        )
    )
    bad_cc = msgspec.msgpack.encode(
        ClientCatalogBundle(
            schema_version=CLIENT_CATALOG_SCHEMA_VERSION,
            data_version=data_version + 558,
            source_commit="test",
            sprites={},
            base_objects={1: dummy_base},
            dummy_overrides={},
            atlas_entries={},
            atlas_pages=(),
            ground_textures={},
            sounds={},
            i18n=I18nBundle({}, {}, {}),
        )
    )
    bad_ca = msgspec.msgpack.encode(
        ClientAnimationsBundle(
            schema_version=CLIENT_ANIMATIONS_SCHEMA_VERSION,
            data_version=data_version,
            track_schema_version=ANIM_TRACK_SCHEMA_VERSION + 5,
            track_field_order=ANIM_TRACK_FIELD_ORDER,
            animations=(),
        )
    )

    rejected = 0
    for fn in (
        lambda: decode_server_world(bad_sw),
        lambda: decode_client_catalog(bad_cc, expected_data_version=data_version),
        lambda: decode_client_animations(bad_ca),
    ):
        try:
            fn()
        except SchemaVersionError:
            rejected += 1

    if rejected != 3:
        raise AssertionError(f"Expected 3 SchemaVersionError rejections, got {rejected}")

    return {
        "scenario": "4. Mismatched schema_version / data_version rejection",
        "artifact_bytes": len(bad_sw) + len(bad_cc) + len(bad_ca),
        "decode_ms": 0.0,
        "peak_rss_mb": _peak_rss_mb(),
        "object_count": 0,
        "transition_count": 0,
        "animation_count": 0,
        "rejected_count": rejected,
        "status": "PASS",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Subprocess-isolated asset loading benchmark")
    parser.add_argument("--bundle-dir", type=Path, default=Path("dist/assets/v441"))
    parser.add_argument("--data-version", type=int, default=None)
    parser.add_argument("--scenario", type=int, choices=[1, 2, 3, 4], default=None)
    parser.add_argument("--json-out", type=Path, default=None)
    args = parser.parse_args(argv)

    data_version = _resolve_data_version(args.bundle_dir, args.data_version)

    if args.scenario is not None:
        handlers = {
            1: _run_scenario_1,
            2: _run_scenario_2,
            3: _run_scenario_3,
            4: _run_scenario_4,
        }
        result = handlers[args.scenario](args.bundle_dir, data_version)
        print(json.dumps(result, ensure_ascii=False))
        return 0

    results: list[dict[str, object]] = []
    env = dict(os.environ)
    for sc in (1, 2, 3, 4):
        try:
            proc = subprocess.run(  # noqa: S603
                [
                    sys.executable,
                    str(Path(__file__).resolve()),
                    "--bundle-dir",
                    str(args.bundle_dir),
                    "--data-version",
                    str(data_version),
                    "--scenario",
                    str(sc),
                ],
                capture_output=True,
                text=True,
                timeout=_SCENARIO_TIMEOUT_SEC,
                env=env,
            )
        except subprocess.TimeoutExpired:
            print(
                f"[BENCHMARK ERROR] Scenario {sc} timed out after {_SCENARIO_TIMEOUT_SEC}s",
                file=sys.stderr,
            )
            return 1
        if proc.returncode != 0:
            print(
                f"[BENCHMARK ERROR] Scenario {sc} failed (rc={proc.returncode}):\n{proc.stderr}",
                file=sys.stderr,
            )
            return proc.returncode
        results.append(json.loads(proc.stdout.strip()))

    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(
            json.dumps(results, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )

    for row in results:
        size_mb = float(str(row["artifact_bytes"])) / (1024.0 * 1024.0)
        print(
            f"{row['scenario']}: size={size_mb:.2f} MiB, "
            f"decode={row['decode_ms']} ms, peak_rss={row['peak_rss_mb']} MiB, "
            f"objs={row['object_count']}, trans={row['transition_count']}, "
            f"anims={row['animation_count']} -> {row['status']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
