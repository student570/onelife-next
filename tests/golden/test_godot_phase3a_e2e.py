"""Phase 3A.5 Godot 4 Headless MsgPack, AssetBundleLoader, Scene Smoke & WS E2E tests."""

from __future__ import annotations

import os
import shutil
import signal
import socket
import struct
import subprocess
import sys
import time
import urllib.request
import zlib
from pathlib import Path

import msgspec
import pytest
from onelife_schema import (
    ASSET_SCHEMA_VERSION,
    SERVER_WORLD_SCHEMA_VERSION,
    AtlasEntry,
    ClientBaseObjectDef,
    ClientCatalogBundle,
    ClientDummyOverride,
    I18nBundle,
    ObjectTags,
    ServerObjectDef,
    ServerWorldBundle,
    SpriteLayer,
    SpriteMeta,
    decode_client_msg,
    decode_server_msg,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
CLIENT_DIR = REPO_ROOT / "client"
FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures" / "protocol_msgpack"


def _find_godot() -> str:
    found = shutil.which("godot") or shutil.which("godot4")
    if found:
        return found
    local_bin = Path.home() / ".local" / "bin" / "godot"
    assert local_bin.is_file(), "Godot 4 binary not found"
    return str(local_bin)


def _free_tcp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _minimal_png_bytes() -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", 2, 2, 8, 6, 0, 0, 0)
    raw_scanlines = b"\x00" + b"\xff\x00\x00\xff" * 2 + b"\x00" + b"\x00\xff\x00\xff" * 2
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(raw_scanlines))
        + chunk(b"IEND", b"")
    )


