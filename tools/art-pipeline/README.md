# TerraCorp Free Pixel Art Pipeline

A zero-cost, 100% local/open-source pixel art pipeline built for **TerraCorp: Mine to Empire**'s cozy isometric surface + underground cutaway world.

## Stack (100% Free & Lightweight, Zero GPU)
- **Concept / Base Generation:** Built-in image generation anchored to [`references/style_reference.jpg`](references/style_reference.jpg) on a solid chroma-key background (`#FF00FF`, or `#00FF00` for purple Aether assets).
- **Grid Recovery & Pixelization:** [`proper-pixel-art`](https://github.com/KennethJAllen/proper-pixel-art) (MIT) + OpenCV/NumPy/SciPy/Pillow.
- **Color Unification:** Locked 48-color cozy isometric master palette ([`palette.json`](palette.json)) matched in perceptual CIELAB space.
- **Exact Terrain Geometry:** Procedural 2:1 pixel-perfect isometric tile & strata generator ([`iso_tiles.py`](iso_tiles.py)).
- **Atlas Packing:** Automatic spritesheet packer exporting `app/src/main/assets/sprites/atlas.png` + `atlas.json` and a 4x QA contact sheet.

## Setup (One-Time, ~15s)
```bash
python3 -m venv tools/art-pipeline/.venv
tools/art-pipeline/.venv/bin/pip install -r tools/art-pipeline/requirements.txt
```

## Asset Size & Projection Standards
| Category | Base Resolution | Isometric Footprint | Notes |
| --- | --- | --- | --- |
| Terrain / Strata Tiles | `64×32` top (+ `16–18px` cutaway depth) | `1×1` tile | Generated via `artpipe.py tiles` |
| Surface Businesses | `64px` (small) – `80px` (HQ/large) | `1×1` or `2×2` | `--anchor-offset 10..14` |
| Underground Drills | `64px` – `72px` | `1×1` | `--anchor-offset 8` |
| Managers / Workers | `32px` | `0.5×0.5` | `--anchor-offset 3` |
| Ore Chunks / Props | `24px` – `40px` | `0.5×0.5` | `--anchor-offset 4` |

## Standard Workflow

### 1. Get a Locked Generation Prompt
```bash
tools/art-pipeline/.venv/bin/python tools/art-pipeline/artpipe.py prompt building "cozy corner bakery with brick chimney and bread awning"
```
Generate the raw sprite referencing `tools/art-pipeline/references/style_reference.jpg`.
- Use `#FF00FF` solid magenta background for normal assets.
- Use `#00FF00` solid green background for purple **Aether** assets so crystals never get keyed out.

### 2. Convert Raw Render → True 1:1 Game Pixel Art
```bash
tools/art-pipeline/.venv/bin/python tools/art-pipeline/artpipe.py process \
  <raw_image> \
  tools/art-pipeline/sprites/final/buildings/biz_bakery.png \
  --engine proper \
  --size 64 \
  --remove-holes \
  --tolerance 45 \
  --exclude-ramps aether_crystal \
  --category building \
  --anchor-offset 12
```
*(Omit `--exclude-ramps aether_crystal` for Aether assets.)*

### 3. Visual QA
Inspect `tools/art-pipeline/previews/<name>_4x.png` to verify:
- Zero chroma fringe or floating speckles
- Clean 1px `#1e1420` warm dark outline
- Crisp silhouette and bottom-center anchor crosshair

### 4. Generate Tiles, Pack Atlas & Preview Diorama
```bash
PY=tools/art-pipeline/.venv/bin/python
$PY tools/art-pipeline/artpipe.py tiles
$PY tools/art-pipeline/artpipe.py pack
$PY tools/art-pipeline/artpipe.py mockup
```
Outputs:
- Game atlas: `app/src/main/assets/sprites/atlas.png` + `atlas.json`
- Visual QA sheets: `tools/art-pipeline/previews/contact_sheet.png` & `diorama_3x.png`
