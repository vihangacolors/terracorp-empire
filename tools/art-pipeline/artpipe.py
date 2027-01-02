#!/usr/bin/env python3
"""
TerraCorp Free Pixel Art Pipeline CLI (artpipe.py)
--------------------------------------------------
Zero-cost, repeatable studio pipeline for turning AI concepts (or raw renders)
and procedural isometric tiles into crisp, palette-locked, 1:1 pixel-art sprites
and packed atlases for TerraCorp: Mine to Empire.

Subcommands:
  process   Clean background, pixelize, palette-lock, outline, and save 1x + 4x preview
  tiles     Generate mathematically exact 2:1 isometric terrain & mine cutaway tiles
  pack      Pack finalized sprites into app/src/main/assets/sprites/atlas.png + atlas.json
  mockup    Compose a zoomed isometric diorama preview using finalized tiles & sprites
  prompt    Print locked style-consistent generation prompts for TerraCorp assets
"""

import argparse
import collections
import json
import math
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
from PIL import Image, ImageDraw

PIPELINE_DIR = Path(__file__).resolve().parent
REPO_ROOT = PIPELINE_DIR.parent.parent
PALETTE_PATH = PIPELINE_DIR / "palette.json"
FINAL_DIR = PIPELINE_DIR / "sprites" / "final"
PREVIEW_DIR = PIPELINE_DIR / "previews"
ATLAS_OUT_DIR = REPO_ROOT / "app" / "src" / "main" / "assets" / "sprites"


# ---------------------------------------------------------------------------
# Palette & Color Science (CIELAB perceptual distance in pure NumPy)
# ---------------------------------------------------------------------------

def hex_to_rgb(h: str) -> Tuple[int, int, int]:
    h = h.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def load_master_palette(
    ramps: Optional[List[str]] = None, exclude_ramps: Optional[List[str]] = None
) -> Tuple[np.ndarray, Tuple[int, int, int]]:
    data = json.loads(PALETTE_PATH.read_text())
    outline = hex_to_rgb(data["outline"])
    excl = set(exclude_ramps or [])
    colors = []
    seen = set()
    for rname, hex_list in data["ramps"].items():
        if ramps and rname not in ramps:
            continue
        if rname in excl:
            continue
        for hx in hex_list:
            rgb = hex_to_rgb(hx)
            if rgb not in seen:
                seen.add(rgb)
                colors.append(rgb)
    return np.array(colors, dtype=np.uint8), outline


def rgb_to_lab(rgb: np.ndarray) -> np.ndarray:
    """Convert uint8 RGB array (..., 3) to CIE Lab (float32)."""
    srgb = rgb.astype(np.float32) / 255.0
    mask = srgb > 0.04045
    lin = np.where(mask, ((srgb + 0.055) / 1.055) ** 2.4, srgb / 12.92)

    # sRGB to XYZ (D65)
    x = lin[..., 0] * 0.4124564 + lin[..., 1] * 0.3575761 + lin[..., 2] * 0.1804375
    y = lin[..., 0] * 0.2126729 + lin[..., 1] * 0.7151522 + lin[..., 2] * 0.0721750
    z = lin[..., 0] * 0.0193339 + lin[..., 1] * 0.1191920 + lin[..., 2] * 0.9503041

    x /= 0.95047
    z /= 1.08883

    eps = 0.008856
    kappa = 903.3
    fx = np.where(x > eps, np.cbrt(x), (kappa * x + 16.0) / 116.0)
    fy = np.where(y > eps, np.cbrt(y), (kappa * y + 16.0) / 116.0)
    fz = np.where(z > eps, np.cbrt(z), (kappa * z + 16.0) / 116.0)

    L = 116.0 * fy - 16.0
    a = 500.0 * (fx - fy)
    b = 200.0 * (fy - fz)
    return np.stack([L, a, b], axis=-1)


BAYER_4X4 = (
    np.array(
        [
            [0, 8, 2, 10],
            [12, 4, 14, 6],
            [3, 11, 1, 9],
            [15, 7, 13, 5],
        ],
        dtype=np.float32,
    )
    / 16.0
    - 0.5
)


