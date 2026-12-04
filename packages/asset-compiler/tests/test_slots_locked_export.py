"""Regression tests for exporting `slots_locked` into `client_catalog.msgpack`."""

from __future__ import annotations

import os
from pathlib import Path

import msgspec
import pytest
from onelife_asset_compiler.expanders.object_expander import expand_objects
from onelife_asset_compiler.packers.bundle_writer import write_compiled_bundle
from onelife_asset_compiler.parsers.objects_parser import load_all_objects
from onelife_schema.assets import I18nBundle, ObjectDef, ObjectSlot, ObjectTags
from onelife_schema.inheritance import resolve_all_client_objects, resolve_client_object
from onelife_schema.loaders import decode_client_catalog

REPO_ROOT = Path(__file__).resolve().parents[3]
DATA_DIR = Path(os.environ.get("ONELIFE_DATA7_DIR") or (REPO_ROOT / "OneLifeData7"))


def _make_container_obj(
    obj_id: int,
    name: str,
    *,
    slots_locked: bool,
    num_uses: int = 1,
) -> ObjectDef:
    return ObjectDef(
        id=obj_id,
        tags=ObjectTags(raw_description=name, base_name=name),
        map_chance=0.0,
        heat_value=0,
        r_value=0.0,
        food_value=0,
        speed_mult=1.0,
        held_offset_x=0.0,
        held_offset_y=0.0,
        clothing="n",
        clothing_offset_x=0.0,
        clothing_offset_y=0.0,
        deadly_distance=0,
        use_distance=1,
        creation_sound="",
        using_sound="",
        eating_sound="",
        decay_sound="",
        creation_sound_initial_only=False,
        creation_sound_force=False,
        num_slots=2,
        slot_size=1.0,
        slot_time_stretch=1.0,
        slots_locked=slots_locked,
        slots=(ObjectSlot(0.0, 0.0, False, 0), ObjectSlot(10.0, 0.0, False, 0)),
        num_uses=num_uses,
        use_chance=1.0,
        layers=(),
    )


def test_slots_locked_exported_to_client_catalog_and_inherited(tmp_path: Path) -> None:
    """`slots_locked` is persisted in client_catalog.msgpack and inherited by dummies."""
    authored = {
        10: _make_container_obj(10, "Open Chest", slots_locked=False),
        20: _make_container_obj(20, "Locked Chest", slots_locked=True, num_uses=3),
    }
    expanded = expand_objects(authored)
    write_compiled_bundle(
        tmp_path,
        data_version=437,
        source_commit="test-slots-locked",
        sprites={},
        authored_object_count=len(authored),
        objects=expanded,
        categories={},
        authored_transition_count=0,
        transitions=(),
        animations=(),
        atlas_entries={},
        atlas_pages=(),
        ground_textures={},
        ground_heat={},
        sounds={},
        i18n=I18nBundle(english_ui={}, chinese_ui={}, objects_chinese={}),
        quirks_applied=0,
    )

    raw_bytes = (tmp_path / "client_catalog.msgpack").read_bytes()
    catalog = decode_client_catalog(raw_bytes)

    assert catalog.base_objects[10].slots_locked is False
    assert catalog.base_objects[20].slots_locked is True

    # Verify raw msgpack map explicitly encodes slots_locked=True for locked base containers
    raw_decoded = msgspec.msgpack.decode(raw_bytes)
    assert raw_decoded["base_objects"][20]["slots_locked"] is True
    assert raw_decoded["base_objects"][10]["slots_locked"] is False

    # Verify dummy overrides inherit slots_locked=True through resolve_client_object
    assert len(expanded[20].use_dummy_ids) == 2
    for dummy_id in expanded[20].use_dummy_ids:
        resolved = resolve_client_object(dummy_id, catalog.base_objects, catalog.dummy_overrides)
        assert resolved.slots_locked is True


def test_real_onelife_data7_slots_locked_catalog_export(tmp_path: Path) -> None:
    """Real OneLifeData7 v437 exports all 106 locked containers into client_catalog.msgpack."""
    if not DATA_DIR.is_dir():
        pytest.skip("Local OneLifeData7 not available")

    authored_objs, _, obj_err = load_all_objects(DATA_DIR)
    assert not obj_err
    expanded = expand_objects(authored_objs)

    write_compiled_bundle(
        tmp_path,
        data_version=437,
        source_commit="test-real-slots-locked",
        sprites={},
        authored_object_count=len(authored_objs),
        objects=expanded,
        categories={},
        authored_transition_count=0,
        transitions=(),
        animations=(),
        atlas_entries={},
        atlas_pages=(),
        ground_textures={},
        ground_heat={},
        sounds={},
        i18n=I18nBundle(english_ui={}, chinese_ui={}, objects_chinese={}),
        quirks_applied=0,
    )

    catalog = decode_client_catalog((tmp_path / "client_catalog.msgpack").read_bytes())
    for locked_id in (987, 988, 990, 991):
        assert catalog.base_objects[locked_id].slots_locked is True

    resolved = resolve_all_client_objects(catalog.base_objects, catalog.dummy_overrides)
    locked_resolved = [oid for oid, obj in resolved.items() if obj.slots_locked]
    assert len(locked_resolved) == 106
