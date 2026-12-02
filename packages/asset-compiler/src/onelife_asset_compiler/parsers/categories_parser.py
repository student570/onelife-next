"""Parser for OneLifeData7/categories/*.txt matching categoryBank.cpp semantics."""

from __future__ import annotations

import math
from pathlib import Path

from onelife_schema.assets import CategoryDef


def parse_category_txt(text: str) -> CategoryDef:
    """Parse one categories/<id>.txt payload matching categoryBank.cpp lines 91-152."""
    lines = text.splitlines()
    if len(lines) < 2:
        raise ValueError("Category file has fewer than 2 lines")

    idx = 0
    if not lines[idx].startswith("parentID="):
        raise ValueError(f"Expected parentID= line, got {lines[idx]!r}")
    parent_id = int(lines[idx].split("=", 1)[1].strip())
    idx += 1

    is_pattern = False
    is_probability_set = False
    if idx < len(lines) and lines[idx].strip() == "pattern":
        is_pattern = True
        idx += 1
    elif idx < len(lines) and lines[idx].strip() == "probSet":
        is_probability_set = True
        idx += 1

    if idx >= len(lines) or not lines[idx].startswith("numObjects="):
        raise ValueError(f"Expected numObjects= line at index {idx}")
    num_objects = int(lines[idx].split("=", 1)[1].strip())
    if num_objects < 0:
        raise ValueError(f"Negative numObjects={num_objects} in category {parent_id}")
    idx += 1

    object_ids: list[int] = []
    object_weights: list[float] = []
    parsed_rows = 0
    while parsed_rows < num_objects:
        if idx >= len(lines):
            raise ValueError(
                f"Category {parent_id} truncated: expected {num_objects} objects, got {parsed_rows}"
            )
        row = lines[idx].strip()
        idx += 1
        if not row:
            continue
        parsed_rows += 1
        parts = row.split()
        obj_id = int(parts[0])
        if is_probability_set:
            if len(parts) < 2:
                raise ValueError(
                    f"probSet category {parent_id} entry {obj_id} missing probability weight"
                )
            weight = float(parts[1])
            if not math.isfinite(weight) or weight < 0.0:
                raise ValueError(
                    f"probSet category {parent_id} entry {obj_id} has invalid weight {weight}"
                )
        else:
            weight = 0.0
        if obj_id > 0 or (obj_id == 0 and (is_pattern or is_probability_set)):
            object_ids.append(obj_id)
            object_weights.append(weight)

    return CategoryDef(
        parent_id=parent_id,
        is_pattern=is_pattern,
        is_probability_set=is_probability_set,
        object_ids=tuple(object_ids),
        object_weights=tuple(object_weights),
    )


def load_all_categories(
    data_dir: Path,
) -> tuple[dict[int, CategoryDef], dict[int, list[int]], list[str]]:
    """Load all categories/*.txt and build reverse object->categoryIDs map."""
    cat_dir = data_dir / "categories"
    categories: dict[int, CategoryDef] = {}
    reverse_map: dict[int, list[int]] = {}
    errors: list[str] = []

    if not cat_dir.is_dir():
        errors.append(f"Missing categories directory: {cat_dir}")
        return categories, reverse_map, errors

    for txt_path in sorted(cat_dir.glob("*.txt")):
        try:
            cat = parse_category_txt(txt_path.read_text(encoding="utf-8"))
        except (ValueError, IndexError, UnicodeDecodeError, OSError) as exc:
            errors.append(f"Failed to parse category {txt_path.name}: {exc}")
            continue
        if cat.parent_id in categories:
            errors.append(f"Duplicate category parent_id {cat.parent_id} in {txt_path.name}")
            continue
        categories[cat.parent_id] = cat

    for parent_id in sorted(categories):
        cat = categories[parent_id]
        for obj_id in dict.fromkeys(cat.object_ids):
            if obj_id > 0:
                reverse_map.setdefault(obj_id, []).append(parent_id)

    return categories, reverse_map, errors
