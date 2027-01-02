#!/usr/bin/env python3
"""
Procedural 2:1 Pixel-Perfect Isometric Tile & Cutaway Generator for TerraCorp: Mine to Empire.
Generates mathematically exact 64x32 isometric tiles and strata cross-sections using palette.json
so ground, rails, timber beams, and underground layers snap seamlessly with zero seam gaps.
"""

import json
import math
import random
from pathlib import Path
from PIL import Image

PIPELINE_DIR = Path(__file__).resolve().parent
PALETTE_PATH = PIPELINE_DIR / "palette.json"


def hex_to_rgba(h: str, a: int = 255):
    h = h.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), a)


def load_palette():
    data = json.loads(PALETTE_PATH.read_text())
    return {
        "outline": hex_to_rgba(data["outline"]),
        "ramps": {k: [hex_to_rgba(c) for c in v] for k, v in data["ramps"].items()},
    }


def in_iso_diamond(x: int, y: int, w: int = 64, h: int = 32) -> bool:
    """True if pixel (x, y) lies inside a crisp 2:1 pixel-art isometric diamond (w=64, h=32)."""
    cx = (w - 1) / 2.0
    cy = (h - 1) / 2.0
    return (abs(x - cx) / (w / 2.0) + abs(y - cy) / (h / 2.0)) <= 1.0


