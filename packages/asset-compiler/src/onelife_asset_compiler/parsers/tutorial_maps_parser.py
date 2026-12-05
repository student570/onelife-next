"""Parser for OneLifeData7 `tutorialMaps/*.txt` files."""

from __future__ import annotations

from pathlib import Path

from onelife_schema.bundles import TutorialTileSpec


def _parse_object_spec(spec: str, path: Path, line_no: int) -> tuple[int, tuple[int, ...]]:
    parts = spec.split(",")
    if not parts or any(not part for part in parts):
        raise ValueError(f"{path}:{line_no}: invalid object_spec {spec!r}")
    try:
        ids = [int(part) for part in parts]
    except ValueError as exc:
        raise ValueError(f"{path}:{line_no}: non-integer object_spec {spec!r}") from exc
    return ids[0], tuple(ids[1:])


def parse_tutorial_map_file(path: Path) -> tuple[TutorialTileSpec, ...]:
    """Parse a single tutorial map `.txt` file into `TutorialTileSpec` entries.

    Each non-empty line must have 5 whitespace-separated columns:
        `x y biome floor_id object_spec`
    where `object_spec` is either `<oid>` or comma-separated `<oid>,<c1>,<c2>,...`.
    Negative biome values (e.g. `-1` in `tutorial1.txt`) are clamped to `0` to
    prevent uint8 underflow on the client/server biome grid.
    """
    tiles: list[TutorialTileSpec] = []
    raw_text = path.read_text(encoding="utf-8")
    for line_no, raw_line in enumerate(raw_text.splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue
        tokens = line.split()
        if len(tokens) != 5:
            raise ValueError(
                f"{path}:{line_no}: expected 5 columns (x y biome floor_id object_spec), "
                f"got {len(tokens)}"
            )
        try:
            x = int(tokens[0])
            y = int(tokens[1])
            raw_biome = int(tokens[2])
            floor_id = int(tokens[3])
        except ValueError as exc:
            raise ValueError(f"{path}:{line_no}: non-integer coordinate/biome/floor") from exc
        biome = max(0, raw_biome)
        object_id, contained_ids = _parse_object_spec(tokens[4], path, line_no)
        tiles.append(
            TutorialTileSpec(
                x=x,
                y=y,
                biome=biome,
                floor_id=floor_id,
                object_id=object_id,
                contained_ids=contained_ids,
            )
        )
    return tuple(tiles)


def load_tutorial_maps(data_dir: Path) -> dict[str, tuple[TutorialTileSpec, ...]]:
    """Load all `tutorialMaps/*.txt` files under `data_dir`, keyed by stem."""
    maps_dir = data_dir / "tutorialMaps"
    if not maps_dir.is_dir():
        return {}
    result: dict[str, tuple[TutorialTileSpec, ...]] = {}
    for map_path in sorted(maps_dir.glob("*.txt"), key=lambda p: p.name):
        if map_path.is_file():
            result[map_path.stem] = parse_tutorial_map_file(map_path)
    return result
