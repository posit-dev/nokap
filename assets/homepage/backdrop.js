// The homepage hero's animated backdrop: a viewfinder. Over a faint grid, capture frames find
// things to shoot (closing in with their corner brackets, settling with their selector and size),
// take them with a flash and a few sparks of the cap's red, and let them go. Under the pointer,
// crosshairs and their coordinates; a click there takes a capture of its own. It's faint behind
// the logo, tagline and text, paused out of view, and still with reduced motion.
(() => {
  "use strict";

  const hero = document.querySelector(".gd-hero");
  if (!hero) return;
  const canvas = document.createElement("canvas");
  canvas.id = "nk-backdrop";
  canvas.setAttribute("aria-hidden", "true");
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  hero.prepend(canvas);

  const motion = window.matchMedia("(prefers-reduced-motion: reduce)");
  const root = document.documentElement;
  const isDark = () =>
    root.classList.contains("quarto-dark") ||
    document.body.classList.contains("quarto-dark") ||
    root.getAttribute("data-bs-theme") === "dark";

  const rand = (lo, hi) => lo + Math.random() * (hi - lo);
  const pick = (items) => items[(Math.random() * items.length) | 0];
  const clamp = (x, lo, hi) => Math.min(hi, Math.max(lo, x));
  const smooth = (lo, hi, x) => {
    const k = clamp((x - lo) / (hi - lo), 0, 1);
    return k * k * (3 - 2 * k);
  };
  const back = (k) => 1 + 2.2 * (k - 1) ** 3 + 1.2 * (k - 1) ** 2;
  const rgba = (c, a) => `rgba(${c[0]},${c[1]},${c[2]},${a})`;

  const THEMES = {
    light: { ink: [23, 24, 28], red: [224, 20, 47], grid: 0.1, frame: 0.42, flash: [255, 255, 255], glow: 0 },
    dark: { ink: [236, 229, 216], red: [255, 48, 72], grid: 0.09, frame: 0.5, flash: [255, 236, 214], glow: 10 },
  };
  const theme = () => (isDark() ? THEMES.dark : THEMES.light);

  // What the frames are out to capture (as a selector would name them)
  const SELECTORS = [
    "#chart",
    ".kpis",
    "table",
    "#cars table",
    "figure",
    "h1",
    ".card",
    "main > section",
    "svg",
    "img.hero",
    ".gt_table",
    "#report",
    "canvas",
    "[data-panel]",
    "nav",
    "pre",
  ];

  /* ── The layout ───────────────────────────────────────────────────────────────────────────── */

  // The canvas's size (in CSS pixels); the logo and tagline's box in it, which is kept clear; and
  // the page's text over it, kept nearly so
  let W = 0;
  let H = 0;
  let dpr = 1;
  const focus = { left: 0, right: 0, top: 0, bottom: 0 };
  let texts = [];
  const TEXTS = ["#quarto-document-content > p", ".nk-cta", ".nk-stats", "#quarto-margin-sidebar", ".margin-sidebar"];
  const G = 24;
  let ox = 0;
  let oy = 0;

  const gap = (r, x, y) =>
    Math.hypot(Math.max(r.left - x, 0, x - r.right), Math.max(r.top - y, 0, y - r.bottom));
  const clearing = (x, y, over = 0.2) => {
    let k = 0.08 + 0.92 * smooth(0, 150, gap(focus, x, y));
    for (const r of texts) k = Math.min(k, over + (1 - over) * smooth(0, 80, gap(r, x, y)));
    return k;
  };
  const overlaps = (a, b, pad = 0) =>
    a.x < b.right + pad && a.x + a.w > b.left - pad && a.y < b.bottom + pad && a.y + a.h > b.top - pad;

  // (A low-resolution mask of the clearing, laid over each frame, and the grid, drawn once for
  // each size and theme)
  const mask = document.createElement("canvas");
  const MASK = 8;
  const grid = document.createElement("canvas");
  let gridTheme = null;

  function layout() {
    const box = hero.getBoundingClientRect();
    const nav = document.getElementById("quarto-header");
    const navHeight = nav ? nav.offsetHeight : 0;
    const heroTop = box.top + window.scrollY;
    const top = navHeight - heroTop;
    const width = root.clientWidth;
    const height = Math.round(heroTop - navHeight + box.height + Math.min(420, window.innerHeight * 0.5));
    canvas.style.left = `${-box.left}px`;
    canvas.style.top = `${top}px`;
    canvas.style.width = `${width}px`;
    canvas.style.height = `${height}px`;

    const parts = Array.from(hero.querySelectorAll(".nk-live, .gd-hero-logo, .gd-hero-tagline"))
      .map((el) => el.getBoundingClientRect())
      .filter((r) => r.width > 0 && r.height > 0);
    if (parts.length > 0) {
      focus.left = Math.min(...parts.map((r) => r.left));
      focus.right = Math.max(...parts.map((r) => r.right));
      focus.top = Math.min(...parts.map((r) => r.top)) - box.top - top;
      focus.bottom = Math.max(...parts.map((r) => r.bottom)) - box.top - top;
    } else {
      focus.left = width * 0.3;
      focus.right = width * 0.7;
      focus.top = height * 0.15;
      focus.bottom = height * 0.45;
    }
    texts = TEXTS.flatMap((selector) => Array.from(document.querySelectorAll(selector)))
      .map((el) => el.getBoundingClientRect())
      .filter((r) => r.width > 0 && r.height > 0)
      .map((r) => ({
        left: r.left,
        right: r.right,
        top: r.top - box.top - top,
        bottom: r.bottom - box.top - top,
      }))
      .filter((r) => r.top < height);

    W = width;
    H = height;
    dpr = Math.min(2, window.devicePixelRatio || 1);
    canvas.width = Math.round(W * dpr);
    canvas.height = Math.round(H * dpr);
    ox = (W / 2) % G;
    oy = (((focus.top + focus.bottom) / 2) % G + G) % G;

    mask.width = Math.ceil(W / MASK);
    mask.height = Math.ceil(H / MASK);
    const mctx = mask.getContext("2d");
    const image = mctx.createImageData(mask.width, mask.height);
    for (let j = 0; j < mask.height; j++) {
      for (let i = 0; i < mask.width; i++) {
        image.data[(j * mask.width + i) * 4 + 3] = Math.round(255 * clearing((i + 0.5) * MASK, (j + 0.5) * MASK));
      }
    }
    mctx.putImageData(image, 0, 0);
    gridTheme = null;
  }

  function paintGrid(th) {
    grid.width = canvas.width;
    grid.height = canvas.height;
    const g = grid.getContext("2d");
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.fillStyle = rgba(th.ink, th.grid);
    g.strokeStyle = rgba(th.ink, th.grid * 1.4);
    g.lineWidth = 1;
    g.beginPath();
    for (let x = ox, i = 0; x < W; x += G, i++) {
      for (let y = oy, j = 0; y < H; y += G, j++) {
        // (A registration mark at every eighth point, a dot at the rest)
        if (i % 8 === 0 && j % 8 === 0) {
          g.moveTo(x - 4, y);
          g.lineTo(x + 4, y);
          g.moveTo(x, y - 4);
          g.lineTo(x, y + 4);
        } else {
          g.fillRect(x - 0.7, y - 0.7, 1.4, 1.4);
        }
      }
    }
    g.stroke();
    gridTheme = th;
  }

  /* ── The frames ───────────────────────────────────────────────────────────────────────────── */

  // Each frame searches (its brackets closing in from a wider box), locks on (snapping to the
  // grid, its label showing), holds, takes its capture (a flash, some sparks) and fades
  const SEEK = 0.9;
  const LOCK = 0.35;
  const HOLD = 1.6;
  const FADE = 0.7;
  let frames = [];
  let sparks = [];
  let t = 0;
  let nextAt = 0.4;
  let pointer = null;

  const snap = (v, o) => o + Math.round((v - o) / G) * G;

  function place(at = null) {
    for (let tries = 0; tries < 40; tries++) {
      const w = snap(rand(4, 11) * G, 0);
      const h = snap(rand(2.5, 6.5) * G, 0);
      const cx = at ? at.x : rand(0, W);
      const cy = at ? at.y : rand(G * 2, H * 0.78);
      const r = { x: snap(cx - w / 2, ox), y: snap(cy - h / 2, oy), w, h };
      if (r.x < 4 || r.y < 4 || r.x + r.w > W - 4 || r.y + r.h > H - 4) {
        if (at) return null;
        continue;
      }
      if (!at && overlaps(r, focus, 30)) continue;
      // (Nor over the text, label and all)
      if (!at && texts.some((b) => overlaps({ ...r, y: r.y - 20, h: r.h + 20 }, b, 12))) continue;
      if (!at && frames.some((f) => overlaps(r, { left: f.x, right: f.x + f.w, top: f.y, bottom: f.y + f.h }, 20))) continue;
      return r;
    }
    return null;
  }

  function spawn(at = null) {
    const r = place(at);
    if (!r) return;
    const k = rand(0.35, 0.8);
    frames.push({
      ...r,
      // (Where it seeks from: a wider box, off to one side)
      fx: r.x - r.w * k * rand(0.2, 0.8),
      fy: r.y - r.h * k * rand(0.2, 0.8),
      fw: r.w * (1 + k),
      fh: r.h * (1 + k),
      born: t - (at ? SEEK * 0.75 : 0),
      sel: pick(SELECTORS),
      flashed: false,
      quick: !!at,
    });
  }

  function shoot(f) {
    f.flashed = true;
    // (Sparks from its corners and along its edges, mostly from the bottom one)
    for (let i = 0; i < 26; i++) {
      const edge = Math.random();
      const x = edge < 0.6 ? f.x + Math.random() * f.w : pick([f.x, f.x + f.w]);
      const y = edge < 0.6 ? f.y + f.h : f.y + Math.random() * f.h;
      const a = rand(-Math.PI, 0);
      const s = rand(40, 220);
      sparks.push({ x, y, vx: Math.cos(a) * s, vy: Math.sin(a) * s * 0.7, age: 0, life: rand(0.35, 0.9) });
    }
  }

  function update(dt) {
    if (t >= nextAt && frames.length < (W < 720 ? 2 : 4)) {
      spawn();
      nextAt = t + rand(0.9, 2.1);
    }
    for (const f of frames) {
      if (!f.flashed && t - f.born >= SEEK + LOCK + (f.quick ? 0 : HOLD * 0.35)) shoot(f);
    }
    frames = frames.filter((f) => t - f.born < SEEK + LOCK + HOLD + FADE);
    for (const s of sparks) {
      s.age += dt;
      s.vx *= 1 - 1.8 * dt;
      s.vy = s.vy * (1 - 1.8 * dt) + 380 * dt;
      s.x += s.vx * dt;
      s.y += s.vy * dt;
    }
    sparks = sparks.filter((s) => s.age < s.life);
  }

  function brackets(x, y, w, h, len) {
    const l = Math.min(len, w / 2.5, h / 2.5);
    ctx.beginPath();
    ctx.moveTo(x, y + l);
    ctx.lineTo(x, y);
    ctx.lineTo(x + l, y);
    ctx.moveTo(x + w - l, y);
    ctx.lineTo(x + w, y);
    ctx.lineTo(x + w, y + l);
    ctx.moveTo(x + w, y + h - l);
    ctx.lineTo(x + w, y + h);
    ctx.lineTo(x + w - l, y + h);
    ctx.moveTo(x + l, y + h);
    ctx.lineTo(x, y + h);
    ctx.lineTo(x, y + h - l);
    ctx.stroke();
  }

  function draw() {
    const th = theme();
    if (gridTheme !== th) paintGrid(th);
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    ctx.drawImage(grid, 0, 0);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.lineCap = "square";
    ctx.font = `600 10.5px ui-monospace, SFMono-Regular, Menlo, Consolas, monospace`;
    ctx.textBaseline = "bottom";

    for (const f of frames) {
      const age = t - f.born;
      const seek = clamp(age / SEEK, 0, 1);
      const e = back(seek);
      const fade = 1 - clamp((age - SEEK - LOCK - HOLD) / FADE, 0, 1);
      const locked = seek >= 1;
      const x = f.fx + (f.x - f.fx) * e;
      const y = f.fy + (f.y - f.fy) * e;
      const w = f.fw + (f.w - f.fw) * e;
      const h = f.fh + (f.h - f.fh) * e;
      const a = th.frame * fade * smooth(0, 0.25, age);
      ctx.save();
      if (th.glow) {
        ctx.shadowColor = rgba(th.red, 0.6 * fade);
        ctx.shadowBlur = locked ? th.glow : 0;
      }
      // (Brackets in ink while it searches, in red once it's locked)
      ctx.strokeStyle = locked ? rgba(th.red, Math.min(1, a * 1.7)) : rgba(th.ink, a);
      ctx.lineWidth = locked ? 2 : 1.25;
      brackets(x, y, w, h, 14);
      ctx.restore();
      if (locked) {
        const k = clamp((age - SEEK) / LOCK, 0, 1);
        // (Marching ants around it, and its label above)
        ctx.save();
        ctx.setLineDash([4, 4]);
        ctx.lineDashOffset = -t * 18;
        ctx.strokeStyle = rgba(th.red, a * 0.75 * k);
        ctx.lineWidth = 1;
        ctx.strokeRect(f.x + 0.5, f.y + 0.5, f.w - 1, f.h - 1);
        ctx.restore();
        const label = `${f.sel}  ${Math.round(f.w)} × ${Math.round(f.h)}`;
        const tw = ctx.measureText(label).width;
        ctx.fillStyle = rgba(th.red, Math.min(1, a * 1.8) * k);
        ctx.fillRect(f.x, f.y - 17, tw + 10, 15);
        ctx.fillStyle = `rgba(255,255,255,${Math.min(1, a * 2.2) * k})`;
        ctx.fillText(label, f.x + 5, f.y - 4.5);
        // (The capture's flash)
        if (f.flashed) {
          const since = age - SEEK - LOCK - (f.quick ? 0 : HOLD * 0.35);
          const flash = 1 - clamp(since / 0.45, 0, 1);
          if (flash > 0) {
            ctx.fillStyle = rgba(th.flash, 0.55 * flash * flash);
            ctx.fillRect(f.x, f.y, f.w, f.h);
            ctx.fillStyle = rgba(th.red, 0.12 * flash);
            ctx.fillRect(f.x, f.y, f.w, f.h);
          }
        }
      } else {
        // (Its size, counting as it searches)
        ctx.fillStyle = rgba(th.ink, a * 0.9);
        ctx.fillText(`${Math.round(w)} × ${Math.round(h)}`, x + 2, y - 4);
      }
    }

    ctx.lineCap = "round";
    for (const s of sparks) {
      const k = s.age / s.life;
      ctx.strokeStyle = `hsla(${40 - 38 * k}, 100%, ${isDark() ? 70 - 20 * k : 55 - 10 * k}%, ${1 - k})`;
      ctx.lineWidth = 1.6 * (1 - 0.5 * k);
      ctx.beginPath();
      ctx.moveTo(s.x - s.vx * 0.03, s.y - s.vy * 0.03);
      ctx.lineTo(s.x, s.y);
      ctx.stroke();
    }

    // Under the pointer: crosshairs across the canvas, ruled, with the point's coordinates
    if (pointer) {
      const { x, y } = pointer;
      ctx.save();
      ctx.lineCap = "butt";
      ctx.lineWidth = 1;
      const hair = ctx.createLinearGradient(x - 260, 0, x + 260, 0);
      hair.addColorStop(0, rgba(th.red, 0));
      hair.addColorStop(0.5, rgba(th.red, 0.55));
      hair.addColorStop(1, rgba(th.red, 0));
      ctx.strokeStyle = hair;
      ctx.beginPath();
      ctx.moveTo(x - 260, y + 0.5);
      ctx.lineTo(x + 260, y + 0.5);
      ctx.stroke();
      const vert = ctx.createLinearGradient(0, y - 200, 0, y + 200);
      vert.addColorStop(0, rgba(th.red, 0));
      vert.addColorStop(0.5, rgba(th.red, 0.55));
      vert.addColorStop(1, rgba(th.red, 0));
      ctx.strokeStyle = vert;
      ctx.beginPath();
      ctx.moveTo(x + 0.5, y - 200);
      ctx.lineTo(x + 0.5, y + 200);
      ctx.stroke();
      // (Ticks along them at the grid's spacing)
      ctx.strokeStyle = rgba(th.red, 0.4);
      ctx.beginPath();
      for (let gx = snap(x - 240, ox); gx <= x + 240; gx += G) {
        const k = 1 - Math.abs(gx - x) / 260;
        ctx.moveTo(gx + 0.5, y - 3 * k);
        ctx.lineTo(gx + 0.5, y + 3 * k);
      }
      for (let gy = snap(y - 180, oy); gy <= y + 180; gy += G) {
        const k = 1 - Math.abs(gy - y) / 200;
        ctx.moveTo(x - 3 * k, gy + 0.5);
        ctx.lineTo(x + 3 * k, gy + 0.5);
      }
      ctx.stroke();
      ctx.strokeStyle = rgba(th.red, 0.8);
      ctx.strokeRect(x - 5.5, y - 5.5, 11, 11);
      ctx.fillStyle = rgba(th.red, 0.85);
      ctx.textBaseline = "top";
      ctx.fillText(`x ${Math.round(x)}  y ${Math.round(y)}`, x + 10, y + 8);
      ctx.restore();
    }

    // (Faint behind the logo, tagline and text)
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.globalCompositeOperation = "destination-in";
    ctx.imageSmoothingEnabled = true;
    ctx.drawImage(mask, 0, 0, canvas.width, canvas.height);
    ctx.globalCompositeOperation = "source-over";
  }

  // (Still, with reduced motion: three frames, locked on, mid-hold)
  function stillFrames() {
    frames = [];
    sparks = [];
    t = 10;
    for (let i = 0; i < 3; i++) spawn();
    for (const f of frames) {
      f.born = t - SEEK - LOCK - 0.2;
      f.flashed = true;
      f.quick = true;
    }
    for (const f of frames) f.born -= 0.5;
  }

  /* ── Running it ───────────────────────────────────────────────────────────────────────────── */

  let ready = false;
  let still = false;
  let inView = true;
  let raf = 0;
  let last = 0;
  const running = () => raf !== 0;
  const live = () => ready && !still && inView && !document.hidden;

  function frame(now) {
    raf = 0;
    const dt = Math.min(0.05, Math.max(0, (now - last) / 1000));
    last = now;
    t += dt;
    update(dt);
    draw();
    if (live()) raf = requestAnimationFrame(frame);
  }

  function start() {
    if (ready && still !== motion.matches) {
      still = motion.matches;
      if (still) stillFrames();
    }
    if (live()) {
      if (!running()) {
        last = performance.now();
        raf = requestAnimationFrame(frame);
      }
    } else {
      cancelAnimationFrame(raf);
      raf = 0;
      if (ready) draw();
    }
  }

  let pending = 0;
  function refit() {
    cancelAnimationFrame(pending);
    pending = requestAnimationFrame(() => {
      layout();
      frames = frames.filter((f) => f.x + f.w < W && f.y + f.h < H);
      if (!ready) {
        still = motion.matches;
        if (still) stillFrames();
      }
      ready = true;
      canvas.classList.add("nk-on");
      if (!running()) draw();
      start();
    });
  }

  window.addEventListener(
    "pointermove",
    (event) => {
      if (event.pointerType !== "mouse") return;
      const r = canvas.getBoundingClientRect();
      const x = event.clientX - r.left;
      const y = event.clientY - r.top;
      const over = x >= 0 && x <= r.width && y >= 0 && y <= r.height * 0.8 && !event.target.closest("a, button, input, .nk-live, .nk-cta, .nk-stats, .margin-sidebar");
      pointer = over && clearing(x, y) > 0.5 ? { x, y } : null;
      if (still && ready) draw();
    },
    { passive: true },
  );
  document.addEventListener("pointerleave", () => {
    pointer = null;
  });

  // A click on the backdrop (not on a link, a button, code or the logo) takes a capture there
  document.addEventListener("pointerdown", (event) => {
    if (!ready || still || event.button !== 0) return;
    if (event.target.closest("a, button, input, select, textarea, label, summary, pre, code, .cell, .nk-cta, .nk-stats, .nk-live, svg, img")) return;
    const r = canvas.getBoundingClientRect();
    const x = event.clientX - r.left;
    const y = event.clientY - r.top;
    if (x < 0 || x > r.width || y < 0 || y > r.height * 0.8 || clearing(x, y) < 0.5) return;
    spawn({ x, y });
    if (!running()) start();
  });

  refit();
  if ("ResizeObserver" in window) new ResizeObserver(refit).observe(hero);
  window.addEventListener("resize", refit);
  motion.addEventListener("change", start);
  document.addEventListener("visibilitychange", start);
  if ("IntersectionObserver" in window) {
    new IntersectionObserver((entries) => {
      inView = entries[entries.length - 1].isIntersecting;
      start();
    }).observe(canvas);
  }
  // (A theme's toggle: redrawn at once, if it's still)
  const redraw = () => {
    if (ready && !running()) draw();
  };
  new MutationObserver(redraw).observe(root, { attributes: true, attributeFilter: ["class", "data-bs-theme"] });
  new MutationObserver(redraw).observe(document.body, { attributes: true, attributeFilter: ["class"] });
})();
