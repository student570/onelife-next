"""Parser for OneLifeData7/categories/*.txt matching categoryBank.cpp semantics."""

from __future__ import annotations

from pathlib import Path

from onelife_schema.assets import CategoryDef


def parse_category_txt(text: str) -> CategoryDef:
    """Parse one categories/<id>.txt payload matching categoryBank.cpp lines 91-152."""
    lines = text.split("\n")
    if len(lines) < 2:
        raise ValueError("Category file has fewer than 2 lines")

    idx = 0
    if not lines[idx].startswith("parentID="):
        raise ValueError(f"Expected parentID= line, got {lines[idx]!r}")
    parent_id = int(lines[idx].split("=", 1)[1].strip())
    idx += 1

    is_pattern = False
    is_probability_set = False
    if idx < len(lines) and "pattern" in lines[idx]:
        is_pattern = True
        idx += 1
    elif idx < len(lines) and "probSet" in lines[idx]:
        is_probability_set = True
        idx += 1

    if idx >= len(lines) or not lines[idx].startswith("numObjects="):
        raise ValueError(f"Expected numObjects= line at index {idx}")
    num_objects = int(lines[idx].split("=", 1)[1].strip())
    idx += 1

    object_ids: list[int] = []
    object_weights: list[float] = []
    for _ in range(num_objects):
        if idx >= len(lines):
            break
        row = lines[idx].strip()
        idx += 1
        if not row:
            continue
        parts = row.split()
        obj_id = int(parts[0])
        weight = float(parts[1]) if (is_probability_set and len(parts) >= 2) else 0.0
        if obj_id > 0:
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

    for txt_path in sorted(cat_dir.glob("*.txt")):
        try:
            cat = parse_category_txt(txt_path.read_text(encoding="utf-8"))
        except (ValueError, IndexError) as exc:
            errors.append(f"Failed to parse category {txt_path.name}: {exc}")
            continue
        categories[cat.parent_id] = cat
        for obj_id in cat.object_ids:
            reverse_map.setdefault(obj_id, []).append(cat.parent_id)

    return categories, reverse_map, errors
