"""Cohesive parsing helpers for objects_parser.py (tags, slots, sprite layers & tail fields)."""

from __future__ import annotations

import re
from typing import NamedTuple

from onelife_schema.assets import ObjectSlot, ObjectTags, SpriteLayer

BIOMES_RE = re.compile(r"#biomes_(\S+)")
_BECOME_USE_RE = re.compile(r"(?:^|[\s#])\+becomeUse(\d+)(?=$|[\s#])")
_MAX_PICKUP_RE = re.compile(r"(?:^|[\s#])maxPickupAge_(-?\d+)(?=$|[\s#])")
_YUM_PARENT_RE = re.compile(r"(?:^|[\s#])\+yum(-?\d+)(?=$|[\s#])")
_ROAD_PARENT_RE = re.compile(r"(?:^|[\s#])\+road(-?\d+)(?=$|[\s#])")
_ALCOHOL_RE = re.compile(r"(?:^|[\s#])\+alcohol(-?\d+)(?=$|[\s#])")
_FORCE_BIOME_RE = re.compile(r"(?:^|[\s#])\+biomeSet(-?\d+)(?=$|[\s#])")
_HUNGRY_WORK_RE = re.compile(r"(?:^|[\s#])\+hungryWork(\d+)(?=$|[\s#])")
_CONT_TAG_RE = re.compile(r"^\+cont[A-Z]\w*$")
_TOKEN_SPLIT_RE = re.compile(r"[\s#]+")


class SlotsSection(NamedTuple):
    next_idx: int
    num_slots: int
    slot_size: float
    slot_time_stretch: float
    slots_locked: bool
    slots: tuple[ObjectSlot, ...]
    has_truncated_slot_parent: bool


class SpritesTailSection(NamedTuple):
    layers: tuple[SpriteLayer, ...]
    head_indices: tuple[int, ...]
    body_indices: tuple[int, ...]
    back_foot_indices: tuple[int, ...]
    front_foot_indices: tuple[int, ...]
    num_uses: int
    use_chance: float
    cached_height: int
    author_tag: str | None


def require_line(lines: list[str], idx: int, field_name: str) -> str:
    if idx >= len(lines):
        raise ValueError(f"Unexpected EOF while reading {field_name} at line {idx + 1}")
    return lines[idx]


def after_eq(line: str) -> str:
    return line.split("=", 1)[1].strip() if "=" in line else ""


