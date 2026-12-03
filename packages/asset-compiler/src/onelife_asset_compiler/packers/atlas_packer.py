"""Shelf-packed 2048x2048 PNG texture atlas builder + lossless ground TGA->PNG converter."""

from __future__ import annotations

import shutil
from pathlib import Path

from onelife_schema.assets import AtlasEntry, SpriteMeta
from PIL import Image

ATLAS_SIZE = 2048
PADDING = 2


def _resolve_sprite_path(data_dir: Path, sprite_id: int) -> tuple[Path, str]:
    hd_path = data_dir / "sprites_hd" / f"{sprite_id}.png"
    if hd_path.is_file():
        return hd_path, "sprites_hd"
    tga_path = data_dir / "sprites" / f"{sprite_id}.tga"
    return tga_path, "sprites_tga"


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
    data_dir: Path, sprite_id: int, width: int, src_kind: str, meta: SpriteMeta
) -> float:
    if src_kind != "sprites_hd":
        return 1.0
    tga_path = data_dir / "sprites" / f"{sprite_id}.tga"
    if tga_path.is_file():
        with Image.open(tga_path) as tga_probe:
            tga_w = tga_probe.size[0]
        if tga_w > 0:
            return width / float(tga_w)
    return meta.hd_scale if meta.hd_scale > 0.0 else 1.0


def _load_sprite_image(
    data_dir: Path, sprite_id: int, *, multiplicative_blend: bool = False
) -> tuple[Image.Image, str]:
    path, src_kind = _resolve_sprite_path(data_dir, sprite_id)
    with Image.open(path) as raw_im:
        rgba = raw_im.convert("RGBA")
    if multiplicative_blend and src_kind == "sprites_tga":
        try:
            cleaned = _sanitize_multiplicative_tga(rgba)
        finally:
            rgba.close()
        return cleaned, src_kind
    return rgba, src_kind


def _convert_ground_textures(data_dir: Path, out_dir: Path) -> dict[str, str]:
    """Convert ground_*.tga -> lossless ground_*.png and verify pixel/dimension identity."""
    ground_src = data_dir / "ground"
    ground_dst = out_dir / "ground"
    ground_textures: dict[str, str] = {}
    if not ground_src.is_dir():
        return ground_textures

    ground_dst.mkdir(parents=True, exist_ok=True)
    for tga_path in sorted(ground_src.glob("*.tga")):
        with Image.open(tga_path) as raw_im:
            src_im = raw_im.convert("RGBA")
        try:
            png_name = f"{tga_path.stem}.png"
            dst_path = ground_dst / png_name
            src_im.save(dst_path, format="PNG", optimize=False)
            src_size = src_im.size
            src_bytes = src_im.tobytes()
        finally:
            src_im.close()

        # Verify pixel-for-pixel lossless equivalence
        with Image.open(dst_path) as raw_reloaded:
            reloaded = raw_reloaded.convert("RGBA")
        try:
            if reloaded.size != src_size or reloaded.tobytes() != src_bytes:
                raise ValueError(f"Lossless PNG verification failed for {tga_path.name}")
        finally:
            reloaded.close()

        biome_key = tga_path.stem.replace("ground_", "", 1)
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


def pack_texture_atlases(
    data_dir: Path,
    sprites: dict[int, SpriteMeta],
    out_dir: Path,
    ui_dir: Path | None = None,
) -> tuple[dict[int, AtlasEntry], tuple[str, ...], dict[str, str]]:
    """Pack all sprites into 2048x2048 PNG atlases, convert ground TGA->PNG, copy UI assets."""
    atlas_entries: dict[int, AtlasEntry] = {}
    atlas_rel_paths: list[str] = []

    if sprites:
        atlases_dir = out_dir / "atlases"
        atlases_dir.mkdir(parents=True, exist_ok=True)

        # First pass: inspect dimensions only so all images are not held open in RAM at once
        sized: list[tuple[int, int, int, Path, str]] = []
        for sid in sorted(sprites):
            path, src_kind = _resolve_sprite_path(data_dir, sid)
            with Image.open(path) as probe:
                w, h = probe.size
            if w + 2 * PADDING > ATLAS_SIZE or h + 2 * PADDING > ATLAS_SIZE:
                raise ValueError(f"Sprite {sid} ({w}x{h}) exceeds atlas size {ATLAS_SIZE}")
            sized.append((sid, w, h, path, src_kind))

        sized.sort(key=lambda item: (-item[2], -item[1], item[0]))

        page_idx = 0
        cur_page = Image.new("RGBA", (ATLAS_SIZE, ATLAS_SIZE), (0, 0, 0, 0))
        cur_x = PADDING
        cur_y = PADDING
        shelf_h = 0

        try:
            for sid, w, h, _path, src_kind in sized:
                if cur_x + w + PADDING > ATLAS_SIZE:
                    cur_x = PADDING
                    cur_y += shelf_h + PADDING
                    shelf_h = 0

                if cur_y + h + PADDING > ATLAS_SIZE:
                    rel = f"atlases/atlas_{page_idx}.png"
                    cur_page.save(out_dir / rel, format="PNG", optimize=False)
                    cur_page.close()
                    atlas_rel_paths.append(rel)
                    page_idx += 1
                    cur_page = Image.new("RGBA", (ATLAS_SIZE, ATLAS_SIZE), (0, 0, 0, 0))
                    cur_x = PADDING
                    cur_y = PADDING
                    shelf_h = 0

                if sprites[sid].multiplicative_blend:
                    pad = max(1, PADDING // 2)
                    x0 = max(0, cur_x - pad)
                    y0 = max(0, cur_y - pad)
                    x1 = min(ATLAS_SIZE, cur_x + w + pad)
                    y1 = min(ATLAS_SIZE, cur_y + h + pad)
                    cur_page.paste((255, 255, 255, 0), (x0, y0, x1, y1))

                im, _ = _load_sprite_image(
                    data_dir, sid, multiplicative_blend=sprites[sid].multiplicative_blend
                )
                try:
                    cur_page.paste(im, (cur_x, cur_y))
                finally:
                    im.close()

                scale = _compute_sprite_scale(data_dir, sid, w, src_kind, sprites[sid])
                atlas_entries[sid] = AtlasEntry(
                    sprite_id=sid,
                    atlas_index=page_idx,
                    x=cur_x,
                    y=cur_y,
                    width=w,
                    height=h,
                    u0=cur_x / float(ATLAS_SIZE),
                    v0=cur_y / float(ATLAS_SIZE),
                    u1=(cur_x + w) / float(ATLAS_SIZE),
                    v1=(cur_y + h) / float(ATLAS_SIZE),
                    source_kind=src_kind,
                    scale=scale,
                )
                cur_x += w + PADDING
                if h > shelf_h:
                    shelf_h = h

            rel = f"atlases/atlas_{page_idx}.png"
            cur_page.save(out_dir / rel, format="PNG", optimize=False)
            atlas_rel_paths.append(rel)
        finally:
            cur_page.close()

    ground_textures = _convert_ground_textures(data_dir, out_dir)

    if ui_dir is not None and ui_dir.is_dir():
        _copy_ui_assets(ui_dir, out_dir)

    return atlas_entries, tuple(atlas_rel_paths), ground_textures
