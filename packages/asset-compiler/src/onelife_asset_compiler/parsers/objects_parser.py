"""Parser for OneLifeData7/objects/*.txt matching objectBank.cpp semantics."""

from __future__ import annotations

import math
from pathlib import Path

from onelife_schema.assets import ObjectDef, ObjectTags

from onelife_asset_compiler.parsers._objects_parser_helpers import (
    BIOMES_RE,
    after_eq,
    kv_ints,
    parse_slots_section,
    parse_sprites_and_tail,
    parse_tags,
    require_line,
)

# Backwards-compatible private alias used by existing server interaction tests.
_parse_tags = parse_tags


class ObjectsLoadResult(tuple[dict[int, ObjectDef], dict[int, float], list[str]]):
    """3-tuple compatible return type carrying truncated_slot_parent_ids metadata."""

    truncated_slot_parent_ids: frozenset[int]

    def __new__(
        cls,
        objects: dict[int, ObjectDef],
        ground_heat: dict[int, float],
        errors: list[str],
        truncated_slot_parent_ids: frozenset[int] = frozenset(),
    ) -> ObjectsLoadResult:
        inst = super().__new__(cls, (objects, ground_heat, errors))
        inst.truncated_slot_parent_ids = truncated_slot_parent_ids
        return inst


def _parse_object_txt_internal(text: str) -> tuple[ObjectDef, bool]:
    """Parse one objects/<id>.txt payload and report whether any slot had a truncated parent=."""
    lines = text.splitlines()
    if len(lines) < 14:
        raise ValueError(f"Object file has only {len(lines)} lines (< 14)")

    idx = 0
    id_line = require_line(lines, idx, "id")
    if not id_line.startswith("id="):
        raise ValueError(f"Expected id= on line 1, got {id_line!r}")
    obj_id = int(after_eq(id_line))
    idx += 1

    raw_desc = require_line(lines, idx, "description")
    idx += 1

    containable = int(after_eq(require_line(lines, idx, "containable"))) != 0
    idx += 1

    kv_cs = kv_ints(require_line(lines, idx, "containSize"))
    contain_size = float(kv_cs.get("containSize", "1"))
    vert_slot_rot = float(kv_cs.get("vertSlotRot", "0"))
    idx += 1

    kv_perm = kv_ints(require_line(lines, idx, "permanent"))
    permanent = int(kv_perm.get("permanent", "0")) != 0
    min_pickup_age = int(kv_perm.get("minPickupAge", "3"))
    idx += 1

    no_flip = False
    if idx < len(lines) and lines[idx].startswith("noFlip="):
        no_flip = int(after_eq(lines[idx])) != 0
        idx += 1

    side_access = False
    if idx < len(lines) and lines[idx].startswith("sideAccess="):
        side_access = int(after_eq(lines[idx])) != 0
        idx += 1

    held_code = int(after_eq(require_line(lines, idx, "heldInHand")))
    held_in_hand = held_code == 1
    rideable = held_code == 2
    idx += 1

    kv_bw = kv_ints(require_line(lines, idx, "blocksWalking"))
    blocks_walking = int(kv_bw.get("blocksWalking", "0")) != 0
    left_rad = int(kv_bw.get("leftBlockingRadius", "0"))
    right_rad = int(kv_bw.get("rightBlockingRadius", "0"))
    draw_behind = int(kv_bw.get("drawBehindPlayer", "0")) != 0
    if left_rad > 0 or right_rad > 0:
        draw_behind = True
    idx += 1

    map_line = require_line(lines, idx, "mapChance")
    biomes: list[int] = []
    m_bio = BIOMES_RE.search(map_line)
    if m_bio is not None:
        biomes = [int(b) for b in m_bio.group(1).split(",") if b.strip()]
        map_chance = float(after_eq(map_line.split("#", 1)[0]))
    else:
        map_chance = float(after_eq(map_line))
    idx += 1

    heat_value = int(after_eq(require_line(lines, idx, "heatValue")))
    idx += 1
    r_value = float(after_eq(require_line(lines, idx, "rValue")))
    idx += 1

    kv_per = kv_ints(require_line(lines, idx, "person"))
    person_race = int(kv_per.get("person", "0"))
    is_person = person_race > 0
    person_no_spawn = int(kv_per.get("noSpawn", "0")) != 0
    idx += 1

    male = int(after_eq(require_line(lines, idx, "male"))) != 0
    idx += 1
    death_marker = int(after_eq(require_line(lines, idx, "deathMarker"))) != 0
    idx += 1

    home_marker = False
    if idx < len(lines) and lines[idx].startswith("homeMarker="):
        home_marker = int(after_eq(lines[idx])) != 0
        idx += 1

    floor = False
    if idx < len(lines) and lines[idx].startswith("floor="):
        floor = int(after_eq(lines[idx])) != 0
        idx += 1

    floor_hugging = False
    if idx < len(lines) and lines[idx].startswith("floorHugging="):
        floor_hugging = int(after_eq(lines[idx])) != 0
        idx += 1

    food_value = int(after_eq(require_line(lines, idx, "foodValue")))
    idx += 1
    speed_mult = float(after_eq(require_line(lines, idx, "speedMult")))
    idx += 1

    hx_str, hy_str = after_eq(require_line(lines, idx, "heldOffset")).split(",", 1)
    held_offset_x, held_offset_y = float(hx_str), float(hy_str)
    idx += 1

    clothing = after_eq(require_line(lines, idx, "clothing"))[:1] or "n"
    idx += 1

    cx_str, cy_str = after_eq(require_line(lines, idx, "clothingOffset")).split(",", 1)
    clothing_offset_x, clothing_offset_y = float(cx_str), float(cy_str)
    idx += 1

    deadly_distance = int(after_eq(require_line(lines, idx, "deadlyDistance")))
    idx += 1

    use_distance = 1
    if idx < len(lines) and lines[idx].startswith("useDistance="):
        use_distance = int(after_eq(lines[idx]))
        idx += 1

    creation_sound = using_sound = eating_sound = decay_sound = ""
    if idx < len(lines) and lines[idx].startswith("sounds="):
        sound_parts = after_eq(lines[idx]).split(",")
        if len(sound_parts) != 4:
            raise ValueError(
                f"Expected 4 comma-separated sounds in object {obj_id}, got {len(sound_parts)}"
            )
        creation_sound, using_sound, eating_sound, decay_sound = sound_parts
        idx += 1

    creation_sound_initial_only = False
    if idx < len(lines) and lines[idx].startswith("creationSoundInitialOnly="):
        creation_sound_initial_only = int(after_eq(lines[idx])) != 0
        idx += 1

    creation_sound_force = False
    if idx < len(lines) and lines[idx].startswith("creationSoundForce="):
        creation_sound_force = int(after_eq(lines[idx])) != 0
        idx += 1

    slots_sec = parse_slots_section(lines, idx, obj_id)
    sprites_sec = parse_sprites_and_tail(lines, slots_sec.next_idx, obj_id)

    base_tags = parse_tags(raw_desc, floor_hugging)
    tags = ObjectTags(
        raw_description=base_tags.raw_description,
        base_name=base_tags.base_name,
        inline_tags=base_tags.inline_tags,
        biomes=tuple(biomes),
        permanent=permanent,
        min_pickup_age=min_pickup_age,
        max_pickup_age=base_tags.max_pickup_age,
        no_flip=no_flip,
        side_access=side_access,
        containable=containable,
        contain_size=contain_size,
        vert_slot_rot=vert_slot_rot,
        held_in_hand=held_in_hand,
        rideable=rideable,
        blocks_walking=blocks_walking,
        left_blocking_radius=left_rad,
        right_blocking_radius=right_rad,
        draw_behind_player=draw_behind,
        wall_layer=base_tags.wall_layer,
        floor=floor,
        floor_hugging=floor_hugging,
        home_marker=home_marker,
        death_marker=death_marker,
        is_person=is_person,
        race=person_race,
        person_no_spawn=person_no_spawn,
        male=male,
        apocalypse_trigger=base_tags.apocalypse_trigger,
        monument_step=base_tags.monument_step,
        monument_done=base_tags.monument_done,
        monument_call=base_tags.monument_call,
        become_use_target=base_tags.become_use_target,
        var_is_numeral=base_tags.var_is_numeral,
        use_var_serial_numbers=base_tags.use_var_serial_numbers,
        yum_parent_id=base_tags.yum_parent_id,
        road_parent_id=base_tags.road_parent_id,
        alcohol=base_tags.alcohol,
        written=base_tags.written,
        writable=base_tags.writable,
        may_have_metadata=base_tags.may_have_metadata,
        force_biome=base_tags.force_biome,
        normal_only=base_tags.normal_only,
        never_drop=base_tags.never_drop,
        hungry_work_cost=base_tags.hungry_work_cost,
        can_fly=base_tags.can_fly,
        use_on_contained=base_tags.use_on_contained,
        cont_tags=base_tags.cont_tags,
    )

    return (
        ObjectDef(
            id=obj_id,
            tags=tags,
            map_chance=map_chance,
            heat_value=heat_value,
            r_value=r_value,
            food_value=food_value,
            speed_mult=speed_mult,
            held_offset_x=held_offset_x,
            held_offset_y=held_offset_y,
            clothing=clothing,
            clothing_offset_x=clothing_offset_x,
            clothing_offset_y=clothing_offset_y,
            deadly_distance=deadly_distance,
            use_distance=use_distance,
            num_slots=slots_sec.num_slots,
            slot_size=slots_sec.slot_size,
            slot_time_stretch=slots_sec.slot_time_stretch,
            slots_locked=slots_sec.slots_locked,
            slots=slots_sec.slots,
            num_uses=sprites_sec.num_uses,
            use_chance=sprites_sec.use_chance,
            layers=sprites_sec.layers,
            creation_sound=creation_sound,
            using_sound=using_sound,
            eating_sound=eating_sound,
            decay_sound=decay_sound,
            creation_sound_initial_only=creation_sound_initial_only,
            creation_sound_force=creation_sound_force,
            cached_height=sprites_sec.cached_height,
            author_tag=sprites_sec.author_tag,
            head_indices=sprites_sec.head_indices,
            body_indices=sprites_sec.body_indices,
            back_foot_indices=sprites_sec.back_foot_indices,
            front_foot_indices=sprites_sec.front_foot_indices,
        ),
        slots_sec.has_truncated_slot_parent,
    )


