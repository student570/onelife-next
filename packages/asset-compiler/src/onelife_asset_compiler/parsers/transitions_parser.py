"""Parser for OneLifeData7/transitions/*.txt matching transitionBank.cpp semantics."""

from __future__ import annotations

import re
from pathlib import Path

from onelife_schema.assets import TransitionRule

_FILENAME_RE = re.compile(r"^(-?\d+)_(-?\d+)(_LA)?(_LT|_L)?\.txt$")


def parse_transition_file(filename: str, text: str) -> TransitionRule:
    """Parse one transitions/<actor>_<target>[_LA][_LT|_L].txt file."""
    match = _FILENAME_RE.match(filename)
    if match is None:
        raise ValueError(f"Invalid transition filename: {filename}")

    actor = int(match.group(1))
    target = int(match.group(2))
    if target == -2:
        raise ValueError(f"Transition target cannot be sentinel -2 in filename: {filename}")

    last_use_actor = match.group(3) is not None
    last_use_target = match.group(4) is not None

    parts = text.splitlines()
    if not parts or not parts[0].strip():
        raise ValueError(f"Empty transition payload: {filename}")

    fields = parts[0].split()
    if len(fields) < 2:
        raise ValueError(f"Transition payload has fewer than 2 fields ({len(fields)}): {filename}")

    new_actor = int(fields[0])
    new_target = int(fields[1])
    auto_decay_seconds = int(fields[2]) if len(fields) > 2 else 0
    actor_min_use_fraction = float(fields[3]) if len(fields) > 3 else 0.0
    target_min_use_fraction = float(fields[4]) if len(fields) > 4 else 0.0
    reverse_use_actor = (int(fields[5]) == 1) if len(fields) > 5 else False
    reverse_use_target = (int(fields[6]) == 1) if len(fields) > 6 else False
    move = int(fields[7]) if len(fields) > 7 else 0
    desired_move_dist = int(fields[8]) if len(fields) > 8 else 1
    no_use_actor = (int(fields[9]) == 1) if len(fields) > 9 else False
    no_use_target = (int(fields[10]) == 1) if len(fields) > 10 else False

    epoch_auto_decay = -auto_decay_seconds if auto_decay_seconds < 0 else 0

    comment_lines: list[str] = []
    author_tag: str | None = None
    for extra_line in parts[1:]:
        stripped = extra_line.strip()
        if not stripped:
            continue
        if stripped.startswith("author="):
            raw_author = stripped[len("author=") :].strip()
            if raw_author:
                author_tag = raw_author.split()[0]
        else:
            comment_lines.append(stripped)
    comment = "\n".join(comment_lines)

    return TransitionRule(
        actor=actor,
        target=target,
        new_actor=new_actor,
        new_target=new_target,
        auto_decay_seconds=auto_decay_seconds,
        epoch_auto_decay=epoch_auto_decay,
        actor_min_use_fraction=actor_min_use_fraction,
        target_min_use_fraction=target_min_use_fraction,
        reverse_use_actor=reverse_use_actor,
        reverse_use_target=reverse_use_target,
        no_use_actor=no_use_actor,
        no_use_target=no_use_target,
        last_use_actor=last_use_actor,
        last_use_target=last_use_target,
        move=move,
        desired_move_dist=desired_move_dist,
        comment=comment,
        author_tag=author_tag,
        source_kind="authored",
    )


def load_all_transitions(data_dir: Path) -> tuple[list[TransitionRule], list[str]]:
    """Load all authored transitions/*.txt records."""
    trans_dir = data_dir / "transitions"
    rules: list[TransitionRule] = []
    errors: list[str] = []

    if not trans_dir.is_dir():
        errors.append(f"Missing transitions directory: {trans_dir}")
        return rules, errors

    seen_keys: dict[tuple[int, int, bool, bool], str] = {}
    for txt_path in sorted(trans_dir.glob("*.txt")):
        try:
            rule = parse_transition_file(txt_path.name, txt_path.read_text(encoding="utf-8"))
        except (ValueError, IndexError, UnicodeDecodeError, OSError) as exc:
            errors.append(f"Failed to parse transition {txt_path.name}: {exc}")
            continue
        key = (rule.actor, rule.target, rule.last_use_actor, rule.last_use_target)
        prev = seen_keys.get(key)
        if prev is not None:
            errors.append(f"Conflicting transition key {key} between {prev} and {txt_path.name}")
            continue
        seen_keys[key] = txt_path.name
        rules.append(rule)

    return rules, errors