def test_godot_msgpack_bidirectional_roundtrip(tmp_path: Path) -> None:
    godot = _find_godot()
    orig_fixtures = sorted(FIXTURES_DIR.glob("*.msgpack"))
    assert len(orig_fixtures) >= 21

    out_dir = tmp_path / "gd_out"
    proc = subprocess.run(
        [
            godot,
            "--headless",
            "--path",
            str(CLIENT_DIR),
            "--script",
            "res://tests/test_msgpack_and_protocol.gd",
            "--",
            "--fixtures-dir",
            str(FIXTURES_DIR),
            "--out-dir",
            str(out_dir),
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, f"Godot failed:\n{proc.stdout}\n{proc.stderr}"
    assert "MSGPACK_PROTOCOL_OK" in proc.stdout

    for orig_path in orig_fixtures:
        gd_path = out_dir / orig_path.name
        assert gd_path.is_file(), f"Missing GDScript re-encoded file: {gd_path.name}"
        gd_bytes = gd_path.read_bytes()
        orig_bytes = orig_path.read_bytes()
        if orig_path.name.startswith("client_"):
            assert decode_client_msg(gd_bytes) == decode_client_msg(orig_bytes)
        elif orig_path.name == "edge_unknown_ext_pong.msgpack":
            assert msgspec.msgpack.decode(gd_bytes) == msgspec.msgpack.decode(orig_bytes)
            assert decode_server_msg(gd_bytes) == decode_server_msg(orig_bytes)
        else:
            assert decode_server_msg(gd_bytes) == decode_server_msg(orig_bytes)


def test_godot_asset_bundle_loader(tmp_path: Path) -> None:
    godot = _find_godot()
    assets_dir = tmp_path / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)
    (assets_dir / "atlas_0.png").write_bytes(_minimal_png_bytes())
    (assets_dir / "ground_0.png").write_bytes(_minimal_png_bytes())

    catalog = ClientCatalogBundle(
        schema_version=ASSET_SCHEMA_VERSION,
        data_version=441,
        source_commit="phase3a5-test",
        sprites={
            10: SpriteMeta(
                id=10,
                tag="10",
                multiplicative_blend=False,
                center_anchor_x=0,
                center_anchor_y=0,
            )
        },
        base_objects={
            1001: ClientBaseObjectDef(
                id=1001,
                tags=ObjectTags(raw_description="Basket", base_name="Basket"),
                map_chance=0.0,
                food_value=0,
                speed_mult=1.0,
                held_offset_x=0.0,
                held_offset_y=0.0,
                clothing="n",
                clothing_offset_x=0.0,
                clothing_offset_y=0.0,
                num_slots=1,
                slot_size=1.0,
                slots=(),
                num_uses=2,
                layers=(
                    SpriteLayer(
                        sprite_id=10,
                        x=0.0,
                        y=0.0,
                        rot=0.0,
                        h_flip=False,
                        r=1.0,
                        g=1.0,
                        b=1.0,
                        age_start=-1.0,
                        age_end=-1.0,
                        parent=-1,
                        invis_holding=False,
                        invis_worn=0,
                        behind_slots=False,
                    ),
                ),
            )
        },
        dummy_overrides={
            2001: ClientDummyOverride(
                id=2001,
                parent_id=1001,
                dummy_kind="use",
                dummy_index=1,
                raw_description="Basket#use1",
                base_name="Basket",
                hidden_layer_indices=(0,),
            ),
            3001: ClientDummyOverride(
                id=3001,
                parent_id=3002,
                dummy_kind="use",
                dummy_index=1,
                raw_description="CycleA",
                base_name="CycleA",
            ),
            3002: ClientDummyOverride(
                id=3002,
                parent_id=3001,
                dummy_kind="use",
                dummy_index=2,
                raw_description="CycleB",
                base_name="CycleB",
            ),
        },
        atlas_entries={
            10: AtlasEntry(
                sprite_id=10,
                atlas_index=0,
                x=1,
                y=2,
                width=3,
                height=4,
                u0=0.0,
                v0=0.0,
                u1=0.5,
                v1=0.5,
                source_kind="png",
            )
        },
        atlas_pages=("atlas_0.png",),
        ground_textures={"0": "ground_0.png"},
        sounds={},
        i18n=I18nBundle(english_ui={}, chinese_ui={}, objects_chinese={}),
    )
    cat_path = assets_dir / "client_catalog.msgpack"
    cat_path.write_bytes(msgspec.msgpack.encode(catalog))

    bad_cat_path = assets_dir / "bad_catalog.msgpack"
    bad_cat = msgspec.structs.replace(catalog, schema_version=999)
    bad_cat_path.write_bytes(msgspec.msgpack.encode(bad_cat))

    proc = subprocess.run(
        [
            godot,
            "--headless",
            "--path",
            str(CLIENT_DIR),
            "--script",
            "res://tests/test_asset_loader.gd",
            "--",
            "--catalog",
            str(cat_path),
            "--bad-catalog",
            str(bad_cat_path),
            "--assets-root",
            str(assets_dir),
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, f"Godot asset loader failed:\n{proc.stdout}\n{proc.stderr}"
    assert "ASSET_LOADER_OK" in proc.stdout


def _godot_no_auto_assets_env() -> dict[str, str]:
    env = os.environ.copy()
    env["ONELIFE_ASSETS_DIR"] = "none"
    return env


def test_godot_main_scene_smoke() -> None:
    godot = _find_godot()
    proc = subprocess.run(
        [
            godot,
            "--headless",
            "--path",
            str(CLIENT_DIR),
            "--script",
            "res://tests/test_scene_smoke.gd",
        ],
        capture_output=True,
        text=True,
        env=_godot_no_auto_assets_env(),
        timeout=30,
    )
    assert proc.returncode == 0, f"Godot main.tscn smoke failed:\n{proc.stdout}\n{proc.stderr}"
    assert "MAIN_SCENE_SMOKE_OK" in proc.stdout


def _spawn_test_server(tmp_path: Path) -> tuple[subprocess.Popen[str], int, int]:
    stone = ServerObjectDef(
        id=33,
        raw_description="Stone",
        base_name="Stone",
        biomes=(0,),
        permanent=False,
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
        food_value=0,
        speed_mult=1.0,
        clothing="n",
        deadly_distance=0,
        use_distance=1,
        num_slots=0,
        slot_size=0.0,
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
        become_use_target=-1,
        var_is_numeral=False,
        use_var_serial_numbers=False,
    )
    world_path = tmp_path / "world_3a.msgpack"
    world_path.write_bytes(
        msgspec.msgpack.encode(
            ServerWorldBundle(
                schema_version=SERVER_WORLD_SCHEMA_VERSION,
                data_version=441,
                source_commit="phase3a-e2e",
                objects={33: stone},
                categories={},
                transitions=(),
                ground_heat={0: 0.0},
            )
        )
    )

    from onelife_server.persistence.sqlite_writer import PersistenceWorker
    from onelife_server.world.chunk_grid import ChunkGrid, TileState

    db_path = tmp_path / "e2e_3a.sqlite"
    seed = ChunkGrid()
    seed.set_tile(1, 0, TileState(object_id=33))
    w = PersistenceWorker(db_path, flush_interval_sec=0.05)
    w.start()
    w.enqueue_chunk_snapshot((0, 0), seed.encode_chunk((0, 0)))
    w.shutdown_and_flush()

    accounts_tsv = tmp_path / "accounts_3a.tsv"
    accounts_tsv.write_text(
        "email\tpure_key\trole\tstatus\tcreated_at\tnote\tsoul_id\n"
        "godot_e2e_bot@test.local\tk_e2e\tplayer\tactive\t0\t\t测试\n",
        encoding="utf-8",
    )
    ws_port = _free_tcp_port()
    admin_port = _free_tcp_port()
    proc = subprocess.Popen(
        [
            sys.executable,
            "-u",
            "-m",
            "onelife_server.cli",
            "--world",
            str(world_path),
            "--db",
            str(db_path),
            "--ws-host",
            "127.0.0.1",
            "--ws-port",
            str(ws_port),
            "--admin-host",
            "127.0.0.1",
            "--admin-port",
            str(admin_port),
            "--tick-hz",
            "20",
            "--accounts-tsv",
            str(accounts_tsv),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    deadline = time.monotonic() + 10.0
    health_url = f"http://127.0.0.1:{admin_port}/health"
    ready = False
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            err = proc.stderr.read() if proc.stderr else ""
            pytest.fail(f"Server exited prematurely ({proc.returncode}): {err}")
        try:
            with urllib.request.urlopen(health_url, timeout=0.5) as r:
                if r.status == 200:
                    ready = True
                    break
        except Exception:
            time.sleep(0.1)
    if not ready:
        err = proc.stderr.read() if proc.stderr and proc.poll() is not None else ""
        pytest.fail(f"Server did not become healthy at {health_url}. stderr={err}")
    return proc, ws_port, admin_port


def test_godot_ws_e2e_live_server(tmp_path: Path) -> None:
    godot = _find_godot()
    proc, ws_port, _ = _spawn_test_server(tmp_path)
    try:
        gd = subprocess.run(
            [
                godot,
                "--headless",
                "--path",
                str(CLIENT_DIR),
                "--script",
                "res://tests/test_ws_e2e_client.gd",
                "--",
                "--port",
                str(ws_port),
            ],
            capture_output=True,
            text=True,
            timeout=15,
        )
        assert gd.returncode == 0, f"Godot WS E2E failed:\n{gd.stdout}\n{gd.stderr}"
        assert "GODOT_WS_E2E_OK" in gd.stdout

        # Also verify AuthResult(ok=false) followed by immediate close is drained before disconnect
        gd_fail = subprocess.run(
            [
                godot,
                "--headless",
                "--path",
                str(CLIENT_DIR),
                "--script",
                "res://tests/test_ws_e2e_client.gd",
                "--",
                "--port",
                str(ws_port),
                "--expect-auth-fail",
            ],
            capture_output=True,
            text=True,
            timeout=15,
        )
        assert gd_fail.returncode == 0, (
            f"Godot WS auth fail drain failed:\n{gd_fail.stdout}\n{gd_fail.stderr}"
        )
        assert "GODOT_WS_AUTH_FAIL_DRAIN_OK" in gd_fail.stdout
    finally:
        if proc.poll() is None:
            os.kill(proc.pid, signal.SIGTERM)
            proc.wait(timeout=10.0)