def parse_object_txt(text: str) -> ObjectDef:
    """Parse one objects/<id>.txt payload matching objectBank.cpp lines 1080-1874."""
    obj, _ = _parse_object_txt_internal(text)
    return obj


def load_all_objects(
    data_dir: Path,
    *,
    truncated_slot_parent_ids: set[int] | None = None,
) -> ObjectsLoadResult:
    """Load all numeric objects/*.txt and groundHeat_*.txt files."""
    obj_dir = data_dir / "objects"
    objects: dict[int, ObjectDef] = {}
    ground_heat: dict[int, float] = {}
    errors: list[str] = []
    truncated_ids: set[int] = set()

    if not obj_dir.is_dir():
        errors.append(f"Missing objects directory: {obj_dir}")
        return ObjectsLoadResult(objects, ground_heat, errors, frozenset())

    for txt_path in sorted(obj_dir.glob("*.txt")):
        if txt_path.name == "nextObjectNumber.txt":
            continue
        if txt_path.name.startswith("groundHeat_"):
            biome_str = txt_path.stem.split("_", 1)[1]
            try:
                heat_val = float(txt_path.read_text(encoding="utf-8").strip())
                if not math.isfinite(heat_val):
                    raise ValueError(f"Non-finite groundHeat value: {heat_val}")
                ground_heat[int(biome_str)] = heat_val
            except (ValueError, UnicodeDecodeError, OSError) as exc:
                errors.append(f"Failed to parse {txt_path.name}: {exc}")
            continue
        try:
            expected_id = int(txt_path.stem)
        except ValueError:
            errors.append(f"Non-numeric object filename: {txt_path.name}")
            continue
        try:
            obj, has_trunc = _parse_object_txt_internal(txt_path.read_text(encoding="utf-8"))
        except (ValueError, IndexError, UnicodeDecodeError, OSError) as exc:
            errors.append(f"Failed to parse object {txt_path.name}: {exc}")
            continue
        if obj.id != expected_id:
            errors.append(f"Object filename {txt_path.name} does not match payload id={obj.id}")
            continue
        if obj.id in objects:
            errors.append(f"Duplicate object id {obj.id} in {txt_path.name}")
            continue
        objects[obj.id] = obj
        if has_trunc:
            truncated_ids.add(obj.id)

    if truncated_slot_parent_ids is not None:
        truncated_slot_parent_ids.update(truncated_ids)

    return ObjectsLoadResult(objects, ground_heat, errors, frozenset(truncated_ids))


def load_content_settings(data_dir: Path) -> tuple[dict[str, str], list[str]]:
    """Load OneLifeData7/contentSettings/*.ini key-value overrides if present."""
    settings_dir = data_dir / "contentSettings"
    settings: dict[str, str] = {}
    errors: list[str] = []
    if not settings_dir.is_dir():
        return settings, errors

    for ini_path in sorted(settings_dir.glob("*.ini")):
        if not ini_path.is_file():
            continue
        try:
            settings[ini_path.stem] = ini_path.read_text(encoding="utf-8").strip()
        except (UnicodeDecodeError, OSError) as exc:
            errors.append(f"Failed to read contentSettings/{ini_path.name}: {exc}")
    return settings, errors
