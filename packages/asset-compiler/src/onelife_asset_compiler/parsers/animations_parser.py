"""Parser for OneLifeData7/animations/*.txt matching animationBank.cpp semantics."""

from __future__ import annotations

import re
from pathlib import Path

from onelife_schema.assets import AnimationDef, AnimationSound, AnimationTrack

_OFFSET_RE = re.compile(r"^\s*offset=\(([^,]+),([^)]+)\)\s*$")
_SPRITE_PARAM_RE = re.compile(
    r"^\s*animParam="
    r"(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+"
    r"\(([^,]+),([^)]+)\)\s+"
    r"(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+"
    r"(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s*$"
)
_SLOT_PARAM_RE = re.compile(
    r"^\s*animParam=(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s*$"
)


def _parse_track(lines: list[str], idx: int, is_slot: bool) -> tuple[AnimationTrack, int]:
    offset_x = 0.0
    offset_y = 0.0
    start_pause = 0.0

    if idx < len(lines) and lines[idx].strip().startswith("offset="):
        m_off = _OFFSET_RE.match(lines[idx])
        if m_off is None:
            raise ValueError(f"Malformed offset line: {lines[idx]!r}")
        offset_x = float(m_off.group(1))
        offset_y = float(m_off.group(2))
        idx += 1

    if idx < len(lines) and lines[idx].strip().startswith("startPause="):
        start_pause = float(lines[idx].split("=", 1)[1].strip())
        idx += 1

    if idx >= len(lines):
        raise ValueError("Unexpected EOF while parsing animParam")

    line = lines[idx]
    idx += 1

    if is_slot:
        m_slot = _SLOT_PARAM_RE.match(line)
        if m_slot is not None:
            v = [float(m_slot.group(g)) for g in range(1, 9)]
            return (
                AnimationTrack(
                    offset_x=offset_x,
                    offset_y=offset_y,
                    start_pause_sec=start_pause,
                    x_osc_per_sec=v[0],
                    x_amp=v[1],
                    x_phase=v[2],
                    y_osc_per_sec=v[3],
                    y_amp=v[4],
                    y_phase=v[5],
                    rot_center_x=0.0,
                    rot_center_y=0.0,
                    rot_per_sec=0.0,
                    rot_phase=0.0,
                    rock_osc_per_sec=0.0,
                    rock_amp=0.0,
                    rock_phase=0.0,
                    duration_sec=v[6],
                    pause_sec=v[7],
                    fade_osc_per_sec=0.0,
                    fade_hardness=0.0,
                    fade_min=0.0,
                    fade_max=1.0,
                    fade_phase=0.0,
                ),
                idx,
            )

    m_param = _SPRITE_PARAM_RE.match(line)
    if m_param is None:
        raise ValueError(f"Malformed animParam line: {line!r}")

    vals = [float(m_param.group(g)) for g in range(1, 21)]
    track = AnimationTrack(
        offset_x=offset_x,
        offset_y=offset_y,
        start_pause_sec=start_pause,
        x_osc_per_sec=vals[0],
        x_amp=vals[1],
        x_phase=vals[2],
        y_osc_per_sec=vals[3],
        y_amp=vals[4],
        y_phase=vals[5],
        rot_center_x=vals[6],
        rot_center_y=vals[7],
        rot_per_sec=vals[8],
        rot_phase=vals[9],
        rock_osc_per_sec=vals[10],
        rock_amp=vals[11],
        rock_phase=vals[12],
        duration_sec=vals[13],
        pause_sec=vals[14],
        fade_osc_per_sec=vals[15],
        fade_hardness=vals[16],
        fade_min=vals[17],
        fade_max=vals[18],
        fade_phase=vals[19],
    )
    return track, idx


