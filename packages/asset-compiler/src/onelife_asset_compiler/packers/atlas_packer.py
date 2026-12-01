"""Shelf-packed 2048x2048 PNG texture atlas builder + lossless ground TGA->PNG converter."""

from __future__ import annotations

import shutil
from pathlib import Path

from onelife_schema.assets import AtlasEntry, SpriteMeta
from PIL import Image

ATLAS_SIZE = 2048
PADDING = 2


def _load_sprite_image(data_dir: Path, sprite_id: int) -> tuple[Image.Image, str]:
    hd_path = data_dir / "sprites_hd" / f"{sprite_id}.png"
    if hd_path.is_file():
        return Image.open(hd_path).convert("RGBA"), "sprites_hd"
    tga_path = data_dir / "sprites" / f"{sprite_id}.tga"
    return Image.open(tga_path).convert("RGBA"), "sprites_tga"


def _convert_ground_textures(data_dir: Path, out_dir: Path) -> dict[str, str]:
    """Convert ground_*.tga -> lossless ground_*.png and verify pixel/dimension identity."""
    ground_src = data_dir / "ground"
    ground_dst = out_dir / "ground"
    ground_textures: dict[str, str] = {}
    if not ground_src.is_dir():
        return ground_textures

    ground_dst.mkdir(parents=True, exist_ok=True)
    for tga_path in sorted(ground_src.glob("*.tga")):
        src_im = Image.open(tga_path).convert("RGBA")
        png_name = f"{tga_path.stem}.png"
        dst_path = ground_dst / png_name
        src_im.save(dst_path, format="PNG", optimize=False)

        # Verify pixel-for-pixel lossless equivalence
        reloaded = Image.open(dst_path).convert("RGBA")
        if reloaded.size != src_im.size or reloaded.tobytes() != src_im.tobytes():
            raise ValueError(f"Lossless PNG verification failed for {tga_path.name}")

        biome_key = tga_path.stem.replace("ground_", "", 1)
        ground_textures[biome_key] = f"ground/{png_name}"

    return ground_textures


def pack_texture_atlases(
    data_dir: Path,
    sprites: dict[int, SpriteMeta],
    out_dir: Path,
    ui_dir: Path | None = None,
) -> tuple[dict[int, AtlasEntry], tuple[str, ...], dict[str, str]]:
    """Pack all sprites into 2048x2048 PNG atlases, convert ground TGA->PNG, copy UI assets."""
    atlases_dir = out_dir / "atlases"
    atlases_dir.mkdir(parents=True, exist_ok=True)

    loaded: list[tuple[int, Image.Image, str]] = []
    for sid in sorted(sprites):
        im, src_kind = _load_sprite_image(data_dir, sid)
        loaded.append((sid, im, src_kind))

    loaded.sort(key=lambda item: (-item[1].height, -item[1].width, item[0]))

    pages: list[Image.Image] = []
    atlas_entries: dict[int, AtlasEntry] = {}

    cur_page = Image.new("RGBA", (ATLAS_SIZE, ATLAS_SIZE), (0, 0, 0, 0))
    cur_x = PADDING
    cur_y = PADDING
    shelf_h = 0

    for sid, im, src_kind in loaded:
        w, h = im.size
        if w + 2 * PADDING > ATLAS_SIZE or h + 2 * PADDING > ATLAS_SIZE:
            raise ValueError(f"Sprite {sid} ({w}x{h}) exceeds atlas size {ATLAS_SIZE}")

        if cur_x + w + PADDING > ATLAS_SIZE:
            cur_x = PADDING
            cur_y += shelf_h + PADDING
            shelf_h = 0

        if cur_y + h + PADDING > ATLAS_SIZE:
            pages.append(cur_page)
            cur_page = Image.new("RGBA", (ATLAS_SIZE, ATLAS_SIZE), (0, 0, 0, 0))
            cur_x = PADDING
            cur_y = PADDING
            shelf_h = 0

        page_idx = len(pages)
        cur_page.paste(im, (cur_x, cur_y))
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
        )
        cur_x += w + PADDING
        if h > shelf_h:
            shelf_h = h

    pages.append(cur_page)

    atlas_rel_paths: list[str] = []
    for idx, page in enumerate(pages):
        rel = f"atlases/atlas_{idx}.png"
        page.save(out_dir / rel, format="PNG", optimize=False)
        atlas_rel_paths.append(rel)

    ground_textures = _convert_ground_textures(data_dir, out_dir)

    if ui_dir is not None and ui_dir.is_dir():
        for sub in ("fonts", "icons", "panels"):
            src_sub = ui_dir / sub
            if src_sub.is_dir():
                dst_sub = out_dir / "ui" / sub
                dst_sub.mkdir(parents=True, exist_ok=True)
                for p in sorted(src_sub.iterdir()):
                    if p.is_file():
                        shutil.copy2(p, dst_sub / p.name)

    return atlas_entries, tuple(atlas_rel_paths), ground_textures
