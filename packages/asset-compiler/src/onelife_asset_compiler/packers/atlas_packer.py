"""Shelf-packed PNG texture atlas builder + lossless ground TGA/PNG converter."""

from __future__ import annotations

import shutil
from pathlib import Path

from onelife_schema.assets import AtlasEntry, SpriteMeta
from PIL import Image

from onelife_asset_compiler._overlay_helpers import (
    collect_ground_sources,
    compute_uniform_hd_scale,
    resolve_sprite_source,
)

ATLAS_SIZE = 2048
MAX_ATLAS_SIZE = 4096
PADDING = 8


def _resolve_sprite_path(
    data_dir: Path,
    sprite_id: int,
    *,
    art_overlay_dir: Path | None = None,
    sprites_hd_dir: Path | None = None,
) -> tuple[Path, str]:
    return resolve_sprite_source(
        data_dir,
        sprite_id,
        art_overlay_dir=art_overlay_dir,
        sprites_hd_dir=sprites_hd_dir,
    )


def _sanitize_multiplicative_tga(im: Image.Image) -> Image.Image:
    """Set RGB=(255, 255, 255) on fully transparent (alpha == 0) pixels to prevent dark halos."""
    _, _, _, alpha = im.split()
    zero_alpha_lut = [255 if i == 0 else 0 for i in range(256)]
    zero_alpha_mask = alpha.point(zero_alpha_lut)  # pyright: ignore[reportUnknownMemberType]
    white = Image.new("RGBA", im.size, (255, 255, 255, 0))
    try:
        return Image.composite(white, im, zero_alpha_mask)
    finally:
        white.close()


def _compute_sprite_scale(
    data_dir: Path,
    sprite_id: int,
    width: int,
    height: int,
    src_kind: str,
    meta: SpriteMeta,
) -> float:
    if src_kind != "sprites_hd":
        return 1.0
    tga_path = data_dir / "sprites" / f"{sprite_id}.tga"
    if tga_path.is_file():
        with Image.open(tga_path) as tga_probe:
            tga_size = tga_probe.size
        return compute_uniform_hd_scale(sprite_id, (width, height), tga_size)
    return meta.hd_scale if meta.hd_scale > 0.0 else 1.0


def _load_sprite_image(
    data_dir: Path,
    sprite_id: int,
    *,
    multiplicative_blend: bool = False,
    art_overlay_dir: Path | None = None,
    sprites_hd_dir: Path | None = None,
) -> tuple[Image.Image, str]:
    path, src_kind = _resolve_sprite_path(
        data_dir,
        sprite_id,
        art_overlay_dir=art_overlay_dir,
        sprites_hd_dir=sprites_hd_dir,
    )
    with Image.open(path) as raw_im:
        rgba = raw_im.convert("RGBA")
    if multiplicative_blend and src_kind == "sprites_tga":
        try:
            cleaned = _sanitize_multiplicative_tga(rgba)
        finally:
            rgba.close()
        return cleaned, src_kind
    return rgba, src_kind


def _save_png(im: Image.Image, dst_path: Path, *, optimize_png: bool) -> None:
    compress_level = 9 if optimize_png else 6
    im.save(dst_path, format="PNG", optimize=optimize_png, compress_level=compress_level)


def _convert_ground_textures(
    data_dir: Path,
    out_dir: Path,
    *,
    art_overlay_dir: Path | None = None,
    optimize_png: bool = False,
) -> dict[str, str]:
    """Convert ground_*.tga / ground_*.png (overlay-first) -> lossless RGBA ground_*.png."""
    ground_sources = collect_ground_sources(data_dir, art_overlay_dir=art_overlay_dir)
    ground_dst = out_dir / "ground"
    ground_textures: dict[str, str] = {}
    if not ground_sources:
        return ground_textures

    ground_dst.mkdir(parents=True, exist_ok=True)
    for stem, src_path in ground_sources.items():
        with Image.open(src_path) as raw_im:
            src_im = raw_im.convert("RGBA")
        try:
            png_name = f"{stem}.png"
            dst_path = ground_dst / png_name
            _save_png(src_im, dst_path, optimize_png=optimize_png)
            src_size = src_im.size
            src_bytes = src_im.tobytes()
        finally:
            src_im.close()

        # Verify pixel-for-pixel lossless equivalence
        with Image.open(dst_path) as raw_reloaded:
            reloaded = raw_reloaded.convert("RGBA")
        try:
            if reloaded.size != src_size or reloaded.tobytes() != src_bytes:
                raise ValueError(f"Lossless PNG verification failed for {src_path.name}")
        finally:
            reloaded.close()

        biome_key = stem.replace("ground_", "", 1)
        ground_textures[biome_key] = f"ground/{png_name}"

    return ground_textures


def _copy_ui_assets(ui_dir: Path, out_dir: Path) -> None:
    ui_root = ui_dir.resolve()
    for sub in ("fonts", "icons", "panels"):
        src_sub = ui_dir / sub
        if not src_sub.is_dir():
            continue
        dst_sub = out_dir / "ui" / sub
        dst_sub.mkdir(parents=True, exist_ok=True)
        for p in sorted(src_sub.iterdir()):
            if not p.is_file():
                continue
            resolved = p.resolve()
            if not resolved.is_relative_to(ui_root):
                raise ValueError(f"Refusing to copy UI symlink escaping ui_dir: {p}")
            shutil.copyfile(resolved, dst_sub / p.name)


