"""Parser for OneLifeData7/objects/*.txt matching objectBank.cpp semantics."""

from __future__ import annotations

import re
from pathlib import Path

from onelife_schema.assets import ObjectDef, ObjectSlot, ObjectTags, SpriteLayer

_BIOMES_RE = re.compile(r"#biomes_(\S+)")
_BECOME_USE_RE = re.compile(r"\+becomeUse(\d+)")
_MAX_PICKUP_RE = re.compile(r"maxPickupAge_(-?\d+)")


def _parse_sparse_indices(line: str, expected_key: str, length: int) -> list[bool]:
    result = [False] * length
    if expected_key not in line or "=" not in line:
        return result
    rhs = line.split("=", 1)[1].strip()
    if not rhs:
        return result
    for part in rhs.split(","):
        tok = part.strip()
        if not tok:
            continue
        try:
            idx = int(tok)
        except ValueError:
            continue
        if 0 <= idx < length:
            result[idx] = True
    return result


def _parse_tags(raw_desc: str, floor_hugging: bool) -> ObjectTags:
    base_name = raw_desc.split("#", 1)[0].strip()
    inline_tags: list[str] = []
    if "#" in raw_desc:
        inline_tags = [tok.strip() for tok in raw_desc.split("#")[1:] if tok.strip()]
    for word in raw_desc.split():
        if word.startswith(("+", "-")):
            inline_tags.append(word)

    wall_layer = floor_hugging or ("+wall" in raw_desc)
    if wall_layer and "-wall" in raw_desc:
        wall_layer = False

    max_pickup = -1
    m_age = _MAX_PICKUP_RE.search(raw_desc)
    if m_age is not None:
        max_pickup = int(m_age.group(1))

    become_use = -1
    m_use = _BECOME_USE_RE.search(raw_desc)
    if m_use is not None:
        become_use = int(m_use.group(1))

    def _int_tag(prefix: str, default: int = -1) -> int:
        m = re.search(rf"{re.escape(prefix)}(-?\d+)", raw_desc)
        return int(m.group(1)) if m is not None else default

    written = "&written" in raw_desc
    writable = "&writable" in raw_desc

    return ObjectTags(
        raw_description=raw_desc,
        base_name=base_name,
        inline_tags=tuple(dict.fromkeys(inline_tags)),
        biomes=(),
        floor_hugging=floor_hugging,
        wall_layer=wall_layer,
        max_pickup_age=max_pickup,
        apocalypse_trigger=raw_desc.startswith("The Apocalypse"),
        monument_step="monumentStep" in raw_desc,
        monument_done="monumentDone" in raw_desc,
        monument_call="monumentCall" in raw_desc,
        become_use_target=become_use,
        var_is_numeral="+varNumeral" in raw_desc,
        use_var_serial_numbers="+varSerialNumber" in raw_desc,
        yum_parent_id=_int_tag("+yum"),
        road_parent_id=_int_tag("+road"),
        alcohol=_int_tag("+alcohol", 0),
        written=written,
        writable=writable,
        may_have_metadata=written or writable,
        force_biome=_int_tag("+biomeSet"),
        normal_only="+normalOnly" in raw_desc,
    )


def _after_eq(line: str) -> str:
    return line.split("=", 1)[1].strip() if "=" in line else ""


