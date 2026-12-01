"""Object semantic expander matching objectBank.cpp useDummy, variableDummy, and useVis."""

from __future__ import annotations

import math
import re

import msgspec
from onelife_schema.assets import ObjectDef, ObjectTags

_VAR_NUM_RE = re.compile(r"\$(\d+)")


def compute_use_dummy_hidden_layers(parent: ObjectDef, uses_remaining: int) -> tuple[int, ...]:
    """Compute hidden layer indices matching objectBank.cpp setupSpriteUseVis() lines 2978-3123."""
    num_layers = len(parent.layers)
    skip = [False] * num_layers
    num_uses = parent.num_uses

    if num_uses == uses_remaining:
        for s, lay in enumerate(parent.layers):
            if lay.use_appear:
                skip[s] = True
        return tuple(i for i, flag in enumerate(skip) if flag)

    if uses_remaining == 0:
        for s, lay in enumerate(parent.layers):
            if lay.use_vanish:
                skip[s] = True
        return tuple(i for i, flag in enumerate(skip) if flag)

    vanishing_indices = [s for s, lay in enumerate(parent.layers) if lay.use_vanish]
    appearing_indices = [s for s, lay in enumerate(parent.layers) if lay.use_appear]

    for s in appearing_indices:
        skip[s] = True

    num_vanish = len(vanishing_indices)
    if num_vanish > 0 and num_uses > 0:
        num_left = (uses_remaining * num_vanish) // num_uses
        num_in_last = num_vanish // num_uses
        num_in_first = ((num_uses - 1) * num_vanish) // num_uses
        if num_in_last == 0:
            num_left += 1
            num_in_first += 1
        num_left = min(num_left, num_vanish)
        num_in_first = min(num_in_first, num_vanish)
        if num_in_first == num_vanish and num_left > 1:
            num_left -= 1
        for v in range(num_left, num_vanish):
            skip[vanishing_indices[v]] = True

    num_appear = len(appearing_indices)
    if num_appear > 0 and num_uses > 0:
        num_invis_left = min(
            math.floor((uses_remaining * num_appear) / float(num_uses) + 0.5),
            num_appear,
        )
        for v in range(max(0, num_appear - num_invis_left)):
            skip[appearing_indices[v]] = False

    return tuple(i for i, flag in enumerate(skip) if flag)


def _var_alpha_label(number: int) -> str:
    """Match objectBank.cpp getVarObjectLabel(1 -> '- A', 27 -> '- AA')."""
    n = number - 1
    if n == 0:
        return "- A"
    digits: list[str] = []
    while n > 0:
        d = n % 26
        digits.append(chr(ord("A") + d))
        n -= d
        if n == 26:
            digits.append("A")
        n = n // 26 - 1
    if not digits:
        digits.append("A")
    return "- " + "".join(reversed(digits))


def _var_numeral_label(number: int, max_val: int) -> str:
    """Match objectBank.cpp getVarObjectNumeral()."""
    if max_val < 10 or max_val >= 100000:
        return f"- {number}"
    width = len(str(max_val))
    return f"- {number:0{width}d}"


def expand_objects(authored: dict[int, ObjectDef]) -> dict[int, ObjectDef]:
    """Synthesize useDummy and variableDummy objects matching objectBank.cpp lines 2332-2550."""
    expanded: dict[int, ObjectDef] = dict(authored)
    next_id = (max(expanded) + 1) if expanded else 1

    for main_id in sorted(authored):
        parent = expanded[main_id]
        if parent.num_uses <= 1:
            continue

        num_dummy = parent.num_uses - 1
        dummy_ids: list[int] = []
        for d in range(1, num_dummy + 1):
            dummy_id = next_id
            next_id += 1
            dummy_ids.append(dummy_id)

            new_desc = f"{parent.tags.raw_description}# use {d}"
            new_tags = msgspec.structs.replace(
                parent.tags,
                raw_description=new_desc,
                base_name=new_desc.split("#", 1)[0].strip(),
            )
            clear_creation = parent.creation_sound_initial_only and d != 1
            dummy_obj = msgspec.structs.replace(
                parent,
                id=dummy_id,
                tags=new_tags,
                num_uses=0,
                map_chance=0.0,
                is_use_dummy=True,
                use_dummy_parent=main_id,
                use_dummy_index=d - 1,
                use_dummy_ids=(),
                creation_sound="" if clear_creation else parent.creation_sound,
            )
            expanded[dummy_id] = dummy_obj

        expanded[main_id] = msgspec.structs.replace(parent, use_dummy_ids=tuple(dummy_ids))

    for main_id in sorted(authored):
        parent = expanded[main_id]
        raw_desc = parent.tags.raw_description
        match = _VAR_NUM_RE.search(raw_desc)
        if match is None:
            continue
        num_var = int(match.group(1))
        if num_var < 2:
            continue

        token = f"${num_var}"
        hash_idx = raw_desc.find("#")
        var_hidden = hash_idx != -1 and hash_idx < match.start()
        numeric_label = parent.tags.var_is_numeral

        var_ids: list[int] = []
        for d in range(1, num_var + 1):
            dummy_id = next_id
            next_id += 1
            var_ids.append(dummy_id)

            sub = _var_numeral_label(d, num_var) if numeric_label else _var_alpha_label(d)
            new_desc = raw_desc.replace(token, sub, 1)
            new_tags = ObjectTags(
                raw_description=new_desc,
                base_name=new_desc.split("#", 1)[0].strip(),
                inline_tags=parent.tags.inline_tags,
                biomes=parent.tags.biomes,
                permanent=parent.tags.permanent,
                min_pickup_age=parent.tags.min_pickup_age,
                max_pickup_age=parent.tags.max_pickup_age,
                no_flip=parent.tags.no_flip,
                side_access=parent.tags.side_access,
                containable=parent.tags.containable,
                contain_size=parent.tags.contain_size,
                vert_slot_rot=parent.tags.vert_slot_rot,
                held_in_hand=parent.tags.held_in_hand,
                rideable=parent.tags.rideable,
                blocks_walking=parent.tags.blocks_walking,
                left_blocking_radius=parent.tags.left_blocking_radius,
                right_blocking_radius=parent.tags.right_blocking_radius,
                draw_behind_player=parent.tags.draw_behind_player,
                wall_layer=parent.tags.wall_layer,
                floor=parent.tags.floor,
                floor_hugging=parent.tags.floor_hugging,
                home_marker=parent.tags.home_marker,
                death_marker=parent.tags.death_marker,
                is_person=parent.tags.is_person,
                race=parent.tags.race,
                person_no_spawn=parent.tags.person_no_spawn,
                male=parent.tags.male,
                apocalypse_trigger=parent.tags.apocalypse_trigger,
                monument_step=parent.tags.monument_step,
                monument_done=parent.tags.monument_done,
                monument_call=parent.tags.monument_call,
                become_use_target=parent.tags.become_use_target,
                var_is_numeral=parent.tags.var_is_numeral,
                use_var_serial_numbers=parent.tags.use_var_serial_numbers,
                is_variable_hidden=var_hidden,
            )
            expanded[dummy_id] = msgspec.structs.replace(
                parent,
                id=dummy_id,
                tags=new_tags,
                is_variable_dummy=True,
                variable_dummy_parent=main_id,
                variable_dummy_index=d - 1,
                variable_dummy_ids=(),
            )

        expanded[main_id] = msgspec.structs.replace(parent, variable_dummy_ids=tuple(var_ids))

    return expanded
