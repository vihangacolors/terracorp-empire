// Isometric Business Valley Renderer for TerraCorp: Mine to Empire
(function () {
  const TW = 64;
  const TH = 32;

  // 6x5 cozy valley grid: 0 = grass, 1 = dirt path
  const GRID_W = 6;
  const GRID_H = 5;
  const ROAD_TILES = new Set([
    '2,0', '2,1', '2,2', '2,3', '2,4',
    '1,2', '3,2', '4,2'
  ]);

  // 9 business plot placements in painter's order (gx + gy ascending)
  const PLOTS = [
    { id: 'lemon',   gx: 1, gy: 0, sprite: 'biz_lemon_stand', scale: 0.92 },
    { id: 'bakery',  gx: 3, gy: 0, sprite: 'biz_bakery',      scale: 0.92 },
    { id: 'coffee',  gx: 0, gy: 1, sprite: null,              scale: 1.0  },
    { id: 'mill',    gx: 4, gy: 1, sprite: 'biz_mill',        scale: 0.94 },
    { id: 'truck',   gx: 1, gy: 3, sprite: null,              scale: 1.0  },
    { id: 'foundry', gx: 3, gy: 3, sprite: 'biz_foundry',     scale: 0.94 },
    { id: 'chip',    gx: 0, gy: 4, sprite: null,              scale: 1.0  },
    { id: 'orbit',   gx: 4, gy: 4, sprite: null,              scale: 1.0  },
    { id: 'hq',      gx: 5, gy: 2, sprite: 'biz_hq',          scale: 0.98 }
  ];

  // Decorative lantern posts along the road
  const LANTERNS = [
    { gx: 2, gy: 1 },
    { gx: 2, gy: 3 },
    { gx: 4, gy: 2 }
  ];

  let canvas = null;
  let ctx = null;
  let atlasImg = null;
  let atlasReady = false;
  let atlasData = null;

  let camX = 0;
  let camY = 0;
  let zoom = 1.2;
  let selectedId = 'lemon';
  let animTime = 0;
  let dragging = false;
  let dragMoved = false;
  let dragStartX = 0;
  let dragStartY = 0;
  let camStartX = 0;
  let camStartY = 0;
  let popups = [];
  let prevProgress = {};
  let onSelectCb = null;
  let hitBoxes = [];

  function init(opts) {
    canvas = opts.canvas;
    if (!canvas) return;
    ctx = canvas.getContext('2d');
    onSelectCb = opts.onSelect || null;
    atlasData = window.SPRITE_ATLAS || null;

    atlasImg = new Image();
    atlasImg.onload = () => { atlasReady = true; };
    atlasImg.src = 'sprites/atlas.png';

    // Pointer pan & tap-to-select
    canvas.addEventListener('pointerdown', (e) => {
      dragging = true;
      dragMoved = false;
      dragStartX = e.clientX;
      dragStartY = e.clientY;
      camStartX = camX;
      camStartY = camY;
      canvas.setPointerCapture(e.pointerId);
    });

    canvas.addEventListener('pointermove', (e) => {
      if (!dragging) return;
      const dx = e.clientX - dragStartX;
      const dy = e.clientY - dragStartY;
      if (Math.hypot(dx, dy) > 6) dragMoved = true;
      if (dragMoved) {
        camX = Math.max(-220, Math.min(220, camStartX + dx));
        camY = Math.max(-140, Math.min(160, camStartY + dy));
      }
    });

    canvas.addEventListener('pointerup', (e) => {
      if (!dragging) return;
      dragging = false;
      if (!dragMoved) {
        const rect = canvas.getBoundingClientRect();
        handleTap(e.clientX - rect.left, e.clientY - rect.top);
      }
    });

    canvas.addEventListener('pointercancel', () => { dragging = false; });
    resize();
  }

  function resize() {
    if (!canvas) return;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const w = canvas.clientWidth || 360;
    const h = canvas.clientHeight || 270;
    if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(h * dpr);
    }
  }

  function setZoom(delta) {
    zoom = Math.max(1.05, Math.min(2.6, zoom + delta));
  }

  function resetCamera() {
    camX = 0;
    camY = 0;
    zoom = 1.2;
  }

  function selectPlot(id) {
    selectedId = id;
    if (onSelectCb) onSelectCb(id);
  }

  function getSelected() {
    return selectedId;
  }

  function isoToWorld(gx, gy) {
    return {
      x: (gx - gy) * (TW / 2),
      y: (gx + gy) * (TH / 2)
    };
  }

  function drawFrame(name, wx, wy, scale = 1, alpha = 1) {
    if (!atlasReady || !atlasData || !atlasData.frames[name]) return false;
    const f = atlasData.frames[name];
    const dw = Math.round(f.w * scale);
    const dh = Math.round(f.h * scale);
    const dx = Math.round(wx - f.anchorX * scale);
    const dy = Math.round(wy - f.anchorY * scale);
    if (alpha < 1) ctx.globalAlpha = alpha;
    ctx.drawImage(atlasImg, f.x, f.y, f.w, f.h, dx, dy, dw, dh);
    if (alpha < 1) ctx.globalAlpha = 1;
    return { x: dx, y: dy, w: dw, h: dh };
  }

  // Crisp procedural pixel-art mini-building fallback for businesses awaiting custom sprites
  function drawFallbackBuilding(b, wx, wy) {
    const c = b.color || '#f59e0b';
    const ink = '#1e1420';
    // Base isometric walls
    ctx.fillStyle = ink;
    ctx.beginPath();
    ctx.moveTo(wx, wy - 36);
    ctx.lineTo(wx + 24, wy - 24);
    ctx.lineTo(wx + 24, wy - 6);
    ctx.lineTo(wx, wy + 6);
    ctx.lineTo(wx - 24, wy - 6);
    ctx.lineTo(wx - 24, wy - 24);
    ctx.closePath();
    ctx.fill();

    // Left sunlit wall
    ctx.fillStyle = '#d9dee8';
    ctx.beginPath();
    ctx.moveTo(wx - 22, wy - 23);
    ctx.lineTo(wx, wy - 12);
    ctx.lineTo(wx, wy + 4);
    ctx.lineTo(wx - 22, wy - 7);
    ctx.closePath();
    ctx.fill();

    // Right shaded wall
    ctx.fillStyle = '#a5a7b4';
    ctx.beginPath();
    ctx.moveTo(wx, wy - 12);
    ctx.lineTo(wx + 22, wy - 23);
    ctx.lineTo(wx + 22, wy - 7);
    ctx.lineTo(wx, wy + 4);
    ctx.closePath();
    ctx.fill();

    // Colored roof accent
    ctx.fillStyle = c;
    ctx.beginPath();
    ctx.moveTo(wx, wy - 34);
    ctx.lineTo(wx + 22, wy - 23);
    ctx.lineTo(wx, wy - 12);
    ctx.lineTo(wx - 22, wy - 23);
    ctx.closePath();
    ctx.fill();

    // Glowing window
    ctx.fillStyle = '#fff07a';
    ctx.fillRect(Math.round(wx - 14), Math.round(wy - 12), 6, 6);
    ctx.fillRect(Math.round(wx + 7), Math.round(wy - 14), 6, 6);

    return { x: wx - 24, y: wy - 36, w: 48, h: 42 };
  }

  function drawForSalePlot(wx, wy, affordable) {
    // Wooden construction stakes & rope diamond
    ctx.strokeStyle = affordable ? '#facc15' : '#8c522b';
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.moveTo(wx, wy - 12);
    ctx.lineTo(wx + 22, wy - 1);
    ctx.lineTo(wx, wy + 10);
    ctx.lineTo(wx - 22, wy - 1);
    ctx.closePath();
    ctx.stroke();

    // Tiny wooden sign post in center
    ctx.fillStyle = '#1e1420';
    ctx.fillRect(Math.round(wx - 2), Math.round(wy - 14), 4, 14);
    ctx.fillRect(Math.round(wx - 10), Math.round(wy - 18), 20, 10);
    ctx.fillStyle = affordable ? '#f7c325' : '#bf7c43';
    ctx.fillRect(Math.round(wx - 9), Math.round(wy - 17), 18, 8);
    ctx.fillStyle = '#1e1420';
    ctx.fillRect(Math.round(wx - 6), Math.round(wy - 14), 12, 2);
  }

  function drawIsoHighlight(wx, wy, color) {
    ctx.strokeStyle = color;
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(wx, wy - 16);
    ctx.lineTo(wx + 31, wy);
    ctx.lineTo(wx, wy + 16);
    ctx.lineTo(wx - 31, wy);
    ctx.closePath();
    ctx.stroke();
  }

  function handleTap(sx, sy) {
    for (let i = hitBoxes.length - 1; i >= 0; i--) {
      const hb = hitBoxes[i];
      if (sx >= hb.x && sx <= hb.x + hb.w && sy >= hb.y && sy <= hb.y + hb.h) {
        selectPlot(hb.id);
        return;
      }
    }
  }

  function render(dt, state, businesses, fmtMoney, getBizCycleIncome) {
    if (!canvas || !ctx) return;
    resize();
    animTime += dt;

    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const cssW = canvas.width / dpr;
    const cssH = canvas.height / dpr;

    ctx.save();
    ctx.scale(dpr, dpr);
    ctx.imageSmoothingEnabled = false;

    // 1. Cozy Sky Backdrop
    const sky = ctx.createLinearGradient(0, 0, 0, cssH);
    sky.addColorStop(0, '#60b6e8');
    sky.addColorStop(0.55, '#bae6fd');
    sky.addColorStop(1, '#1e3a2f');
    ctx.fillStyle = sky;
    ctx.fillRect(0, 0, cssW, cssH);

    // Drifting pixel clouds
    ctx.fillStyle = 'rgba(255,255,255,0.65)';
    for (let i = 0; i < 3; i++) {
      const cx = ((animTime * (8 + i * 3) + i * 140) % (cssW + 100)) - 50;
      const cy = 18 + i * 16;
      ctx.fillRect(Math.round(cx), cy, 34, 8);
      ctx.fillRect(Math.round(cx + 8), cy - 5, 18, 6);
    }

    // Center camera on the 6x5 valley island
    const originX = cssW / 2 + camX;
    const originY = cssH * 0.28 + camY;

    ctx.save();
    ctx.translate(originX, originY);
    ctx.scale(zoom, zoom);

    // 2. Draw 6x5 Isometric Valley Terrain
    for (let gy = 0; gy < GRID_H; gy++) {
      for (let gx = 0; gx < GRID_W; gx++) {
        const pos = isoToWorld(gx, gy);
        const isRoad = ROAD_TILES.has(`${gx},${gy}`);
        drawFrame(isRoad ? 'tile_surface_path' : 'tile_surface_grass', pos.x, pos.y + 16);
      }
    }

    // 3. Collect & Painter-Sort Entities (Lanterns + 9 Business Plots)
    const entities = [];
    LANTERNS.forEach((l) => {
      entities.push({ kind: 'lantern', gx: l.gx, gy: l.gy, depth: l.gx + l.gy + 0.1 });
    });
    PLOTS.forEach((p) => {
      const b = businesses.find((x) => x.id === p.id);
      if (b) entities.push({ kind: 'plot', plot: p, biz: b, gx: p.gx, gy: p.gy, depth: p.gx + p.gy + 0.2 });
    });
    entities.sort((a, b) => a.depth - b.depth);

    hitBoxes = [];
    const matrix = ctx.getTransform();

    // 4. Draw Entities
    for (const ent of entities) {
      const pos = isoToWorld(ent.gx, ent.gy);
      if (ent.kind === 'lantern') {
        drawFrame('prop_timber_lantern', pos.x + 18, pos.y + 4, 0.72);
        continue;
      }

      const p = ent.plot;
      const b = ent.biz;
      const d = state.biz[b.id];
      const isSelected = selectedId === b.id;

      // Detect cycle completion for floating +$ popup
      const prevP = prevProgress[b.id] || 0;
      if (d.level > 0 && prevP > 0 && d.progress < prevP) {
        popups.push({
          wx: pos.x,
          wy: pos.y - 38,
          text: `+${fmtMoney(getBizCycleIncome(b))}`,
          life: 1.15
        });
      }
      prevProgress[b.id] = d.progress;

      if (isSelected) {
        drawIsoHighlight(pos.x, pos.y, '#fde047');
      }

      let box;
      if (d.level === 0) {
        const affordable = state.cash >= b.baseCost;
        drawForSalePlot(pos.x, pos.y, affordable);
        box = { x: pos.x - 28, y: pos.y - 24, w: 56, h: 40 };
      } else {
        if (p.sprite) {
          box = drawFrame(p.sprite, pos.x, pos.y + 6, p.scale) || { x: pos.x - 28, y: pos.y - 44, w: 56, h: 50 };
        } else {
          box = drawFallbackBuilding(b, pos.x, pos.y + 2);
        }

        // Animated manager character bobbing beside managed businesses
        if (d.manager) {
          const bob = Math.sin(animTime * 5 + ent.gx) * 1.5;
          drawFrame('char_miner', pos.x + 18, pos.y + 10 + bob, 0.65);
        }

        // Cycle progress bar & LV pill
        const bw = 30;
        const bx = Math.round(pos.x - bw / 2);
        const by = Math.round(box.y - 6);
        const pct = Math.min(1, d.progress / b.cycle);

        ctx.fillStyle = '#1e1420';
        ctx.fillRect(bx - 1, by - 1, bw + 2, 5);
        ctx.fillStyle = d.manager ? '#2ee67a' : '#f7c325';
        ctx.fillRect(bx, by, Math.round(bw * pct), 3);

        // Compact LV badge
        ctx.font = 'bold 7px sans-serif';
        ctx.textAlign = 'center';
        ctx.fillStyle = '#1e1420';
        ctx.fillRect(Math.round(pos.x - 13), by - 10, 26, 9);
        ctx.fillStyle = isSelected ? '#fde047' : '#ffffff';
        ctx.fillText(`LV ${d.level}`, pos.x, by - 3);
      }

      // Record screen-space hitbox for crisp tapping
      const tlX = (box.x * matrix.a + matrix.e) / dpr;
      const tlY = (box.y * matrix.d + matrix.f) / dpr;
      const sw = (box.w * matrix.a) / dpr;
      const sh = (box.h * matrix.d) / dpr;
      hitBoxes.push({ id: b.id, x: tlX - 4, y: tlY - 8, w: sw + 8, h: sh + 12 });
    }

    // 5. Floating Income Popups
    for (let i = popups.length - 1; i >= 0; i--) {
      const pop = popups[i];
      pop.life -= dt;
      pop.wy -= dt * 16;
      if (pop.life <= 0) {
        popups.splice(i, 1);
        continue;
      }
      ctx.globalAlpha = Math.min(1, pop.life * 1.6);
      ctx.font = 'bold 8px sans-serif';
      ctx.textAlign = 'center';
      ctx.fillStyle = '#1e1420';
      ctx.fillText(pop.text, pop.wx + 1, pop.wy + 1);
      ctx.fillStyle = '#4ade80';
      ctx.fillText(pop.text, pop.wx, pop.wy);
      ctx.globalAlpha = 1;
    }

    ctx.restore();
    ctx.restore();
  }

  window.EmpireIso = {
    init,
    resize,
    render,
    setZoom,
    resetCamera,
    selectPlot,
    getSelected
  };
})();