def _kv_ints(line: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for seg in line.split(","):
        if "=" in seg:
            k, v = seg.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def parse_object_txt(text: str) -> ObjectDef:
    """Parse one objects/<id>.txt payload matching objectBank.cpp lines 1080-1874."""
    lines = text.split("\n")
    if len(lines) < 14:
        raise ValueError(f"Object file has only {len(lines)} lines (< 14)")

    idx = 0
    obj_id = int(_after_eq(lines[idx]))
    idx += 1
    raw_desc = lines[idx].rstrip("\r")
    idx += 1

    containable = int(_after_eq(lines[idx])) != 0
    idx += 1

    kv_cs = _kv_ints(lines[idx])
    contain_size = float(kv_cs.get("containSize", "1"))
    vert_slot_rot = float(kv_cs.get("vertSlotRot", "0"))
    idx += 1

    kv_perm = _kv_ints(lines[idx])
    permanent = int(kv_perm.get("permanent", "0")) != 0
    min_pickup_age = int(kv_perm.get("minPickupAge", "3"))
    idx += 1

    no_flip = False
    if "noFlip=" in lines[idx]:
        no_flip = int(_after_eq(lines[idx])) != 0
        idx += 1

    side_access = False
    if "sideAccess=" in lines[idx]:
        side_access = int(_after_eq(lines[idx])) != 0
        idx += 1

    held_code = int(_after_eq(lines[idx]))
    held_in_hand = held_code == 1
    rideable = held_code == 2
    idx += 1

    kv_bw = _kv_ints(lines[idx])
    blocks_walking = int(kv_bw.get("blocksWalking", "0")) != 0
    left_rad = int(kv_bw.get("leftBlockingRadius", "0"))
    right_rad = int(kv_bw.get("rightBlockingRadius", "0"))
    draw_behind = int(kv_bw.get("drawBehindPlayer", "0")) != 0
    if left_rad > 0 or right_rad > 0:
        draw_behind = True
    idx += 1

    map_line = lines[idx]
    biomes: list[int] = []
    m_bio = _BIOMES_RE.search(map_line)
    if m_bio is not None:
        biomes = [int(b) for b in m_bio.group(1).split(",") if b.strip()]
        map_chance = float(_after_eq(map_line.split("#", 1)[0]))
    else:
        map_chance = float(_after_eq(map_line))
    idx += 1

    heat_value = int(_after_eq(lines[idx]))
    idx += 1
    r_value = float(_after_eq(lines[idx]))
    idx += 1

    kv_per = _kv_ints(lines[idx])
    person_race = int(kv_per.get("person", "0"))
    is_person = person_race > 0
    person_no_spawn = int(kv_per.get("noSpawn", "0")) != 0
    idx += 1

    male = int(_after_eq(lines[idx])) != 0
    idx += 1
    death_marker = int(_after_eq(lines[idx])) != 0
    idx += 1

    home_marker = False
    if idx < len(lines) and "homeMarker=" in lines[idx]:
        home_marker = int(_after_eq(lines[idx])) != 0
        idx += 1

    floor = False
    if idx < len(lines) and "floor=" in lines[idx]:
        floor = int(_after_eq(lines[idx])) != 0
        idx += 1

    floor_hugging = False
    if idx < len(lines) and "floorHugging=" in lines[idx]:
        floor_hugging = int(_after_eq(lines[idx])) != 0
        idx += 1

    food_value = int(_after_eq(lines[idx]))
    idx += 1
    speed_mult = float(_after_eq(lines[idx]))
    idx += 1

    hx_str, hy_str = _after_eq(lines[idx]).split(",", 1)
    held_offset_x, held_offset_y = float(hx_str), float(hy_str)
    idx += 1

    clothing = _after_eq(lines[idx])[:1] or "n"
    idx += 1

    cx_str, cy_str = _after_eq(lines[idx]).split(",", 1)
    clothing_offset_x, clothing_offset_y = float(cx_str), float(cy_str)
    idx += 1

    deadly_distance = int(_after_eq(lines[idx]))
    idx += 1

    use_distance = 1
    if idx < len(lines) and "useDistance=" in lines[idx]:
        use_distance = int(_after_eq(lines[idx]))
        idx += 1

    creation_sound = using_sound = eating_sound = decay_sound = ""
    if idx < len(lines) and "sounds=" in lines[idx]:
        sound_parts = _after_eq(lines[idx]).split(",")
        if len(sound_parts) == 4:
            creation_sound, using_sound, eating_sound, decay_sound = sound_parts
        idx += 1

    creation_sound_initial_only = False
    if idx < len(lines) and "creationSoundInitialOnly=" in lines[idx]:
        creation_sound_initial_only = int(_after_eq(lines[idx])) != 0
        idx += 1

    creation_sound_force = False
    if idx < len(lines) and "creationSoundForce=" in lines[idx]:
        creation_sound_force = int(_after_eq(lines[idx])) != 0
        idx += 1

    slots_line = lines[idx]
    slot_time_stretch = 1.0
    if "#" in slots_line:
        left_s, right_s = slots_line.split("#", 1)
        num_slots = int(_after_eq(left_s))
        if "timeStretch=" in right_s:
            slot_time_stretch = float(_after_eq(right_s))
    else:
        num_slots = int(_after_eq(slots_line))
    idx += 1

    slot_size = float(_after_eq(lines[idx]))
    idx += 1

    slots_locked = False
    if idx < len(lines) and "slotsLocked=" in lines[idx]:
        slots_locked = int(_after_eq(lines[idx])) != 0
        idx += 1

    slots: list[ObjectSlot] = []
    for _ in range(num_slots):
        s_line = lines[idx]
        idx += 1
        pos_part, rest_s = s_line.split(",vert=", 1)
        sx_s, sy_s = _after_eq(pos_part).split(",", 1)
        vert_s, parent_s = rest_s.split(",parent=", 1)
        slots.append(
            ObjectSlot(
                x=float(sx_s),
                y=float(sy_s),
                vertical=int(vert_s) != 0,
                parent_layer=int(parent_s) if parent_s.strip() else -1,
            )
        )

    num_sprites = int(_after_eq(lines[idx]))
    idx += 1

    raw_layers: list[dict[str, object]] = []
    for _ in range(num_sprites):
        spr_id = int(_after_eq(lines[idx]))
        idx += 1
        px_s, py_s = _after_eq(lines[idx]).split(",", 1)
        idx += 1
        rot = float(_after_eq(lines[idx]))
        idx += 1
        h_flip = int(_after_eq(lines[idx])) != 0
        idx += 1
        cr_s, cg_s, cb_s = _after_eq(lines[idx]).split(",", 2)
        idx += 1
        as_s, ae_s = _after_eq(lines[idx]).split(",", 1)
        idx += 1
        parent = int(_after_eq(lines[idx]))
        idx += 1
        kv_inv = _kv_ints(lines[idx])
        idx += 1
        invis_cont = 0
        if idx < len(lines) and "invisCont=" in lines[idx]:
            invis_cont = int(_after_eq(lines[idx]))
            idx += 1
        raw_layers.append(
            {
                "sprite_id": spr_id,
                "x": float(px_s),
                "y": float(py_s),
                "rot": rot,
                "h_flip": h_flip,
                "r": float(cr_s),
                "g": float(cg_s),
                "b": float(cb_s),
                "age_start": float(as_s),
                "age_end": float(ae_s),
                "parent": parent,
                "invis_holding": int(kv_inv.get("invisHolding", "0")) != 0,
                "invis_worn": int(kv_inv.get("invisWorn", "0")),
                "behind_slots": int(kv_inv.get("behindSlots", "0")) != 0,
                "invis_contained": invis_cont,
            }
        )

    behind_player = [False] * num_sprites
    if idx < len(lines) and "spritesDrawnBehind=" in lines[idx]:
        behind_player = _parse_sparse_indices(lines[idx], "spritesDrawnBehind", num_sprites)
        idx += 1

    additive_blend = [False] * num_sprites
    if idx < len(lines) and "spritesAdditiveBlend=" in lines[idx]:
        additive_blend = _parse_sparse_indices(lines[idx], "spritesAdditiveBlend", num_sprites)
        idx += 1

    # Skip headIndex, bodyIndex, backFootIndex, frontFootIndex (4 lines)
    for key in ("headIndex", "bodyIndex", "backFootIndex", "frontFootIndex"):
        if idx < len(lines) and key in lines[idx]:
            idx += 1

    num_uses = 1
    use_chance = 1.0
    use_vanish = [False] * num_sprites
    use_appear = [False] * num_sprites
    if idx < len(lines) and lines[idx].startswith("numUses="):
        uses_rhs = _after_eq(lines[idx])
        if "," in uses_rhs:
            u_s, c_s = uses_rhs.split(",", 1)
            num_uses = int(u_s)
            use_chance = float(c_s)
        else:
            num_uses = int(uses_rhs)
        idx += 1
        if idx < len(lines) and "useVanishIndex" in lines[idx]:
            use_vanish = _parse_sparse_indices(lines[idx], "useVanishIndex", num_sprites)
            idx += 1
        if idx < len(lines) and "useAppearIndex" in lines[idx]:
            use_appear = _parse_sparse_indices(lines[idx], "useAppearIndex", num_sprites)
            idx += 1

    cached_height = -1
    if idx < len(lines) and lines[idx].startswith("pixHeight="):
        cached_height = int(_after_eq(lines[idx]))
        idx += 1

    author_tag: str | None = None
    if idx < len(lines) and lines[idx].startswith("author="):
        author_val = _after_eq(lines[idx]).strip()
        if author_val:
            author_tag = author_val

    layers: list[SpriteLayer] = []
    for i, lay in enumerate(raw_layers):
        layers.append(
            SpriteLayer(
                sprite_id=int(str(lay["sprite_id"])),
                x=float(str(lay["x"])),
                y=float(str(lay["y"])),
                rot=float(str(lay["rot"])),
                h_flip=bool(lay["h_flip"]),
                r=float(str(lay["r"])),
                g=float(str(lay["g"])),
                b=float(str(lay["b"])),
                age_start=float(str(lay["age_start"])),
                age_end=float(str(lay["age_end"])),
                parent=int(str(lay["parent"])),
                invis_holding=bool(lay["invis_holding"]),
                invis_worn=int(str(lay["invis_worn"])),
                behind_slots=bool(lay["behind_slots"]),
                invis_contained=int(str(lay["invis_contained"])),
                behind_player=behind_player[i],
                additive_blend=additive_blend[i],
                use_vanish=use_vanish[i],
                use_appear=use_appear[i],
            )
        )

    base_tags = _parse_tags(raw_desc, floor_hugging)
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
    )

    return ObjectDef(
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
        num_slots=num_slots,
        slot_size=slot_size,
        slot_time_stretch=slot_time_stretch,
        slots_locked=slots_locked,
        slots=tuple(slots),
        num_uses=num_uses,
        use_chance=use_chance,
        layers=tuple(layers),
        creation_sound=creation_sound,
        using_sound=using_sound,
        eating_sound=eating_sound,
        decay_sound=decay_sound,
        creation_sound_initial_only=creation_sound_initial_only,
        creation_sound_force=creation_sound_force,
        cached_height=cached_height,
        author_tag=author_tag,
    )


def load_all_objects(data_dir: Path) -> tuple[dict[int, ObjectDef], dict[int, float], list[str]]:
    """Load all numeric objects/*.txt and groundHeat_*.txt files."""
    obj_dir = data_dir / "objects"
    objects: dict[int, ObjectDef] = {}
    ground_heat: dict[int, float] = {}
    errors: list[str] = []

    for txt_path in sorted(obj_dir.glob("*.txt")):
        if txt_path.name == "nextObjectNumber.txt":
            continue
        if txt_path.name.startswith("groundHeat_"):
            biome_str = txt_path.stem.split("_", 1)[1]
            try:
                ground_heat[int(biome_str)] = float(txt_path.read_text(encoding="utf-8").strip())
            except ValueError as exc:
                errors.append(f"Failed to parse {txt_path.name}: {exc}")
            continue
        try:
            obj = parse_object_txt(txt_path.read_text(encoding="utf-8"))
        except (ValueError, IndexError) as exc:
            errors.append(f"Failed to parse object {txt_path.name}: {exc}")
            continue
        objects[obj.id] = obj

    return objects, ground_heat, errors