def quantize_to_palette(
    img: Image.Image, palette_rgb: np.ndarray, dither: str = "none", dither_strength: float = 14.0
) -> Image.Image:
    """Snap all opaque pixels to the closest perceptual color in palette_rgb."""
    arr = np.array(img.convert("RGBA"))
    h, w, _ = arr.shape
    alpha = arr[..., 3]
    opaque = alpha >= 128

    rgb = arr[..., :3].astype(np.float32)
    if dither == "bayer":
        tiled = np.tile(BAYER_4X4, (h // 4 + 1, w // 4 + 1))[:h, :w]
        rgb = np.clip(rgb + tiled[..., None] * dither_strength, 0, 255)

    lab_img = rgb_to_lab(rgb.astype(np.uint8))
    lab_pal = rgb_to_lab(palette_rgb)

    out = np.zeros_like(arr)
    if np.any(opaque):
        pts = lab_img[opaque]  # (N, 3)
        # Chunked nearest-neighbor in Lab space to keep RAM tiny
        chunk = 16384
        mapped = np.empty((pts.shape[0], 3), dtype=np.uint8)
        for i in range(0, pts.shape[0], chunk):
            sub = pts[i : i + chunk]
            dists = np.sum((sub[:, None, :] - lab_pal[None, :, :]) ** 2, axis=-1)
            idx = np.argmin(dists, axis=-1)
            mapped[i : i + chunk] = palette_rgb[idx]
        out[opaque, :3] = mapped
        out[opaque, 3] = 255

    return Image.fromarray(out, "RGBA")


# ---------------------------------------------------------------------------
# Background Removal & Edge De-fringing
# ---------------------------------------------------------------------------

def detect_border_bg_color(arr: np.ndarray) -> np.ndarray:
    """Estimate background RGB from border corners & edges."""
    h, w, _ = arr.shape
    samples = np.concatenate(
        [
            arr[0, : max(1, w // 8), :3],
            arr[0, -max(1, w // 8) :, :3],
            arr[-1, : max(1, w // 8), :3],
            arr[-1, -max(1, w // 8) :, :3],
            arr[: max(1, h // 8), 0, :3],
            arr[: max(1, h // 8), -1, :3],
        ],
        axis=0,
    )
    return np.median(samples, axis=0).astype(np.uint8)


def clean_background(
    img: Image.Image,
    bg_hex: Optional[str] = None,
    tolerance: float = 36.0,
    remove_holes: bool = False,
    despill_passes: int = 2,
) -> Image.Image:
    """Remove solid/chroma background via Lab border flood-fill + anti-halo de-spilling."""
    arr = np.array(img.convert("RGBA"))
    h, w, _ = arr.shape

    bg_rgb = np.array(hex_to_rgb(bg_hex), dtype=np.uint8) if bg_hex else detect_border_bg_color(arr)
    lab_img = rgb_to_lab(arr[..., :3])
    lab_bg = rgb_to_lab(bg_rgb[None, :])[0]

    dist = np.sqrt(np.sum((lab_img - lab_bg) ** 2, axis=-1))
    is_bg_candidate = (dist <= tolerance) | (arr[..., 3] < 128)

    if remove_holes:
        bg_mask = is_bg_candidate.copy()
    else:
        # 8-connected BFS flood-fill from image edges
        bg_mask = np.zeros((h, w), dtype=bool)
        q = collections.deque()
        for x in range(w):
            if is_bg_candidate[0, x]:
                bg_mask[0, x] = True
                q.append((0, x))
            if is_bg_candidate[h - 1, x] and not bg_mask[h - 1, x]:
                bg_mask[h - 1, x] = True
                q.append((h - 1, x))
        for y in range(h):
            if is_bg_candidate[y, 0] and not bg_mask[y, 0]:
                bg_mask[y, 0] = True
                q.append((y, 0))
            if is_bg_candidate[y, w - 1] and not bg_mask[y, w - 1]:
                bg_mask[y, w - 1] = True
                q.append((y, w - 1))

        while q:
            cy, cx = q.popleft()
            for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                ny, nx = cy + dy, cx + dx
                if 0 <= ny < h and 0 <= nx < w and not bg_mask[ny, nx] and is_bg_candidate[ny, nx]:
                    bg_mask[ny, nx] = True
                    q.append((ny, nx))

    # Edge de-fringe / de-spill: strip soft anti-aliased chroma halo along boundary
    fringe_tol = tolerance * 1.45
    for _ in range(despill_passes):
        padded = np.pad(bg_mask, 1, mode="constant", constant_values=True)
        touches_bg = (
            padded[:-2, 1:-1]
            | padded[2:, 1:-1]
            | padded[1:-1, :-2]
            | padded[1:-1, 2:]
        )
        fringe = (~bg_mask) & touches_bg & (dist <= fringe_tol)
        if not np.any(fringe):
            break
        bg_mask |= fringe

    out = arr.copy()
    out[bg_mask, 3] = 0
    out[~bg_mask, 3] = 255

    # Chroma spill suppression on remaining foreground (prevents pink glass/smoke reflections from #FF00FF)
    r_bg, g_bg, b_bg = int(bg_rgb[0]), int(bg_rgb[1]), int(bg_rgb[2])
    is_magenta_bg = (r_bg > 180 and b_bg > 180 and g_bg < 90)
    is_green_bg = (g_bg > 180 and r_bg < 90 and b_bg < 90)
    fg = ~bg_mask
    if is_magenta_bg and np.any(fg):
        rgb_f = out[..., :3].astype(np.float32)
        # Magenta excess = min(R, B) - G
        spill = np.minimum(rgb_f[..., 0], rgb_f[..., 2]) - rgb_f[..., 1]
        spilled = fg & (spill > 18.0)
        if np.any(spilled):
            # Replace spilled magenta tint with clean neutral luminance
            lum = (0.299 * rgb_f[..., 0] + 0.587 * rgb_f[..., 1] + 0.114 * rgb_f[..., 2])
            strength = np.clip((spill - 18.0) / 70.0, 0.0, 0.85)
            for c in range(3):
                rgb_f[..., c] = np.where(spilled, rgb_f[..., c] * (1.0 - strength) + lum * strength, rgb_f[..., c])
            out[..., :3] = np.clip(rgb_f, 0, 255).astype(np.uint8)
    elif is_green_bg and np.any(fg):
        rgb_f = out[..., :3].astype(np.float32)
        spill = rgb_f[..., 1] - np.maximum(rgb_f[..., 0], rgb_f[..., 2])
        spilled = fg & (spill > 24.0)
        if np.any(spilled):
            lum = (0.299 * rgb_f[..., 0] + 0.587 * rgb_f[..., 1] + 0.114 * rgb_f[..., 2])
            strength = np.clip((spill - 24.0) / 70.0, 0.0, 0.85)
            for c in range(3):
                rgb_f[..., c] = np.where(spilled, rgb_f[..., c] * (1.0 - strength) + lum * strength, rgb_f[..., c])
            out[..., :3] = np.clip(rgb_f, 0, 255).astype(np.uint8)

    return Image.fromarray(out, "RGBA")


# ---------------------------------------------------------------------------
# Pixelization Engines & Pixel-Art Polish
# ---------------------------------------------------------------------------

def trim_rgba(img: Image.Image, pad: int = 0) -> Image.Image:
    bbox = img.getbbox()
    if not bbox:
        return img
    cropped = img.crop(bbox)
    if pad <= 0:
        return cropped
    out = Image.new("RGBA", (cropped.width + pad * 2, cropped.height + pad * 2), (0, 0, 0, 0))
    out.paste(cropped, (pad, pad))
    return out


def remove_small_islands(img: Image.Image, min_ratio: float = 0.012, min_abs: int = 4) -> Image.Image:
    """Remove disconnected tiny floating pixel speckles."""
    arr = np.array(img.convert("RGBA"))
    h, w, _ = arr.shape
    opaque = arr[..., 3] >= 128
    visited = np.zeros((h, w), dtype=bool)
    components = []

    for y in range(h):
        for x in range(w):
            if opaque[y, x] and not visited[y, x]:
                comp = []
                q = collections.deque([(y, x)])
                visited[y, x] = True
                while q:
                    cy, cx = q.popleft()
                    comp.append((cy, cx))
                    for dy in (-1, 0, 1):
                        for dx in (-1, 0, 1):
                            if dy == 0 and dx == 0:
                                continue
                            ny, nx = cy + dy, cx + dx
                            if 0 <= ny < h and 0 <= nx < w and opaque[ny, nx] and not visited[ny, nx]:
                                visited[ny, nx] = True
                                q.append((ny, nx))
                components.append(comp)

    if not components:
        return img
    largest = max(len(c) for c in components)
    threshold = max(min_abs, int(largest * min_ratio))
    for comp in components:
        if len(comp) < threshold:
            for cy, cx in comp:
                arr[cy, cx] = (0, 0, 0, 0)
    return Image.fromarray(arr, "RGBA")


def add_pixel_outline(img: Image.Image, outline_rgb: Tuple[int, int, int]) -> Image.Image:
    """Add a crisp 1px 4-connected pixel-art outline around the opaque silhouette."""
    img = trim_rgba(img, pad=1)
    arr = np.array(img.convert("RGBA"))
    opaque = arr[..., 3] >= 128
    padded = np.pad(opaque, 1, mode="constant", constant_values=False)
    dilated = (
        padded[:-2, 1:-1]
        | padded[2:, 1:-1]
        | padded[1:-1, :-2]
        | padded[1:-1, 2:]
    )
    edge = dilated & (~opaque)
    arr[edge, :3] = outline_rgb
    arr[edge, 3] = 255
    return Image.fromarray(arr, "RGBA")


def downscale_crisp_rgba(img: Image.Image, target_size: int) -> Image.Image:
    """
    Contrast-preserving pixel downscaler:
    Fits the longest side to `target_size` while keeping crisp edges via
    unsharp detail boost + premultiplied alpha area downscale + binary alpha snap.
    """
    w, h = img.size
    scale = target_size / float(max(w, h))
    nw = max(1, int(round(w * scale)))
    nh = max(1, int(round(h * scale)))

    arr = np.array(img.convert("RGBA")).astype(np.float32)
    alpha = arr[..., 3:4] / 255.0
    # Premultiply RGB by alpha so transparent black never bleeds dark fringes
    premul_rgb = arr[..., :3] * alpha

    rgb_small = np.array(
        Image.fromarray(np.clip(premul_rgb, 0, 255).astype(np.uint8)).resize((nw, nh), Image.Resampling.BOX)
    ).astype(np.float32)
    a_small = np.array(
        Image.fromarray(arr[..., 3].astype(np.uint8)).resize((nw, nh), Image.Resampling.BOX)
    ).astype(np.float32)

    out = np.zeros((nh, nw, 4), dtype=np.uint8)
    mask = a_small >= 115.0
    if np.any(mask):
        unpremul = np.clip(rgb_small[mask] / (a_small[mask, None] / 255.0), 0, 255)
        out[mask, :3] = unpremul.astype(np.uint8)
        out[mask, 3] = 255
    return Image.fromarray(out, "RGBA")


def pixelize_contrast_aware(img: Image.Image, target_size: int) -> Image.Image:
    """
    Zero-GPU contrast-aware pixelizer (inspired by PixelOE):
    Preserves crisp dark outlines and bright specular glints during downscaling by
    scoring pixels in each target cell by local luminance deviation and voting cleanly
    within opaque regions.
    """
    import cv2

    w, h = img.size
    scale = target_size / float(max(w, h))
    nw = max(1, int(round(w * scale)))
    nh = max(1, int(round(h * scale)))

    arr = np.array(img.convert("RGBA"))
    rgb = arr[..., :3].astype(np.float32)
    alpha = arr[..., 3] >= 128

    # Compute grayscale luminance & local contrast (deviation from local median)
    gray = cv2.cvtColor(arr[..., :3], cv2.COLOR_RGB2GRAY).astype(np.float32)
    k = max(3, int(round(max(w, h) / float(target_size))) | 1)
    k = min(k, 15)
    local_mean = cv2.blur(gray, (k, k))
    contrast = np.abs(gray - local_mean)

    out = np.zeros((nh, nw, 4), dtype=np.uint8)
    ys = np.linspace(0, h, nh + 1, dtype=int)
    xs = np.linspace(0, w, nw + 1, dtype=int)

    for gy in range(nh):
        y0, y1 = ys[gy], max(ys[gy] + 1, ys[gy + 1])
        for gx in range(nw):
            x0, x1 = xs[gx], max(xs[gx] + 1, xs[gx + 1])
            cell_a = alpha[y0:y1, x0:x1]
            occ = float(np.mean(cell_a))
            if occ < 0.42:
                continue

            cell_rgb = rgb[y0:y1, x0:x1][cell_a]
            cell_gray = gray[y0:y1, x0:x1][cell_a]
            cell_c = contrast[y0:y1, x0:x1][cell_a]

            # Preserve strong dark interior linework or crisp highlights if present in cell
            max_c = float(np.max(cell_c)) if cell_c.size else 0.0
            if max_c > 36.0 and cell_rgb.shape[0] >= 4:
                # Pick median of top-30% highest-contrast pixels in the cell
                thresh = np.percentile(cell_c, 70)
                hi = cell_rgb[cell_c >= thresh]
                # If interior dark outline dominates high-contrast pixels, keep it crisp
                chosen = np.median(hi, axis=0)
            else:
                # Smooth flat or shaded area -> clean median color (zero muddy blending)
                chosen = np.median(cell_rgb, axis=0)

            out[gy, gx, :3] = np.clip(chosen, 0, 255).astype(np.uint8)
            out[gy, gx, 3] = 255

    return Image.fromarray(out, "RGBA")


def pixelize_with_proper(img: Image.Image, num_colors: int = 32) -> Image.Image:
    """Run proper-pixel-art 2.0 automatic grid recovery on AI pixel-art images."""
    from proper_pixel_art import PixelateConfig, pixelate as ppa_pixelate

    cfg = PixelateConfig(scale_result=1, transparent_background=True)
    res = ppa_pixelate(img.convert("RGBA"), config=cfg)
    return res.image.convert("RGBA")


def make_preview_zoom(img: Image.Image, zoom: int = 4, anchor: Optional[Tuple[int, int]] = None) -> Image.Image:
    """Render a crisp nearest-neighbor zoomed preview over a subtle checkerboard."""
    zw, zh = img.width * zoom, img.height * zoom
    bg = Image.new("RGBA", (zw, zh), (0, 0, 0, 255))
    draw = ImageDraw.Draw(bg)
    cell = max(4, zoom * 2)
    for y in range(0, zh, cell):
        for x in range(0, zw, cell):
            c = (44, 42, 54, 255) if ((x // cell + y // cell) % 2 == 0) else (56, 54, 68, 255)
            draw.rectangle([x, y, x + cell - 1, y + cell - 1], fill=c)

    up = img.resize((zw, zh), Image.Resampling.NEAREST)
    bg.alpha_composite(up)

    if anchor:
        ax, ay = anchor[0] * zoom, anchor[1] * zoom
        draw.line([(ax - 6, ay), (ax + 6, ay)], fill=(255, 80, 120, 220), width=1)
        draw.line([(ax, ay - 6), (ax, ay + 6)], fill=(255, 80, 120, 220), width=1)
    return bg


def fit_to_canvas(img: Image.Image, canvas_w: int, canvas_h: int) -> Image.Image:
    """Place sprite bottom-centered inside a fixed canvas (useful for uniform tiles/buildings)."""
    if img.width > canvas_w or img.height > canvas_h:
        scale = min(canvas_w / img.width, canvas_h / img.height)
        img = img.resize(
            (max(1, int(round(img.width * scale))), max(1, int(round(img.height * scale)))),
            Image.Resampling.NEAREST,
        )
    out = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
    ox = (canvas_w - img.width) // 2
    oy = canvas_h - img.height
    out.paste(img, (ox, oy), img)
    return out


# ---------------------------------------------------------------------------
# Subcommand: process
# ---------------------------------------------------------------------------

def cmd_process(args):
    src = Image.open(args.input).convert("RGBA")
    if not args.keep_bg:
        src = clean_background(
            src,
            bg_hex=args.bg_color,
            tolerance=args.tolerance,
            remove_holes=args.remove_holes,
            despill_passes=args.despill,
        )
    src = trim_rgba(src, pad=2)

    if args.engine == "contrast":
        pix = pixelize_contrast_aware(src, target_size=args.size)
    elif args.engine == "proper":
        pix = pixelize_with_proper(src, num_colors=args.proper_colors)
        if args.size and max(pix.size) > args.size * 1.4:
            pix = downscale_crisp_rgba(pix, target_size=args.size)
    else:
        pix = downscale_crisp_rgba(src, target_size=args.size)

    pix = remove_small_islands(pix)
    pix = trim_rgba(pix, pad=0)

    pal_rgb, outline_rgb = load_master_palette(
        args.ramps.split(",") if args.ramps else None,
        args.exclude_ramps.split(",") if args.exclude_ramps else None,
    )
    if args.palette:
        pix = quantize_to_palette(pix, pal_rgb, dither=args.dither)

    if args.outline:
        pix = add_pixel_outline(pix, outline_rgb)

    if args.canvas:
        cw, ch = map(int, args.canvas.lower().split("x"))
        pix = fit_to_canvas(pix, cw, ch)

    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    pix.save(out_path, optimize=True)

    anchor_x = pix.width // 2
    anchor_y = pix.height - args.anchor_offset
    meta = {
        "name": out_path.stem,
        "width": pix.width,
        "height": pix.height,
        "anchorX": anchor_x,
        "anchorY": anchor_y,
        "category": args.category,
        "engine": args.engine,
    }
    out_path.with_suffix(".meta.json").write_text(json.dumps(meta, indent=2))

    # Save 4x preview for visual inspection
    PREVIEW_DIR.mkdir(parents=True, exist_ok=True)
    preview_path = PREVIEW_DIR / f"{out_path.stem}_4x.png"
    make_preview_zoom(pix, zoom=4, anchor=(anchor_x, anchor_y)).save(preview_path, optimize=True)

    print(f"Saved 1x pixel art: {out_path} ({pix.width}x{pix.height})")
    print(f"Saved 4x preview  : {preview_path}")


# ---------------------------------------------------------------------------
# Subcommand: tiles
# ---------------------------------------------------------------------------

def cmd_tiles(args):
    import iso_tiles

    out = FINAL_DIR / "tiles"
    written = iso_tiles.generate_all_tiles(out)
    print(f"Generated {len(written)} exact 2:1 isometric tiles in {out}")


# ---------------------------------------------------------------------------
# Subcommand: pack (Atlas Packer + Contact Sheet)
# ---------------------------------------------------------------------------

def cmd_pack(args):
    sprites = sorted(FINAL_DIR.rglob("*.png"))
    if not sprites:
        print(f"No sprites found in {FINAL_DIR}", file=sys.stderr)
        sys.exit(1)

    items = []
    for p in sprites:
        im = Image.open(p).convert("RGBA")
        meta_p = p.with_suffix(".meta.json")
        meta = json.loads(meta_p.read_text()) if meta_p.exists() else {}
        items.append((p.stem, im, meta))

    # Sort tallest-first for compact shelf packing
    items.sort(key=lambda t: (-t[1].height, -t[1].width, t[0]))
    pad = args.padding
    max_w = args.max_width

    x, y, row_h = pad, pad, 0
    placements = []
    used_w = 0
    for name, im, meta in items:
        if x + im.width + pad > max_w:
            x = pad
            y += row_h + pad
            row_h = 0
        placements.append((name, im, meta, x, y))
        x += im.width + pad
        used_w = max(used_w, x)
        row_h = max(row_h, im.height)

    atlas_w = min(max_w, max(64, used_w))
    atlas_h = max(64, y + row_h + pad)
    atlas = Image.new("RGBA", (atlas_w, atlas_h), (0, 0, 0, 0))
    frames = {}

    for name, im, meta, px, py in placements:
        atlas.paste(im, (px, py), im)
        frames[name] = {
            "x": px,
            "y": py,
            "w": im.width,
            "h": im.height,
            "anchorX": meta.get("anchorX", im.width // 2),
            "anchorY": meta.get("anchorY", im.height),
            "category": meta.get("category", "sprite"),
        }

    ATLAS_OUT_DIR.mkdir(parents=True, exist_ok=True)
    atlas_png = ATLAS_OUT_DIR / "atlas.png"
    atlas_json = ATLAS_OUT_DIR / "atlas.json"
    atlas.save(atlas_png, optimize=True)
    atlas_json.write_text(
        json.dumps(
            {
                "image": "sprites/atlas.png",
                "width": atlas_w,
                "height": atlas_h,
                "spriteCount": len(frames),
                "frames": frames,
            },
            indent=2,
        )
    )

    # Also build a labeled 3x Contact Sheet in previews/
    PREVIEW_DIR.mkdir(parents=True, exist_ok=True)
    cols = 4
    cell_w, cell_h = 260, 220
    rows = math.ceil(len(items) / cols)
    sheet = Image.new("RGBA", (cols * cell_w, rows * cell_h), (26, 22, 34, 255))
    draw = ImageDraw.Draw(sheet)
    for idx, (name, im, meta) in enumerate(items):
        r, c = divmod(idx, cols)
        ox, oy = c * cell_w, r * cell_h
        draw.rectangle([ox + 6, oy + 6, ox + cell_w - 6, oy + cell_h - 6], fill=(38, 34, 48, 255), outline=(72, 66, 86, 255))
        zoom = max(1, min(4, min((cell_w - 28) // max(1, im.width), (cell_h - 48) // max(1, im.height))))
        up = im.resize((im.width * zoom, im.height * zoom), Image.Resampling.NEAREST)
        sx = ox + (cell_w - up.width) // 2
        sy = oy + 14 + (cell_h - 46 - up.height) // 2
        sheet.alpha_composite(up, (sx, sy))
        draw.text((ox + 14, oy + cell_h - 24), f"{name} ({im.width}x{im.height} @{zoom}x)", fill=(235, 232, 240, 255))

    sheet_path = PREVIEW_DIR / "contact_sheet.png"
    sheet.save(sheet_path, optimize=True)
    print(f"Packed {len(frames)} sprites -> {atlas_png} ({atlas_w}x{atlas_h}, {atlas_png.stat().st_size} bytes)")
    print(f"Saved contact sheet -> {sheet_path}")


# ---------------------------------------------------------------------------
# Subcommand: mockup (Live Isometric Cutaway Diorama Verification)
# ---------------------------------------------------------------------------

def cmd_mockup(args):
    tiles_dir = FINAL_DIR / "tiles"
    if not (tiles_dir / "tile_surface_grass.png").exists():
        cmd_tiles(args)

    def load_opt(subpath: str) -> Optional[Image.Image]:
        p = FINAL_DIR / subpath
        return Image.open(p).convert("RGBA") if p.exists() else None

    grass = Image.open(tiles_dir / "tile_surface_grass.png").convert("RGBA")
    path_t = Image.open(tiles_dir / "tile_surface_path.png").convert("RGBA")
    copper = Image.open(tiles_dir / "tile_mine_copper.png").convert("RGBA")
    iron = Image.open(tiles_dir / "tile_mine_iron.png").convert("RGBA")
    aether = Image.open(tiles_dir / "tile_mine_aether.png").convert("RGBA")
    rail = Image.open(tiles_dir / "tile_rail_ne.png").convert("RGBA")
    post = Image.open(tiles_dir / "prop_timber_lantern.png").convert("RGBA")

    # 1x scene canvas (256x270) then zoomed 3x nearest-neighbor for crisp viewing
    W, H = 256, 270
    scene = Image.new("RGBA", (W, H), (30, 20, 32, 255))
    draw = ImageDraw.Draw(scene)
    # Cozy sky gradient behind valley
    for y in range(95):
        t = y / 95.0
        r = int(115 + 75 * t)
        g = int(190 + 45 * t)
        b = int(235 + 15 * t)
        draw.line([(0, y), (W, y)], fill=(r, g, b, 255))

    tw, th = 64, 32

    def iso_pos(gx: int, gy: int, ox: int, oy: int) -> Tuple[int, int]:
        return (ox + (gx - gy) * (tw // 2), oy + (gx + gy) * (th // 2))

    # Draw 3x3 Surface Grass Island
    ox, oy = W // 2 - tw // 2, 48
    for gy in range(3):
        for gx in range(3):
            tile = path_t if (gx == 1) else grass
            sx, sy = iso_pos(gx, gy, ox, oy)
            scene.alpha_composite(tile, (sx, sy))

    # Place any generated surface buildings if present
    lemon = load_opt("buildings/biz_lemon_stand.png")
    if lemon:
        sx, sy = iso_pos(0, 1, ox, oy)
        scene.alpha_composite(lemon, (sx + 32 - lemon.width // 2, sy + 20 - lemon.height))

    # Draw Underground Cutaway Strips (Copper -> Iron -> Aether)
    layers = [
        ("COPPER", copper, 146, load_opt("drills/drill_copper.png")),
        ("IRON", iron, 192, None),
        ("AETHER", aether, 238, None),
    ]
    for label, tile_im, base_y, drill_im in layers:
        for gx in range(4):
            sx = 16 + gx * 56
            sy = base_y - (gx % 2) * 0
            scene.alpha_composite(tile_im, (sx, sy - 16))
            if gx in (1, 2):
                scene.alpha_composite(rail, (sx, sy - 16))
        scene.alpha_composite(post, (26, base_y - 36))
        scene.alpha_composite(post, (214, base_y - 36))
        if drill_im:
            scene.alpha_composite(drill_im, (W // 2 - drill_im.width // 2, base_y + 10 - drill_im.height))

    PREVIEW_DIR.mkdir(parents=True, exist_ok=True)
    out_1x = PREVIEW_DIR / "diorama_1x.png"
    out_3x = PREVIEW_DIR / "diorama_3x.png"
    scene.save(out_1x, optimize=True)
    scene.resize((W * 3, H * 3), Image.Resampling.NEAREST).save(out_3x, optimize=True)
    print(f"Saved diorama preview: {out_3x} ({W*3}x{H*3})")


# ---------------------------------------------------------------------------
# Subcommand: prompt (Locked Style-Consistent Prompts for generate_image)
# ---------------------------------------------------------------------------

PROMPT_TEMPLATES: Dict[str, str] = {
    "building": (
        "Single isolated 2:1 isometric pixel-art game sprite of a {subject} for a cozy farming and mining tycoon game "
        "(matching the warm cozy storybook wood-and-brass style of the reference image). "
        "Chunky readable 16-bit/32-bit pixel art, crisp dark warm-brown outlines, top-left warm sunlight, vibrant saturated colors, "
        "standing cleanly on a flat diamond footprint with NO ground tile, NO grass patch, NO drop shadow, NO text, NO UI. "
        "Centered with generous margin on a completely flat, uniform solid bright magenta (#FF00FF) background."
    ),
    "drill": (
        "Single isolated 2:1 isometric pixel-art game sprite of a {subject} heavy mining drill machine "
        "(matching the whimsical steampunk/sci-fi cutaway mining rig style of the reference image). "
        "Chunky readable 16-bit/32-bit pixel art, crisp dark outlines, glowing metallic highlights, top-left lighting, "
        "NO ground floor, NO rock wall, NO drop shadow, NO text, NO UI. "
        "Centered with generous margin on a completely flat, uniform solid bright magenta (#FF00FF) background."
    ),
    "character": (
        "Single isolated 2:1 isometric pixel-art game sprite of a cute chibi {subject} worker character "
        "(matching the cozy game charm of the reference image). "
        "Bold readable silhouette, crisp dark outlines, vibrant outfit colors, facing front-right three-quarter isometric view, "
        "NO floor shadow, NO ground, NO text. "
        "Centered with generous margin on a completely flat, uniform solid bright magenta (#FF00FF) background."
    ),
    "prop": (
        "Single isolated 2:1 isometric pixel-art game prop of a {subject} for a cozy mining empire game. "
        "Chunky readable pixel art, crisp dark warm-brown outlines, top-left sunlight, "
        "NO ground, NO shadow, NO text. "
        "Centered with generous margin on a completely flat, uniform solid bright magenta (#FF00FF) background."
    ),
}


def cmd_prompt(args):
    tpl = PROMPT_TEMPLATES[args.kind]
    print(tpl.format(subject=args.subject))


def main():
    p = argparse.ArgumentParser(description="TerraCorp Free Pixel Art Pipeline CLI")
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("process", help="Clean background, pixelize, palette-lock, and outline a sprite")
    sp.add_argument("input", help="Input raw image path")
    sp.add_argument("output", help="Output 1x pixel-art PNG path")
    sp.add_argument("--size", type=int, default=64, help="Target longest side in true pixels (default: 64)")
    sp.add_argument("--engine", choices=["proper", "crisp", "contrast"], default="proper", help="Pixelization engine (default: proper)")
    sp.add_argument("--proper-colors", type=int, default=32, help="Color count when using proper-pixel-art")
    sp.add_argument("--bg-color", default=None, help="Hex background color to key out (auto-detected if omitted)")
    sp.add_argument("--tolerance", type=float, default=38.0, help="CIELAB background removal tolerance")
    sp.add_argument("--remove-holes", action="store_true", help="Also remove enclosed interior bg-colored holes")
    sp.add_argument("--despill", type=int, default=2, help="Edge de-fringe passes (default: 2)")
    sp.add_argument("--keep-bg", action="store_true", help="Skip background removal")
    sp.add_argument("--no-palette", dest="palette", action="store_false", default=True, help="Skip master palette lock")
    sp.add_argument("--ramps", default=None, help="Comma-separated palette ramp names to restrict to")
    sp.add_argument("--exclude-ramps", default=None, help="Comma-separated palette ramp names to exclude (e.g. aether_crystal)")
    sp.add_argument("--dither", choices=["none", "bayer"], default="none", help="Dithering mode")
    sp.add_argument("--no-outline", dest="outline", action="store_false", default=True, help="Skip 1px ink outline")
    sp.add_argument("--canvas", default=None, help="Optional fixed output canvas WxH (bottom-centered)")
    sp.add_argument("--anchor-offset", type=int, default=6, help="Pixels above bottom edge for isometric pivot")
    sp.add_argument("--category", default="sprite", help="Metadata category tag (building, drill, character, prop)")
    sp.set_defaults(func=cmd_process)

    st = sub.add_parser("tiles", help="Generate exact 2:1 isometric pixel-art ground & mine strata tiles")
    st.set_defaults(func=cmd_tiles)

    sk = sub.add_parser("pack", help="Pack finalized sprites into game atlas.png + atlas.json + contact sheet")
    sk.add_argument("--padding", type=int, default=2, help="Padding between packed frames")
    sk.add_argument("--max-width", type=int, default=512, help="Maximum atlas width")
    sk.set_defaults(func=cmd_pack)

    sm = sub.add_parser("mockup", help="Render a zoomed 3x isometric cutaway diorama preview")
    sm.set_defaults(func=cmd_mockup)

    spr = sub.add_parser("prompt", help="Print a locked style prompt for generate_image")
    spr.add_argument("kind", choices=list(PROMPT_TEMPLATES.keys()))
    spr.add_argument("subject", help="What to generate (e.g. 'cozy wooden lemon stand with yellow awning')")
    spr.set_defaults(func=cmd_prompt)

    args = p.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
