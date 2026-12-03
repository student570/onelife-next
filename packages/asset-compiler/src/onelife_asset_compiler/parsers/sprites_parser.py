"""Parser for OneLifeData7/sprites/*.txt matching spriteBank.cpp semantics."""

from __future__ import annotations

from pathlib import Path

from onelife_schema.assets import SpriteMeta
from PIL import Image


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


def load_all_sprites(data_dir: Path) -> tuple[dict[int, SpriteMeta], list[str]]:
    """Load all numeric sprites/*.txt records from OneLifeData7."""
    sprites_dir = data_dir / "sprites"
    hd_dir = data_dir / "sprites_hd"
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
        has_hd = (hd_dir / f"{sprite_id}.png").is_file()
        has_tga = (sprites_dir / f"{sprite_id}.tga").is_file()
        if not has_hd and not has_tga:
            errors.append(f"Sprite {sprite_id} has {txt_path.name} but neither .png nor .tga")
            continue
        if sprite_id in sprites:
            errors.append(f"Duplicate sprite id {sprite_id} in {txt_path.name}")
            continue
        try:
            hd_scale = 1.0
            if has_hd and has_tga:
                with Image.open(hd_dir / f"{sprite_id}.png") as hd_im:
                    hd_w = hd_im.size[0]
                with Image.open(sprites_dir / f"{sprite_id}.tga") as tga_im:
                    tga_w = tga_im.size[0]
                if tga_w > 0:
                    hd_scale = hd_w / float(tga_w)
            text = txt_path.read_text(encoding="utf-8")
            sprites[sprite_id] = parse_sprite_txt(sprite_id, text, has_hd, hd_scale=hd_scale)
        except (ValueError, UnicodeDecodeError, OSError) as exc:
            errors.append(f"Failed to parse sprite {txt_path.name}: {exc}")
            continue

    return sprites, errors
