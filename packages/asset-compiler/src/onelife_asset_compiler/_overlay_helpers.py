"""Shared asset overlay path resolution and HD sprite scale validation helpers."""

from __future__ import annotations

from pathlib import Path

DEFAULT_HD_SCALE_REL_TOL = 0.01
DEFAULT_HD_SCALE_PX_TOL = 2.0


def resolve_sprite_hd_path(
    data_dir: Path,
    sprite_id: int,
    *,
    art_overlay_dir: Path | None = None,
    sprites_hd_dir: Path | None = None,
) -> Path | None:
    """Resolve the highest-priority HD PNG for `sprite_id` without mutating `data_dir`.

    Priority order:
    1. `<sprites_hd_dir>/<id>.png` (or `<sprites_hd_dir>/sprites_hd/<id>.png`)
    2. `<art_overlay_dir>/sprites_hd/<id>.png`
    3. `<data_dir>/sprites_hd/<id>.png`
    """
    filename = f"{sprite_id}.png"
    if sprites_hd_dir is not None:
        direct = sprites_hd_dir / filename
        if direct.is_file():
            return direct
        nested = sprites_hd_dir / "sprites_hd" / filename
        if nested.is_file():
            return nested

    if art_overlay_dir is not None:
        overlay_hd = art_overlay_dir / "sprites_hd" / filename
        if overlay_hd.is_file():
            return overlay_hd

    data_hd = data_dir / "sprites_hd" / filename
    if data_hd.is_file():
        return data_hd
    return None


def resolve_sprite_source(
    data_dir: Path,
    sprite_id: int,
    *,
    art_overlay_dir: Path | None = None,
    sprites_hd_dir: Path | None = None,
) -> tuple[Path, str]:
    """Resolve active sprite raster path and source kind (`sprites_hd` or `sprites_tga`)."""
    hd_path = resolve_sprite_hd_path(
        data_dir,
        sprite_id,
        art_overlay_dir=art_overlay_dir,
        sprites_hd_dir=sprites_hd_dir,
    )
    if hd_path is not None:
        return hd_path, "sprites_hd"
    return data_dir / "sprites" / f"{sprite_id}.tga", "sprites_tga"


def compute_uniform_hd_scale(
    sprite_id: int,
    hd_size: tuple[int, int],
    tga_size: tuple[int, int],
    *,
    rel_tol: float = DEFAULT_HD_SCALE_REL_TOL,
    px_tol: float = DEFAULT_HD_SCALE_PX_TOL,
) -> float:
    """Compute uniform HD scale factor and reject stretched non-proportional sprites.

    Allows rounding error within `rel_tol` (default 1%) or `px_tol` (default 2px).
    """
    hd_w, hd_h = hd_size
    tga_w, tga_h = tga_size
    if hd_w <= 0 or hd_h <= 0 or tga_w <= 0 or tga_h <= 0:
        raise ValueError(
            f"Sprite {sprite_id} has non-positive dimensions: hd={hd_w}x{hd_h}, tga={tga_w}x{tga_h}"
        )

    scale_x = hd_w / float(tga_w)
    scale_y = hd_h / float(tga_h)
    max_scale = max(scale_x, scale_y)
    rel_diff = abs(scale_x - scale_y) / max_scale
    px_diff_h = abs(hd_h - tga_h * scale_x)
    px_diff_w = abs(hd_w - tga_w * scale_y)

    if rel_diff > rel_tol and (px_diff_h > px_tol or px_diff_w > px_tol):
        raise ValueError(
            f"Sprite {sprite_id} HD PNG ({hd_w}x{hd_h}) is not proportionally scaled "
            f"relative to TGA ({tga_w}x{tga_h}): "
            f"scale_x={scale_x:.4f}, scale_y={scale_y:.4f} (rel_diff={rel_diff:.2%})"
        )

    return (scale_x + scale_y) * 0.5


def collect_ground_sources(
    data_dir: Path,
    *,
    art_overlay_dir: Path | None = None,
) -> dict[str, Path]:
    """Collect ground texture sources keyed by filename stem.

    Priority (highest wins):
    1. `<art_overlay_dir>/ground/*.png`
    2. `<art_overlay_dir>/ground/*.tga`
    3. `<data_dir>/ground/*.png`
    4. `<data_dir>/ground/*.tga`
    """
    sources: dict[str, Path] = {}
    search_dirs: list[Path] = [data_dir / "ground"]
    if art_overlay_dir is not None:
        search_dirs.append(art_overlay_dir / "ground")

    for ground_dir in search_dirs:
        if not ground_dir.is_dir():
            continue
        for ext in ("*.tga", "*.png"):
            for path in sorted(ground_dir.glob(ext)):
                if path.is_file():
                    sources[path.stem] = path

    return dict(sorted(sources.items()))


def collect_music_sources(
    data_dir: Path,
    *,
    art_overlay_dir: Path | None = None,
) -> tuple[dict[str, Path], bool]:
    """Collect `*.ogg` music tracks from `data_dir/music` and optional `art_overlay_dir/music`."""
    sources: dict[str, Path] = {}
    has_music_dir = False
    search_dirs: list[Path] = [data_dir / "music"]
    if art_overlay_dir is not None:
        search_dirs.append(art_overlay_dir / "music")

    for music_dir in search_dirs:
        if not music_dir.is_dir():
            continue
        has_music_dir = True
        for path in sorted(music_dir.glob("*.ogg")):
            if path.is_file():
                sources[path.stem] = path

    return dict(sorted(sources.items())), has_music_dir


def resolve_redraw_manifest_path(
    data_dir: Path,
    *,
    art_overlay_dir: Path | None = None,
) -> Path | None:
    """Resolve optional `redraw_manifest.csv` from overlay dir or `data_dir/art/`."""
    candidates: list[Path] = []
    if art_overlay_dir is not None:
        candidates.append(art_overlay_dir / "redraw_manifest.csv")
        candidates.append(art_overlay_dir / "art" / "redraw_manifest.csv")
    candidates.append(data_dir / "art" / "redraw_manifest.csv")
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None
