"""Parser for OneLifeData7/sprites/*.txt matching spriteBank.cpp semantics."""

from __future__ import annotations

from pathlib import Path

from onelife_schema.assets import SpriteMeta
from PIL import Image

from onelife_asset_compiler._overlay_helpers import (
    compute_uniform_hd_scale,
    resolve_sprite_hd_path,
)


def _compute_remappable(tag: str) -> tuple[bool, bool]:
    """Match spriteBank.cpp setupRemappable()."""
    if "_" in tag:
        return False, False
    if tag.startswith(("Category", "BodyWhite", "HeadWhite")):
        return True, False
    return True, True


def parse_sprite_txt(
    sprite_id: int, text: str, has_hd_png: bool, *, hd_scale: float = 1.0
) -> SpriteMeta:
    """Parse one sprites/<id>.txt payload matching spriteBank.cpp lines 599-661."""
    tokens = text.split()
    tag = "tag"
    multiplicative_blend = False
    no_flip = False
    center_anchor_x = 0
    center_anchor_y = 0
    author_tag: str | None = None

    if len(tokens) >= 2:
        tag = tokens[0]
        multiplicative_blend = int(tokens[1]) == 1
        no_flip = "NoFlip" in tag

    if len(tokens) >= 4:
        center_anchor_x = int(tokens[2])
        center_anchor_y = int(tokens[3])

    for tok in tokens[4:]:
        if tok.startswith("author="):
            author_val = tok[len("author=") :]
            if author_val:
                author_tag = author_val
            break

    remappable, remap_target = _compute_remappable(tag)
    return SpriteMeta(
        id=sprite_id,
        tag=tag,
        multiplicative_blend=multiplicative_blend,
        center_anchor_x=center_anchor_x,
        center_anchor_y=center_anchor_y,
        no_flip=no_flip,
        remappable=remappable,
        remap_target=remap_target,
        author_tag=author_tag,
        has_hd_png=has_hd_png,
        hd_scale=hd_scale,
    )


def load_all_sprites(
    data_dir: Path,
    *,
    art_overlay_dir: Path | None = None,
    sprites_hd_dir: Path | None = None,
) -> tuple[dict[int, SpriteMeta], list[str]]:
    """Load all numeric sprites/*.txt records from OneLifeData7 and optional HD overlays."""
    sprites_dir = data_dir / "sprites"
    sprites: dict[int, SpriteMeta] = {}
    errors: list[str] = []

    if not sprites_dir.is_dir():
        errors.append(f"Missing sprites directory: {sprites_dir}")
        return sprites, errors

    for txt_path in sorted(sprites_dir.glob("*.txt")):
        if txt_path.name == "nextSpriteNumber.txt":
            continue
        stem = txt_path.stem
        try:
            sprite_id = int(stem)
        except ValueError:
            errors.append(f"Non-numeric sprite metadata filename: {txt_path.name}")
            continue
        hd_path = resolve_sprite_hd_path(
            data_dir,
            sprite_id,
            art_overlay_dir=art_overlay_dir,
            sprites_hd_dir=sprites_hd_dir,
        )
        has_hd = hd_path is not None
        tga_path = sprites_dir / f"{sprite_id}.tga"
        has_tga = tga_path.is_file()
        if not has_hd and not has_tga:
            errors.append(f"Sprite {sprite_id} has {txt_path.name} but neither .png nor .tga")
            continue
        if sprite_id in sprites:
            errors.append(f"Duplicate sprite id {sprite_id} in {txt_path.name}")
            continue
        try:
            hd_scale = 1.0
            if hd_path is not None and has_tga:
                with Image.open(hd_path) as hd_im:
                    hd_size = hd_im.size
                with Image.open(tga_path) as tga_im:
                    tga_size = tga_im.size
                hd_scale = compute_uniform_hd_scale(sprite_id, hd_size, tga_size)
            text = txt_path.read_text(encoding="utf-8")
            sprites[sprite_id] = parse_sprite_txt(sprite_id, text, has_hd, hd_scale=hd_scale)
        except (ValueError, UnicodeDecodeError, OSError) as exc:
            errors.append(f"Failed to parse sprite {txt_path.name}: {exc}")
            continue

    return sprites, errors