def _resolve_atlas_page_size(
    sized: list[tuple[int, int, int, Path, str]],
    *,
    atlas_size: int | None,
    padding: int,
) -> int:
    if padding < 0:
        raise ValueError(f"Atlas padding must be >= 0, got {padding}")
    if atlas_size is not None and atlas_size <= 0:
        raise ValueError(f"Atlas size must be > 0, got {atlas_size}")

    max_needed = 0
    largest_entry: tuple[int, int, int] | None = None
    for sid, w, h, _path, _kind in sized:
        needed = max(w, h) + 2 * padding
        if needed > max_needed:
            max_needed = needed
            largest_entry = (sid, w, h)

    if atlas_size is not None:
        if max_needed > atlas_size and largest_entry is not None:
            sid, w, h = largest_entry
            raise ValueError(
                f"Sprite {sid} ({w}x{h}) with padding={padding} exceeds atlas size {atlas_size}"
            )
        return atlas_size

    page_size = ATLAS_SIZE
    while page_size < max_needed and page_size < MAX_ATLAS_SIZE:
        page_size *= 2
    if max_needed > page_size and largest_entry is not None:
        sid, w, h = largest_entry
        raise ValueError(
            f"Sprite {sid} ({w}x{h}) with padding={padding} exceeds max atlas size {MAX_ATLAS_SIZE}"
        )
    return page_size


def pack_texture_atlases(
    data_dir: Path,
    sprites: dict[int, SpriteMeta],
    out_dir: Path,
    ui_dir: Path | None = None,
    *,
    art_overlay_dir: Path | None = None,
    sprites_hd_dir: Path | None = None,
    atlas_size: int | None = None,
    padding: int = PADDING,
    optimize_png: bool = False,
) -> tuple[dict[int, AtlasEntry], tuple[str, ...], dict[str, str]]:
    """Pack all sprites into PNG atlases (auto-promoting up to 4096 for HD), convert ground."""
    atlas_entries: dict[int, AtlasEntry] = {}
    atlas_rel_paths: list[str] = []

    if sprites:
        atlases_dir = out_dir / "atlases"
        atlases_dir.mkdir(parents=True, exist_ok=True)

        # First pass: inspect dimensions only so all images are not held open in RAM at once
        sized: list[tuple[int, int, int, Path, str]] = []
        for sid in sorted(sprites):
            path, src_kind = _resolve_sprite_path(
                data_dir,
                sid,
                art_overlay_dir=art_overlay_dir,
                sprites_hd_dir=sprites_hd_dir,
            )
            with Image.open(path) as probe:
                w, h = probe.size
            sized.append((sid, w, h, path, src_kind))

        page_size = _resolve_atlas_page_size(sized, atlas_size=atlas_size, padding=padding)
        sized.sort(key=lambda item: (-item[2], -item[1], item[0]))

        page_idx = 0
        cur_page = Image.new("RGBA", (page_size, page_size), (0, 0, 0, 0))
        cur_x = padding
        cur_y = padding
        shelf_h = 0

        try:
            for sid, w, h, _path, src_kind in sized:
                if cur_x + w + padding > page_size:
                    cur_x = padding
                    cur_y += shelf_h + padding
                    shelf_h = 0

                if cur_y + h + padding > page_size:
                    rel = f"atlases/atlas_{page_idx}.png"
                    _save_png(cur_page, out_dir / rel, optimize_png=optimize_png)
                    cur_page.close()
                    atlas_rel_paths.append(rel)
                    page_idx += 1
                    cur_page = Image.new("RGBA", (page_size, page_size), (0, 0, 0, 0))
                    cur_x = padding
                    cur_y = padding
                    shelf_h = 0

                if sprites[sid].multiplicative_blend:
                    pad = padding // 2
                    if pad > 0:
                        x0 = max(0, cur_x - pad)
                        y0 = max(0, cur_y - pad)
                        x1 = min(page_size, cur_x + w + pad)
                        y1 = min(page_size, cur_y + h + pad)
                        cur_page.paste((255, 255, 255, 0), (x0, y0, x1, y1))

                im, _ = _load_sprite_image(
                    data_dir,
                    sid,
                    multiplicative_blend=sprites[sid].multiplicative_blend,
                    art_overlay_dir=art_overlay_dir,
                    sprites_hd_dir=sprites_hd_dir,
                )
                try:
                    cur_page.paste(im, (cur_x, cur_y))
                finally:
                    im.close()

                scale = _compute_sprite_scale(data_dir, sid, w, h, src_kind, sprites[sid])
                atlas_entries[sid] = AtlasEntry(
                    sprite_id=sid,
                    atlas_index=page_idx,
                    x=cur_x,
                    y=cur_y,
                    width=w,
                    height=h,
                    u0=cur_x / float(page_size),
                    v0=cur_y / float(page_size),
                    u1=(cur_x + w) / float(page_size),
                    v1=(cur_y + h) / float(page_size),
                    source_kind=src_kind,
                    scale=scale,
                )
                cur_x += w + padding
                if h > shelf_h:
                    shelf_h = h

            rel = f"atlases/atlas_{page_idx}.png"
            _save_png(cur_page, out_dir / rel, optimize_png=optimize_png)
            atlas_rel_paths.append(rel)
        finally:
            cur_page.close()

    ground_textures = _convert_ground_textures(
        data_dir,
        out_dir,
        art_overlay_dir=art_overlay_dir,
        optimize_png=optimize_png,
    )

    if ui_dir is not None and ui_dir.is_dir():
        _copy_ui_assets(ui_dir, out_dir)

    return atlas_entries, tuple(atlas_rel_paths), ground_textures