def make_iso_block(
    top_colors,
    left_colors,
    right_colors,
    outline,
    w: int = 64,
    top_h: int = 32,
    depth: int = 16,
    seed: int = 42,
    speckle_colors=None,
    grass_overhang=None,
):
    """Build a crisp 2:1 isometric tile block (64 x (32 + depth)) with top face + left/right cutaway sides."""
    rng = random.Random(seed)
    img = Image.new("RGBA", (w, top_h + depth), (0, 0, 0, 0))
    px = img.load()

    # Map each column x to its top-face y_min and y_max
    col_bounds = {}
    for x in range(w):
        ys = [y for y in range(top_h) if in_iso_diamond(x, y, w, top_h)]
        if ys:
            col_bounds[x] = (min(ys), max(ys))

    # 1. Draw top isometric diamond face with clean cozy pixel-art base + organic clusters
    for x, (y0, y1) in col_bounds.items():
        for y in range(y0, y1 + 1):
            c = top_colors[1]
            # Crisp top-left warm sunlit bevel, bottom-right subtle lip shade
            if y == y0 and x < w // 2:
                c = top_colors[min(len(top_colors) - 1, 2)]
            elif y == y1:
                c = top_colors[0]
            px[x, y] = c

    # Hand-crafted subtle organic surface tufts / pebbles (avoids noisy sine checkerboard)
    for _ in range(18):
        sx = rng.randint(6, w - 7)
        if sx not in col_bounds:
            continue
        y0, y1 = col_bounds[sx]
        if y1 - y0 < 5:
            continue
        sy = rng.randint(y0 + 1, y1 - 2)
        if rng.random() < 0.55:
            # Tiny sunlit tuft/highlight cluster (2-3 px)
            hi = top_colors[min(len(top_colors) - 1, 2)]
            px[sx, sy] = hi
            if sx + 1 < w and in_iso_diamond(sx + 1, sy, w, top_h):
                px[sx + 1, sy] = hi
        else:
            # Tiny shaded pebble/tuft shadow (2 px)
            sh = top_colors[0]
            px[sx, sy] = sh
            if sx + 1 < w and in_iso_diamond(sx + 1, sy, w, top_h):
                px[sx + 1, sy] = sh

    # Optional ore veins / stones on top
    if speckle_colors:
        for _ in range(7):
            sx = rng.randint(10, w - 11)
            if sx not in col_bounds:
                continue
            y0, y1 = col_bounds[sx]
            if y1 - y0 < 6:
                continue
            sy = rng.randint(y0 + 2, y1 - 2)
            px[sx, sy] = speckle_colors[-1]
            if sx + 1 < w and in_iso_diamond(sx + 1, sy, w, top_h):
                px[sx + 1, sy] = speckle_colors[0]

    # 2. Draw left (lit) and right (shaded) cutaway cliff sides
    mid_x = w // 2
    for x, (_, y_bot) in col_bounds.items():
        side_cols = left_colors if x < mid_x else right_colors
        for d in range(1, depth + 1):
            yy = y_bot + d
            if yy >= top_h + depth:
                continue
            # Horizontal strata banding + rocky texture
            band = ((d + int(math.sin(x * 0.22 + seed) * 1.6)) // 4) % len(side_cols)
            c = side_cols[band]
            if rng.random() < 0.14:
                c = side_cols[max(0, band - 1)]
            # Grass overhang fringe on surface tiles
            if grass_overhang and d <= (2 + ((x * 7 + seed) % 3)):
                c = grass_overhang[1 if x < mid_x else 0]
            px[x, yy] = c

        # Bottom crisp outline
        if y_bot + depth < top_h + depth:
            px[x, y_bot + depth] = outline

    # 3. Side vertical & center-ridge crisp pixel definition
    for x in (0, w - 1):
        if x in col_bounds:
            _, y_bot = col_bounds[x]
            for d in range(0, depth + 1):
                if y_bot + d < top_h + depth:
                    px[x, y_bot + d] = outline

    # Optional glowing ore specks embedded in cutaway cliff face
    if speckle_colors:
        for _ in range(14):
            sx = rng.randint(4, w - 5)
            if sx not in col_bounds:
                continue
            _, y_bot = col_bounds[sx]
            sd = rng.randint(3, max(3, depth - 3))
            yy = y_bot + sd
            if yy < top_h + depth - 1:
                px[sx, yy] = speckle_colors[-1]
                if sx + 1 < w - 1:
                    px[sx + 1, yy] = speckle_colors[0]

    return img


def make_mine_rail_tile(pal, w: int = 64, h: int = 32):
    """Transparent 64x32 isometric minecart rail overlay (NE-SW direction)."""
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    px = img.load()
    wood_d, wood_m, wood_l = pal["ramps"]["earth_timber"][1], pal["ramps"]["earth_timber"][3], pal["ramps"]["earth_timber"][5]
    steel_d, steel_m, steel_l = pal["ramps"]["iron_steel"][0], pal["ramps"]["iron_steel"][2], pal["ramps"]["iron_steel"][3]
    ink = pal["outline"]

    # Draw wooden sleepers perpendicular to track along SW->NE diagonal
    for t_i in range(6):
        frac = (t_i + 0.5) / 6.0
        cx = int(12 + frac * 40)
        cy = int(26 - frac * 20)
        for s in range(-6, 7):
            rx = cx + s
            ry = cy + s // 2
            if 0 <= rx < w and 0 <= ry < h and in_iso_diamond(rx, ry, w, h):
                px[rx, ry] = wood_m
                if ry + 1 < h and in_iso_diamond(rx, ry + 1, w, h):
                    px[rx, ry + 1] = wood_d

    # Draw two crisp steel rails
    for offset in (-4, 4):
        for step in range(44):
            rx = 10 + step
            ry = 27 - step // 2 + offset
            if 0 <= rx < w and 0 <= ry < h and in_iso_diamond(rx, ry, w, h):
                px[rx, ry] = steel_l if step % 3 != 0 else steel_m
                if ry + 1 < h:
                    px[rx, ry + 1] = ink
    return img


def make_timber_post(pal):
    """Crisp 16x40 wooden mine support post with warm hanging lantern."""
    img = Image.new("RGBA", (16, 40), (0, 0, 0, 0))
    px = img.load()
    ink = pal["outline"]
    w_d, w_m, w_l = pal["ramps"]["earth_timber"][1], pal["ramps"]["earth_timber"][3], pal["ramps"]["earth_timber"][5]
    gold_m, gold_h = pal["ramps"]["gold_lemon"][2], pal["ramps"]["gold_lemon"][3]

    # Vertical post
    for y in range(4, 38):
        px[3, y] = ink
        px[4, y] = w_l
        px[5, y] = w_m
        px[6, y] = w_m
        px[7, y] = w_d
        px[8, y] = ink
    # Cross bracket at top
    for x in range(1, 13):
        px[x, 3] = ink
        px[x, 4] = w_l
        px[x, 5] = w_m
        px[x, 6] = w_d
        px[x, 7] = ink
    # Hanging lantern
    px[11, 8] = ink
    px[11, 9] = ink
    for y in range(10, 15):
        px[9, y] = ink
        px[13, y] = ink
        for x in range(10, 13):
            px[x, y] = gold_h if (x == 11 and y in (11, 12)) else gold_m
    for x in range(10, 13):
        px[x, 9] = ink
        px[x, 15] = ink
    return img


def generate_all_tiles(out_dir: Path):
    pal = load_palette()
    out_dir.mkdir(parents=True, exist_ok=True)
    r = pal["ramps"]
    ink = pal["outline"]

    tiles = {
        "tile_surface_grass": make_iso_block(
            top_colors=[r["valley_grass"][1], r["valley_grass"][2], r["valley_grass"][3]],
            left_colors=[r["earth_timber"][3], r["earth_timber"][4], r["earth_timber"][2]],
            right_colors=[r["earth_timber"][1], r["earth_timber"][2], r["earth_timber"][0]],
            outline=ink,
            depth=16,
            seed=101,
            grass_overhang=[r["valley_grass"][1], r["valley_grass"][2]],
        ),
        "tile_surface_path": make_iso_block(
            top_colors=[r["earth_timber"][5], r["earth_timber"][6], r["earth_timber"][7]],
            left_colors=[r["earth_timber"][3], r["earth_timber"][4], r["earth_timber"][2]],
            right_colors=[r["earth_timber"][1], r["earth_timber"][2], r["earth_timber"][0]],
            outline=ink,
            depth=16,
            seed=102,
        ),
        "tile_mine_copper": make_iso_block(
            top_colors=[r["earth_timber"][2], r["earth_timber"][4], r["earth_timber"][5]],
            left_colors=[r["earth_timber"][2], r["earth_timber"][3], r["earth_timber"][1]],
            right_colors=[r["earth_timber"][0], r["earth_timber"][1], r["earth_timber"][2]],
            outline=ink,
            depth=18,
            seed=201,
            speckle_colors=[r["copper_brass"][1], r["copper_brass"][2], r["copper_brass"][3]],
        ),
        "tile_mine_iron": make_iso_block(
            top_colors=[r["ink_stone"][2], r["ink_stone"][3], r["ink_stone"][4]],
            left_colors=[r["iron_steel"][0], r["iron_steel"][1], r["ink_stone"][2]],
            right_colors=[r["ink_stone"][1], r["iron_steel"][0], r["ink_stone"][2]],
            outline=ink,
            depth=18,
            seed=202,
            speckle_colors=[r["iron_steel"][1], r["iron_steel"][2], r["iron_steel"][3]],
        ),
        "tile_mine_silver": make_iso_block(
            top_colors=[r["silver_quartz"][0], r["silver_quartz"][1], r["silver_quartz"][2]],
            left_colors=[r["iron_steel"][1], r["silver_quartz"][0], r["iron_steel"][0]],
            right_colors=[r["iron_steel"][0], r["ink_stone"][1], r["iron_steel"][1]],
            outline=ink,
            depth=18,
            seed=203,
            speckle_colors=[r["silver_quartz"][1], r["silver_quartz"][2], r["silver_quartz"][3]],
        ),
        "tile_mine_gold": make_iso_block(
            top_colors=[r["earth_timber"][3], r["earth_timber"][5], r["gold_lemon"][1]],
            left_colors=[r["earth_timber"][2], r["gold_lemon"][0], r["earth_timber"][1]],
            right_colors=[r["earth_timber"][0], r["earth_timber"][1], r["gold_lemon"][0]],
            outline=ink,
            depth=18,
            seed=204,
            speckle_colors=[r["gold_lemon"][1], r["gold_lemon"][2], r["gold_lemon"][3]],
        ),
        "tile_mine_titanium": make_iso_block(
            top_colors=[r["iron_steel"][0], r["iron_steel"][1], r["titanium_cyan"][0]],
            left_colors=[r["ink_stone"][1], r["iron_steel"][0], r["titanium_cyan"][0]],
            right_colors=[r["ink_stone"][0], r["ink_stone"][1], r["iron_steel"][0]],
            outline=ink,
            depth=18,
            seed=205,
            speckle_colors=[r["titanium_cyan"][1], r["titanium_cyan"][2], r["titanium_cyan"][3]],
        ),
        "tile_mine_aether": make_iso_block(
            top_colors=[r["aether_crystal"][0], r["aether_crystal"][1], r["aether_crystal"][2]],
            left_colors=[r["aether_crystal"][0], r["ink_stone"][1], r["aether_crystal"][1]],
            right_colors=[r["ink_stone"][0], r["aether_crystal"][0], r["ink_stone"][1]],
            outline=ink,
            depth=18,
            seed=206,
            speckle_colors=[r["aether_crystal"][2], r["aether_crystal"][3], r["aether_crystal"][4]],
        ),
        "tile_rail_ne": make_mine_rail_tile(pal),
        "prop_timber_lantern": make_timber_post(pal),
    }

    written = []
    for name, img in tiles.items():
        path = out_dir / f"{name}.png"
        img.save(path, optimize=True)
        meta = {
            "name": name,
            "width": img.width,
            "height": img.height,
            "anchorX": img.width // 2,
            "anchorY": 32 if name.startswith("tile_") else img.height - 2,
            "category": "tile" if name.startswith("tile_") else "prop",
        }
        (out_dir / f"{name}.meta.json").write_text(json.dumps(meta, indent=2))
        written.append(path)
    return written


if __name__ == "__main__":
    out = PIPELINE_DIR / "sprites" / "final" / "tiles"
    files = generate_all_tiles(out)
    print(f"Generated {len(files)} isometric tiles in {out}")