def parse_animation_txt(text: str) -> AnimationDef:
    """Parse one animations/<id>_<type>.txt file matching animationBank.cpp lines 180-455."""
    lines = text.splitlines()
    if len(lines) <= 4:
        raise ValueError("Animation file has <= 4 lines")

    idx = 0
    object_id = int(lines[idx].split("=", 1)[1].strip())
    idx += 1

    type_line = lines[idx].strip()
    extra_index = -1
    if ":" in type_line:
        type_part, rest = type_line.split(":", 1)
        anim_type = int(type_part.split("=", 1)[1])
        extra_str, phase_part = rest.split(",", 1)
        extra_index = int(extra_str)
        rand_start_phase = int(phase_part.split("=", 1)[1]) != 0
    else:
        type_part, phase_part = type_line.split(",", 1)
        anim_type = int(type_part.split("=", 1)[1])
        rand_start_phase = int(phase_part.split("=", 1)[1]) != 0
    idx += 1

    force_zero_start = False
    if idx < len(lines) and lines[idx].startswith("forceZeroStart="):
        force_zero_start = int(lines[idx].split("=", 1)[1].strip()) != 0
        idx += 1

    num_sounds = 0
    if idx < len(lines) and lines[idx].startswith("numSounds="):
        num_sounds = int(lines[idx].split("=", 1)[1].strip())
        if num_sounds < 0:
            raise ValueError(f"Negative numSounds={num_sounds} in animation {object_id}")
        idx += 1

    sounds: list[AnimationSound] = []
    for snd_i in range(num_sounds):
        if idx >= len(lines):
            raise ValueError(f"Unexpected EOF while parsing soundParam[{snd_i}]")
        line = lines[idx]
        idx += 1
        payload = line[len("soundParam=") :] if line.startswith("soundParam=") else line
        parts = payload.split()
        if len(parts) < 5:
            raise ValueError(f"Malformed soundParam line (expected >= 5 fields): {line!r}")
        sounds.append(
            AnimationSound(
                sound_spec=parts[0],
                repeat_per_sec=float(parts[1]),
                repeat_phase=float(parts[2]),
                age_start=float(parts[3]),
                age_end=float(parts[4]),
                footstep=int(parts[5]) if len(parts) >= 6 else 0,
            )
        )

    if idx >= len(lines):
        raise ValueError("Unexpected EOF while reading numSprites")
    num_sprites = int(lines[idx].split("=", 1)[1].strip())
    if num_sprites < 0:
        raise ValueError(f"Negative numSprites={num_sprites} in animation {object_id}")
    idx += 1
    if idx >= len(lines):
        raise ValueError("Unexpected EOF while reading numSlots")
    num_slots = int(lines[idx].split("=", 1)[1].strip())
    if num_slots < 0:
        raise ValueError(f"Negative numSlots={num_slots} in animation {object_id}")
    idx += 1

    sprite_tracks: list[AnimationTrack] = []
    for spr_i in range(num_sprites):
        if idx >= len(lines):
            raise ValueError(f"Unexpected EOF while parsing sprite track {spr_i}/{num_sprites}")
        track, idx = _parse_track(lines, idx, is_slot=False)
        sprite_tracks.append(track)

    slot_tracks: list[AnimationTrack] = []
    for slot_i in range(num_slots):
        if idx >= len(lines):
            raise ValueError(f"Unexpected EOF while parsing slot track {slot_i}/{num_slots}")
        track, idx = _parse_track(lines, idx, is_slot=True)
        slot_tracks.append(track)

    author_tag = ""
    while idx < len(lines):
        trailing = lines[idx].strip()
        idx += 1
        if not trailing:
            continue
        if trailing.startswith("author="):
            author_tag = trailing.split("=", 1)[1].strip()
            break

    return AnimationDef(
        object_id=object_id,
        anim_type=anim_type,
        extra_index=extra_index,
        random_start_phase=rand_start_phase,
        force_zero_start=force_zero_start,
        sounds=tuple(sounds),
        sprite_tracks=tuple(sprite_tracks),
        slot_tracks=tuple(slot_tracks),
        author_tag=author_tag,
    )


def load_all_animations(data_dir: Path) -> tuple[list[AnimationDef], list[str]]:
    """Load all animations/*.txt files."""
    anim_dir = data_dir / "animations"
    anims: list[AnimationDef] = []
    errors: list[str] = []

    if not anim_dir.is_dir():
        errors.append(f"Missing animations directory: {anim_dir}")
        return anims, errors

    seen_keys: dict[tuple[int, int, int], str] = {}
    for txt_path in sorted(anim_dir.glob("*.txt")):
        try:
            anim = parse_animation_txt(txt_path.read_text(encoding="utf-8"))
        except (ValueError, IndexError, UnicodeDecodeError, OSError) as exc:
            errors.append(f"Failed to parse animation {txt_path.name}: {exc}")
            continue
        key = (anim.object_id, anim.anim_type, anim.extra_index)
        prev = seen_keys.get(key)
        if prev is not None:
            errors.append(f"Duplicate animation key {key} between {prev} and {txt_path.name}")
            continue
        seen_keys[key] = txt_path.name
        anims.append(anim)

    return anims, errors