def kv_ints(line: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for seg in line.split(","):
        if "=" in seg:
            k, v = seg.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def parse_sparse_indices(line: str, expected_key: str, length: int) -> list[bool]:
    result = [False] * length
    if not line.startswith(f"{expected_key}="):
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


def match_int_tag(pattern: re.Pattern[str], raw_desc: str, default: int = -1) -> int:
    m = pattern.search(raw_desc)
    return int(m.group(1)) if m is not None else default


def parse_tags(raw_desc: str, floor_hugging: bool) -> ObjectTags:
    base_name = raw_desc.split("#", 1)[0].strip()
    inline_tags: list[str] = []
    if "#" in raw_desc:
        inline_tags = [tok.strip() for tok in raw_desc.split("#")[1:] if tok.strip()]
    for word in raw_desc.split():
        if word.startswith(("+", "-")):
            inline_tags.append(word)

    tokens = {tok for tok in _TOKEN_SPLIT_RE.split(raw_desc) if tok}

    wall_layer = floor_hugging or ("+wall" in tokens)
    if wall_layer and "-wall" in tokens:
        wall_layer = False

    max_pickup = match_int_tag(_MAX_PICKUP_RE, raw_desc, -1)
    become_use = match_int_tag(_BECOME_USE_RE, raw_desc, -1)

    written = "&written" in tokens
    writable = "&writable" in tokens

    return ObjectTags(
        raw_description=raw_desc,
        base_name=base_name,
        inline_tags=tuple(dict.fromkeys(inline_tags)),
        biomes=(),
        floor_hugging=floor_hugging,
        wall_layer=wall_layer,
        max_pickup_age=max_pickup,
        apocalypse_trigger=raw_desc.startswith("The Apocalypse"),
        monument_step="monumentStep" in tokens,
        monument_done="monumentDone" in tokens,
        monument_call="monumentCall" in tokens,
        become_use_target=become_use,
        var_is_numeral="+varNumeral" in tokens,
        use_var_serial_numbers=any(tok.startswith("+varSerialNumber") for tok in tokens),
        yum_parent_id=match_int_tag(_YUM_PARENT_RE, raw_desc, -1),
        road_parent_id=match_int_tag(_ROAD_PARENT_RE, raw_desc, -1),
        alcohol=match_int_tag(_ALCOHOL_RE, raw_desc, 0),
        written=written,
        writable=writable,
        may_have_metadata=written or writable,
        force_biome=match_int_tag(_FORCE_BIOME_RE, raw_desc, -1),
        normal_only="+normalOnly" in tokens,
        never_drop="+neverDrop" in tokens,
        hungry_work_cost=match_int_tag(_HUNGRY_WORK_RE, raw_desc, 0),
        can_fly="+fly" in tokens,
        use_on_contained="+useOnContained" in tokens,
        cont_tags=tuple(sorted(tok for tok in tokens if _CONT_TAG_RE.match(tok))),
    )


def parse_slots_section(lines: list[str], idx: int, obj_id: int) -> SlotsSection:
    slots_line = require_line(lines, idx, "numSlots")
    slot_time_stretch = 1.0
    if "#" in slots_line:
        left_s, right_s = slots_line.split("#", 1)
        num_slots = int(after_eq(left_s))
        if "timeStretch=" in right_s:
            slot_time_stretch = float(after_eq(right_s))
    else:
        num_slots = int(after_eq(slots_line))
    if num_slots < 0:
        raise ValueError(f"Negative numSlots={num_slots} in object {obj_id}")
    idx += 1

    slot_size = float(after_eq(require_line(lines, idx, "slotSize")))
    idx += 1

    slots_locked = False
    if idx < len(lines) and lines[idx].startswith("slotsLocked="):
        slots_locked = int(after_eq(lines[idx])) != 0
        idx += 1

    slots: list[ObjectSlot] = []
    has_truncated_slot_parent = False
    for slot_i in range(num_slots):
        s_line = require_line(lines, idx, f"slot[{slot_i}]")
        idx += 1
        pos_part, rest_s = s_line.split(",vert=", 1)
        sx_s, sy_s = after_eq(pos_part).split(",", 1)
        vert_s, parent_s = rest_s.split(",parent=", 1)
        parent_trimmed = parent_s.strip()
        if not parent_trimmed:
            has_truncated_slot_parent = True
            parent_layer = -1
        else:
            parent_layer = int(parent_trimmed)
        slots.append(
            ObjectSlot(
                x=float(sx_s),
                y=float(sy_s),
                vertical=int(vert_s) != 0,
                parent_layer=parent_layer,
            )
        )

    return SlotsSection(
        next_idx=idx,
        num_slots=num_slots,
        slot_size=slot_size,
        slot_time_stretch=slot_time_stretch,
        slots_locked=slots_locked,
        slots=tuple(slots),
        has_truncated_slot_parent=has_truncated_slot_parent,
    )


def parse_sprites_and_tail(lines: list[str], idx: int, obj_id: int) -> SpritesTailSection:
    num_sprites = int(after_eq(require_line(lines, idx, "numSprites")))
    if num_sprites < 0:
        raise ValueError(f"Negative numSprites={num_sprites} in object {obj_id}")
    idx += 1

    raw_layers: list[dict[str, object]] = []
    for lay_i in range(num_sprites):
        spr_id = int(after_eq(require_line(lines, idx, f"sprite[{lay_i}].id")))
        idx += 1
        px_s, py_s = after_eq(require_line(lines, idx, f"sprite[{lay_i}].pos")).split(",", 1)
        idx += 1
        rot = float(after_eq(require_line(lines, idx, f"sprite[{lay_i}].rot")))
        idx += 1
        h_flip = int(after_eq(require_line(lines, idx, f"sprite[{lay_i}].hFlip"))) != 0
        idx += 1
        cr_s, cg_s, cb_s = after_eq(require_line(lines, idx, f"sprite[{lay_i}].color")).split(
            ",", 2
        )
        idx += 1
        as_s, ae_s = after_eq(require_line(lines, idx, f"sprite[{lay_i}].ageRange")).split(",", 1)
        idx += 1
        parent = int(after_eq(require_line(lines, idx, f"sprite[{lay_i}].parent")))
        idx += 1
        kv_inv = kv_ints(require_line(lines, idx, f"sprite[{lay_i}].invis"))
        idx += 1
        invis_cont = 0
        if idx < len(lines) and lines[idx].startswith("invisCont="):
            invis_cont = int(after_eq(lines[idx]))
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
    if idx < len(lines) and lines[idx].startswith("spritesDrawnBehind="):
        behind_player = parse_sparse_indices(lines[idx], "spritesDrawnBehind", num_sprites)
        idx += 1

    additive_blend = [False] * num_sprites
    if idx < len(lines) and lines[idx].startswith("spritesAdditiveBlend="):
        additive_blend = parse_sparse_indices(lines[idx], "spritesAdditiveBlend", num_sprites)
        idx += 1

    body_part_indices: dict[str, tuple[int, ...]] = {
        "headIndex": (),
        "bodyIndex": (),
        "backFootIndex": (),
        "frontFootIndex": (),
    }
    for key in ("headIndex", "bodyIndex", "backFootIndex", "frontFootIndex"):
        if idx < len(lines) and lines[idx].startswith(f"{key}="):
            rhs = after_eq(lines[idx]).strip()
            if rhs and rhs != "-1":
                parsed_idxs: list[int] = []
                for tok in rhs.split(","):
                    tok_s = tok.strip()
                    if not tok_s:
                        continue
                    v = int(tok_s)
                    if 0 <= v < num_sprites:
                        parsed_idxs.append(v)
                body_part_indices[key] = tuple(parsed_idxs)
            idx += 1

    num_uses = 1
    use_chance = 1.0
    use_vanish = [False] * num_sprites
    use_appear = [False] * num_sprites
    if idx < len(lines) and lines[idx].startswith("numUses="):
        uses_rhs = after_eq(lines[idx])
        if "," in uses_rhs:
            u_s, c_s = uses_rhs.split(",", 1)
            num_uses = int(u_s)
            use_chance = float(c_s)
        else:
            num_uses = int(uses_rhs)
        idx += 1
        if idx < len(lines) and lines[idx].startswith("useVanishIndex="):
            use_vanish = parse_sparse_indices(lines[idx], "useVanishIndex", num_sprites)
            idx += 1
        if idx < len(lines) and lines[idx].startswith("useAppearIndex="):
            use_appear = parse_sparse_indices(lines[idx], "useAppearIndex", num_sprites)
            idx += 1

    cached_height = -1
    if idx < len(lines) and lines[idx].startswith("pixHeight="):
        cached_height = int(after_eq(lines[idx]))
        idx += 1

    author_tag: str | None = None
    if idx < len(lines) and lines[idx].startswith("author="):
        author_val = after_eq(lines[idx]).strip()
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

    return SpritesTailSection(
        layers=tuple(layers),
        head_indices=body_part_indices["headIndex"],
        body_indices=body_part_indices["bodyIndex"],
        back_foot_indices=body_part_indices["backFootIndex"],
        front_foot_indices=body_part_indices["frontFootIndex"],
        num_uses=num_uses,
        use_chance=use_chance,
        cached_height=cached_height,
        author_tag=author_tag,
    )
