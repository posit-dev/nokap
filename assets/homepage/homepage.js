// The homepage's showcase: the logo slashed (and its sparks), the tagline typed in, sections that
// rise into view, the stats counted up, the capture lab, the loupe, the paper that's cut to fit,
// the race, the pipe's messages played back, and the terminals typed out. (The backdrop is
// backdrop.js's.) With reduced motion, everything is shown in place at once.
(() => {
  "use strict";

  const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const root = document.documentElement;
  const isDark = () =>
    root.classList.contains("quarto-dark") ||
    document.body.classList.contains("quarto-dark") ||
    root.getAttribute("data-bs-theme") === "dark";

  const clamp = (x, lo, hi) => Math.min(hi, Math.max(lo, x));
  const out = (k) => 1 - (1 - k) ** 3;
  const rand = (lo, hi) => lo + Math.random() * (hi - lo);
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const kb = (n) => `${(n / 1024).toFixed(1)} KB`;
  const num = (n) => Math.round(n).toLocaleString("en-US");
  const escape = (s) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  const readData = (cls) => {
    const el = document.querySelector(`script.${cls}`);
    return el ? JSON.parse(el.textContent) : null;
  };

  // Things to do as an element comes into view (once, or each time it comes and goes)
  const watch = (el, enter, leave = null, options = { threshold: 0.2 }) => {
    if (!("IntersectionObserver" in window)) {
      enter();
      return;
    }
    const io = new IntersectionObserver((entries) => {
      const seen = entries[entries.length - 1].isIntersecting;
      if (seen) {
        enter();
        if (!leave) io.disconnect();
      } else if (leave) {
        leave();
      }
    }, options);
    io.observe(el);
  };

  function copy(button, text) {
    if (!navigator.clipboard) return;
    navigator.clipboard.writeText(text).then(() => {
      const icon = button.querySelector("i");
      if (icon) icon.className = "bi bi-clipboard-check";
      button.classList.add("nk-copied");
      setTimeout(() => {
        if (icon) icon.className = "bi bi-clipboard";
        button.classList.remove("nk-copied");
      }, 1600);
    });
  }

  // Python, colored as index.qmd colors it
  const TOKENS =
    /(#[^\n]*)|("[^"]*"|'[^']*')|(\b(?:import|from|with|as|for|in|None|True|False)\b)|(\b\w+(?==[^=]))|(\b\w+(?=\())|(\b\d[\d_.]*\b)/g;
  const KINDS = ["c", "s", "k", "a", "f", "n"];
  const highlight = (src) => {
    let html = "";
    let at = 0;
    for (const m of src.matchAll(TOKENS)) {
      const kind = KINDS[m.slice(1).findIndex((g) => g !== undefined)];
      html += `${escape(src.slice(at, m.index))}<span class="nk-t-${kind}">${escape(m[0])}</span>`;
      at = m.index + m[0].length;
    }
    return html + escape(src.slice(at));
  };

  /* ── The logo ─────────────────────────────────────────────────────────────────────────────── */

  // The lockup, set into the page from its own SVG (scripts/brand.py's), so it can be cut again
  // with a click; and, as the blade goes through, sparks along the gash's spine
  const CUT = 850;
  const SWIPE = 160;

  function logo(hero) {
    const data = readData("nk-logo-data");
    const img = hero.querySelector("img.gd-hero-logo");
    if (!data || !img) return;
    const live = document.createElement("div");
    live.className = "nk-live";
    live.setAttribute("role", "img");
    live.setAttribute("aria-label", img.getAttribute("alt") || "nokap");
    live.title = "Slash it again";
    const canvas = document.createElement("canvas");
    canvas.className = "nk-sparks";
    canvas.setAttribute("aria-hidden", "true");
    const ctx = canvas.getContext("2d");

    const geo = data.geometry;
    const spine = geo.spine;
    const along = geo.along;
    const across = geo.across;
    const at = (k) => {
      // (A point on the spine, a fraction of the way along it)
      const f = clamp(k, 0, 1) * (spine.length - 1);
      const i = Math.min(Math.floor(f), spine.length - 2);
      const u = f - i;
      const [x0, y0, w0] = spine[i];
      const [x1, y1, w1] = spine[i + 1];
      return [x0 + (x1 - x0) * u, y0 + (y1 - y0) * u, w0 + (w1 - w0) * u];
    };

    function slash() {
      const tpl = document.createElement("template");
      tpl.innerHTML = data.svg.trim();
      const art = tpl.content.querySelector("svg");
      art.removeAttribute("width");
      art.removeAttribute("height");
      art.setAttribute("aria-hidden", "true");
      art.querySelector("title")?.remove();
      const old = live.querySelector("svg");
      if (old) old.replaceWith(art);
      else live.prepend(art);
      t0 = performance.now();
      blade = 0;
      if (!raf) raf = requestAnimationFrame(frame);
    }

    // The sparks: simulated in the mark's units (its 256 square), drawn in the canvas's pixels
    let parts = [];
    let t0 = 0;
    let blade = 0;
    let raf = 0;
    let last = 0;
    let fit = { s: 1, x: 0, y: 0, dpr: 1 };

    function size() {
      const box = live.getBoundingClientRect();
      const cw = canvas.getBoundingClientRect();
      const dpr = Math.min(2, window.devicePixelRatio || 1);
      canvas.width = Math.round(cw.width * dpr);
      canvas.height = Math.round(cw.height * dpr);
      const s = Math.min(box.width / 860, box.height / 256);
      fit = {
        s,
        x: box.left - cw.left + (box.width - 860 * s) / 2,
        y: box.top - cw.top + (box.height - 256 * s) / 2,
        dpr,
      };
    }

    const spark = (x, y, opts = {}) => {
      const side = Math.random() < 0.5 ? -1 : 1;
      const speed = opts.speed ?? rand(90, 420);
      const spread = opts.spread ?? 0.9;
      const a = rand(-spread, spread);
      // (Thrown on along the blade's path and off to either side of it)
      const dx = along[0] * Math.cos(a) * speed + across[0] * side * Math.abs(Math.sin(a)) * speed * 1.4;
      const dy = along[1] * Math.cos(a) * speed + across[1] * side * Math.abs(Math.sin(a)) * speed * 1.4;
      parts.push({
        x,
        y,
        vx: dx + rand(-30, 30),
        vy: dy + rand(-60, 10) - (opts.lift ?? 0),
        age: 0,
        life: opts.life ?? rand(0.35, 1.05),
        w: opts.w ?? rand(0.8, 2.2),
        drag: opts.drag ?? 1.6,
        g: opts.g ?? 520,
        ember: !!opts.ember,
      });
    };

    function frame(now) {
      raf = 0;
      const dt = Math.min(0.04, Math.max(0, (now - last) / 1000));
      last = now;
      const ms = now - t0;

      // The blade's way through, and a shower off it as it goes; then, as it leaves, a burst at
      // its end and embers rising off the wound
      if (ms >= CUT && blade < 1) {
        const k = clamp((ms - CUT) / SWIPE, 0, 1);
        const from = blade;
        blade = k;
        const n = Math.round((k - from) * 140);
        for (let i = 0; i < n; i++) {
          const [x, y] = at(from + (k - from) * Math.random());
          spark(x, y);
        }
        if (k >= 1) {
          const [ex, ey] = at(1);
          for (let i = 0; i < 46; i++) spark(ex, ey, { speed: rand(120, 520), spread: 1.6, life: rand(0.4, 1.2) });
          for (let i = 0; i < 26; i++) {
            const [x, y, w] = at(Math.random());
            spark(x + across[0] * rand(-w, w) * 0.4, y + across[1] * rand(-w, w) * 0.4, {
              speed: rand(4, 30),
              lift: rand(20, 60),
              g: -24,
              drag: 0.6,
              life: rand(1.2, 2.6),
              w: rand(0.8, 1.6),
              ember: true,
            });
          }
        }
      }

      const sx = fit.s;
      ctx.setTransform(1, 0, 0, 1, 0, 0);
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      ctx.setTransform(fit.dpr, 0, 0, fit.dpr, 0, 0);
      const dark = isDark();
      ctx.globalCompositeOperation = dark ? "lighter" : "source-over";
      ctx.lineCap = "round";
      const next = [];
      for (const p of parts) {
        p.age += dt;
        if (p.age >= p.life) continue;
        p.vx *= 1 - p.drag * dt;
        p.vy = p.vy * (1 - p.drag * dt) + p.g * dt;
        const px = p.x;
        const py = p.y;
        p.x += p.vx * dt;
        p.y += p.vy * dt;
        next.push(p);
        const k = p.age / p.life;
        // (White-hot, then amber, orange and the cap's red, then gone)
        const hue = 48 - 46 * k;
        const light = dark ? 92 - 40 * k : 62 - 22 * k;
        const alpha = (p.ember ? 0.85 * Math.sin(Math.PI * k) : 1 - k * k) * (dark ? 1 : 0.95);
        ctx.strokeStyle = `hsla(${hue}, 100%, ${light}%, ${alpha})`;
        ctx.lineWidth = p.w * (1 - 0.5 * k) * Math.max(1, sx * 1.2);
        ctx.beginPath();
        const tail = p.ember ? 1 : 2.2;
        ctx.moveTo(fit.x + (p.x - (p.x - px) * tail) * sx, fit.y + (p.y - (p.y - py) * tail) * sx);
        ctx.lineTo(fit.x + p.x * sx, fit.y + p.y * sx);
        ctx.stroke();
      }
      parts = next;
      if (parts.length > 0 || blade < 1) raf = requestAnimationFrame(frame);
    }

    live.append(canvas);
    hero.insertBefore(live, img);
    hero.classList.add("nk-logo-live");
    size();
    last = performance.now();
    slash();
    live.addEventListener("click", slash);
    // (Over the logo, now and then, an ember off the gash)
    let hover = 0;
    live.addEventListener("pointermove", (event) => {
      if (event.pointerType !== "mouse" || blade < 1 || event.timeStamp - hover < 90) return;
      hover = event.timeStamp;
      const [x, y] = at(Math.random());
      spark(x, y, { speed: rand(10, 60), lift: rand(30, 80), g: -10, drag: 0.8, life: rand(0.8, 1.6), ember: true });
      if (!raf) {
        last = performance.now();
        raf = requestAnimationFrame(frame);
      }
    });
    if ("ResizeObserver" in window) new ResizeObserver(size).observe(live);
  }

  // The tagline, typed in as the cap's cut, with its last two words in the cap's red
  function tagline(hero) {
    const line = hero.querySelector(".gd-hero-tagline");
    if (!line) return;
    const text = line.textContent.trim();
    const said = document.createElement("span");
    said.className = "visually-hidden";
    said.textContent = text;
    line.replaceChildren(said);
    const words = text.split(/\s+/);
    let i = 0;
    words.forEach((word, w) => {
      if (w > 0) line.append(" ");
      const span = document.createElement("span");
      span.className = "nk-tw";
      if (w >= words.length - 2 && /^no$/i.test(words[words.length - 2])) span.classList.add("nk-nocap");
      span.setAttribute("aria-hidden", "true");
      for (const ch of word) {
        const char = document.createElement("span");
        char.className = "nk-tc";
        char.textContent = ch;
        // (A beat before "No cap.")
        char.style.setProperty("--d", String(1050 + i * 16 + (span.classList.contains("nk-nocap") ? 260 : 0)));
        span.append(char);
        i += 1;
      }
      line.append(span);
    });
    requestAnimationFrame(() => requestAnimationFrame(() => line.classList.add("nk-typed")));
  }

  /* ── Sections ─────────────────────────────────────────────────────────────────────────────── */

  // Each section's eyebrow: its number, a little slash and its subject
  function eyebrows() {
    let n = 0;
    for (const section of document.querySelectorAll("section.nk-heading")) {
      const heading = section.querySelector(":scope > h2");
      if (!heading) continue;
      n += 1;
      const brow = document.createElement("div");
      brow.className = "nk-eyebrow";
      brow.setAttribute("aria-hidden", "true");
      brow.innerHTML =
        `<span class="nk-eyebrow-num">${String(n).padStart(2, "0")}</span>` +
        '<svg viewBox="0 0 46 12"><path d="M1 10.5L15 7L19 8.5L45 1"/></svg><span></span>';
      brow.lastChild.textContent = section.dataset.eyebrow || "";
      section.insertBefore(brow, heading);
    }
  }

  // Rising into place: the lead, the calls to action and the stats first, then each section's
  // parts (and each feature card) as they come into view
  const hooks = new WeakMap();
  function rise() {
    if (still || !("IntersectionObserver" in window)) return;
    const io = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (!entry.isIntersecting) continue;
          entry.target.classList.add("nk-in");
          io.unobserve(entry.target);
          const hook = hooks.get(entry.target);
          if (hook) hook();
        }
      },
      { rootMargin: "0px 0px -8% 0px", threshold: 0.08 },
    );
    const arm = (el, delay) => {
      el.classList.add("nk-rise");
      el.style.setProperty("--nk-delay", String(delay));
      io.observe(el);
    };
    const content = document.getElementById("quarto-document-content");
    const lead = content && content.querySelector(":scope > p");
    [lead, document.querySelector(".nk-cta"), document.querySelector(".nk-stats")].forEach((el, i) => {
      if (el) arm(el, 250 + i * 110);
    });
    for (const section of document.querySelectorAll("section.nk-heading")) {
      section.classList.add("nk-armed");
      let k = 0;
      for (const child of section.children) {
        const cards = child.classList.contains("nk-cards") ? child : child.querySelector(":scope > .nk-cards");
        if (cards) {
          Array.from(cards.children).forEach((card, j) => arm(card, (j % 3) * 90));
        } else {
          arm(child, Math.min(k, 4) * 80);
          k += 1;
        }
      }
    }
    window.addEventListener("beforeprint", () => {
      for (const el of document.querySelectorAll(".nk-rise")) el.classList.add("nk-in");
    });
  }

  /* ── The stats ────────────────────────────────────────────────────────────────────────────── */

  // Counted up (and the ports counted down, from Chrome's usual debugging port to none)
  function stats() {
    const bar = document.querySelector(".nk-stats");
    if (!bar || still) return;
    const nums = Array.from(bar.querySelectorAll(".nk-stat-num[data-count]")).map((el) => ({
      el,
      to: Number(el.dataset.count),
      from: Number(el.dataset.from || 0),
      prefix: el.dataset.prefix || "",
      suffix: el.dataset.suffix || "",
    }));
    const show = (n, v) => {
      n.el.textContent = n.prefix + num(v) + n.suffix;
    };
    for (const n of nums) show(n, n.from);
    bar.style.setProperty("--nk-drawn", "0");
    watch(bar, () => {
      bar.style.setProperty("--nk-drawn", "1");
      const t0 = performance.now() + 450;
      const tick = (now) => {
        const k = clamp((now - t0) / 1600, 0, 1);
        for (const n of nums) show(n, n.from + (n.to - n.from) * out(k));
        if (k < 1) requestAnimationFrame(tick);
      };
      requestAnimationFrame(tick);
    });
  }

  /* ── The capture lab ──────────────────────────────────────────────────────────────────────── */

  // The options pick a capture that nokap made ahead of time (scripts/homepage_captures.py): the
  // box shows the bounds it measured, and the picture, its size and its time are the real ones.
  // While no one's touched it, it tours the selectors on its own
  function lab() {
    const box = document.querySelector(".nk-lab");
    const data = readData("nk-lab-data");
    if (!box || !data) return;
    const frame = box.querySelector(".nk-lab-box");
    const tag = box.querySelector(".nk-lab-tag");
    const shot = box.querySelector(".nk-lab-shot img");
    const code = box.querySelector(".nk-code code");
    const px = box.querySelector(".nk-lab-px");
    const meta = {
      px: box.querySelector('[data-k="px"]'),
      kb: box.querySelector('[data-k="kb"]'),
      ms: box.querySelector('[data-k="ms"]'),
    };
    const chips = (name) => Array.from(box.querySelectorAll(`[data-${name}]`));
    const pressed = (name) => chips(name).find((c) => c.getAttribute("aria-pressed") === "true");
    const state = {
      selector: pressed("selector").dataset.selector,
      expand: Number(pressed("expand").dataset.expand),
      zoom: Number(pressed("zoom").dataset.zoom),
    };
    const [PW, PH] = data.page;
    const rects = [1, 2, 3].map((z) => {
      const r = document.createElement("span");
      r.innerHTML = `<b>${z}×</b>`;
      return r;
    });
    px.replaceChildren(...rects.slice().reverse());

    const label = (sel) => {
      const parts = sel.split(",").map((s) => s.trim());
      return parts.length > 1 ? `[${parts.map((p) => `"${p}"`).join(", ")}]` : `"${sel}"`;
    };
    const stem = (file) =>
      file
        .split("/")
        .pop()
        .replace(/-e\d+\.\w+$/, "")
        .replace("-nth-child-2", "-2")
        .replace("cars-table", "cars");

    function sizePx(sizes) {
      const cw = px.clientWidth;
      const ch = px.clientHeight;
      const s = Math.min(cw / sizes["3"].w, ch / sizes["3"].h);
      rects.forEach((r, i) => {
        const z = sizes[String(i + 1)];
        r.style.width = `${Math.max(14, z.w * s)}px`;
        r.style.height = `${Math.max(10, z.h * s)}px`;
        r.classList.toggle("nk-on", i + 1 === state.zoom);
      });
    }

    let first = true;
    function show() {
      const [x, y] = data.boxes[state.selector];
      const capture = data.lab[`${state.selector}|${state.expand}`];
      const size = capture.sizes[String(state.zoom)];
      const one = capture.sizes["1"];
      const e = state.expand;
      const left = Math.max(0, x - e);
      const top = Math.max(0, y - e);
      frame.style.left = `${(left / PW) * 100}%`;
      frame.style.top = `${(top / PH) * 100}%`;
      frame.style.width = `${(one.w / PW) * 100}%`;
      frame.style.height = `${(one.h / PH) * 100}%`;
      frame.classList.toggle("nk-tag-in", top < 30);
      tag.textContent = `${label(state.selector)} · ${num(one.w)} × ${num(one.h)}`;
      if (!shot.src.endsWith(capture.file)) {
        shot.classList.add("nk-fade");
        shot.onload = () => shot.classList.remove("nk-fade");
        shot.src = capture.file;
      }
      shot.width = size.w;
      shot.height = size.h;
      meta.px.textContent = `${num(size.w)} × ${num(size.h)}`;
      meta.kb.textContent = kb(size.bytes);
      meta.ms.textContent = `${Math.round(size.ms)} ms`;
      let call = `nokap.webshot("report.html", "${stem(capture.file)}.png", selector=${label(state.selector)}`;
      if (e) call += `, expand=${e}`;
      if (state.zoom !== 1) call += `, zoom=${state.zoom}`;
      code.innerHTML = highlight(`${call})`);
      sizePx(capture.sizes);
      for (const name of ["selector", "expand", "zoom"]) {
        for (const chip of chips(name)) chip.setAttribute("aria-pressed", String(chip.dataset[name] === String(state[name])));
      }
      if (!first && !still) {
        frame.classList.remove("nk-snap");
        code.parentElement.classList.remove("nk-flash");
        void frame.offsetWidth;
        frame.classList.add("nk-snap");
        code.parentElement.classList.add("nk-flash");
      }
      first = false;
    }

    let touched = false;
    box.addEventListener("click", (event) => {
      const chip = event.target.closest(".nk-chip");
      if (!chip) return;
      touched = true;
      for (const name of ["selector", "expand", "zoom"]) {
        if (chip.dataset[name] !== undefined) state[name] = name === "selector" ? chip.dataset[name] : Number(chip.dataset[name]);
      }
      show();
    });
    show();
    if ("ResizeObserver" in window) {
      new ResizeObserver(() => sizePx(data.lab[`${state.selector}|${state.expand}`].sizes)).observe(px);
    }

    // (The tour: each selector in turn, with a margin now and then and the zoom stepping up)
    if (still) return;
    const sels = chips("selector").map((c) => c.dataset.selector);
    let seen = false;
    let step = 0;
    watch(box, () => (seen = true), () => (seen = false), { threshold: 0.45 });
    setInterval(() => {
      if (touched || !seen || document.hidden) return;
      step += 1;
      state.selector = sels[step % sels.length];
      state.expand = step % 3 === 2 ? 16 : 0;
      state.zoom = [2, 3, 1][step % 3];
      show();
    }, 2600);
  }

  /* ── The loupe ────────────────────────────────────────────────────────────────────────────── */

  // A slider between the two zooms, swept across once as it comes into view
  function loupe() {
    const view = document.querySelector(".nk-loupe-view");
    if (!view) return;
    const range = view.querySelector(".nk-loupe-range");
    const set = (v) => {
      range.value = String(v);
      view.style.setProperty("--split", `${v}%`);
    };
    let swept = false;
    range.addEventListener("input", () => {
      swept = true;
      set(Number(range.value));
    });
    range.addEventListener("focus", () => view.classList.add("nk-range-focus"));
    range.addEventListener("blur", () => view.classList.remove("nk-range-focus"));
    if (still) return;
    watch(
      view,
      () => {
        if (swept) return;
        swept = true;
        const keys = [
          [0, 50],
          [900, 12],
          [2000, 88],
          [2900, 50],
        ];
        const t0 = performance.now() + 300;
        const tick = (now) => {
          const ms = now - t0;
          let i = 0;
          while (i < keys.length - 2 && ms > keys[i + 1][0]) i++;
          const [ta, va] = keys[i];
          const [tb, vb] = keys[i + 1];
          const k = clamp((ms - ta) / (tb - ta), 0, 1);
          const e = k < 0.5 ? 2 * k * k : 1 - (-2 * k + 2) ** 2 / 2;
          set(va + (vb - va) * e);
          if (ms < keys[keys.length - 1][0]) requestAnimationFrame(tick);
        };
        requestAnimationFrame(tick);
      },
      null,
      { threshold: 0.6 },
    );
  }

  /* ── The PDFs ─────────────────────────────────────────────────────────────────────────────── */

  // The one paper, letter-sized for the page and cut down to the table for the selector, at one
  // scale; it switches on its own until it's clicked
  function pdf() {
    const box = document.querySelector(".nk-pdf");
    if (!box) return;
    const paper = box.querySelector(".nk-paper");
    const stage = box.querySelector(".nk-pdf-stage");
    const wl = paper.querySelector(".nk-paper-w");
    const hl = paper.querySelector(".nk-paper-h");
    const sizes = {
      page: box.dataset.page.split(",").map(Number),
      element: box.dataset.element.split(",").map(Number),
    };
    const fmt = (v) => (Math.abs(v - Math.round(v)) < 0.05 ? num(v) : v.toFixed(2));
    let showing = paper.dataset.show;
    function show(which) {
      showing = which;
      const scale = Math.min(Number(box.dataset.scale), (stage.clientWidth - 70) / sizes.page[0]);
      stage.style.setProperty("--nk-letter-h", `${sizes.page[1] * scale}px`);
      const [w, h] = sizes[which];
      paper.style.setProperty("--pw", `${w * scale}px`);
      paper.style.setProperty("--ph", `${h * scale}px`);
      paper.dataset.show = which;
      wl.textContent = `${fmt(w)} pt`;
      hl.textContent = `${fmt(h)} pt`;
      for (const chip of box.querySelectorAll(".nk-chip[data-show]")) {
        chip.setAttribute("aria-pressed", String(chip.dataset.show === which));
      }
      for (const info of box.querySelectorAll(".nk-pdf-info")) info.classList.toggle("nk-dim", info.dataset.for !== which);
    }
    let touched = false;
    for (const chip of box.querySelectorAll(".nk-chip[data-show]")) {
      chip.addEventListener("click", () => {
        touched = true;
        show(chip.dataset.show);
      });
    }
    show(showing);
    if ("ResizeObserver" in window) new ResizeObserver(() => show(showing)).observe(stage);
    if (still) return;
    let seen = false;
    watch(
      box,
      () => {
        if (!seen && !touched) setTimeout(() => !touched && show("page"), 500);
        seen = true;
      },
      () => (seen = false),
      { threshold: 0.4 },
    );
    setInterval(() => {
      if (!touched && seen && !document.hidden) show(showing === "page" ? "element" : "page");
    }, 3600);
  }

  /* ── The race ─────────────────────────────────────────────────────────────────────────────── */

  // In real time: each lane's bar grows with the clock, a tick lit for each screenshot as it was
  // finished, until all twelve are done (as they're drawn without the script)
  function race() {
    const box = document.querySelector(".nk-race");
    if (!box) return;
    const replay = box.querySelector(".nk-race-replay");
    if (still) {
      if (replay) replay.hidden = true;
      return;
    }
    const clock = box.querySelector(".nk-race-clock");
    const lanes = Array.from(box.querySelectorAll(".nk-lane")).map((el) => {
      const start = Number(el.dataset.start);
      const times = el.dataset.times.split(",").map(Number);
      const marks = [];
      times.reduce((t, x) => (marks.push(t + x), t + x), start);
      return {
        el,
        total: marks[marks.length - 1],
        marks,
        ticks: Array.from(el.querySelectorAll(".nk-lane-track b")),
        time: el.querySelector(".nk-lane-time b"),
      };
    });
    const end = Math.max(...lanes.map((l) => l.total));
    let raf = 0;
    function run() {
      cancelAnimationFrame(raf);
      const t0 = performance.now() + 250;
      const tick = (now) => {
        const ms = Math.max(0, now - t0);
        clock.textContent = `${(Math.min(ms, end) / 1000).toFixed(2)} s`;
        for (const lane of lanes) {
          lane.el.style.setProperty("--run", String(clamp(ms / lane.total, 0, 1)));
          lane.ticks.forEach((t, i) => t.classList.toggle("nk-hit", ms >= lane.marks[i]));
          lane.time.textContent = `${(Math.min(ms, lane.total) / 1000).toFixed(2)} s`;
        }
        if (ms < end) raf = requestAnimationFrame(tick);
      };
      raf = requestAnimationFrame(tick);
    }
    for (const lane of lanes) {
      lane.el.style.setProperty("--run", "0");
      lane.ticks.forEach((t) => t.classList.remove("nk-hit"));
    }
    // (The ticks start out lit, for the page without the script)
    if (replay) replay.addEventListener("click", run);
    watch(box, run, null, { threshold: 0.5 });
  }

  /* ── The pipe ─────────────────────────────────────────────────────────────────────────────── */

  // One capture's messages, each at the time it was sent or received (slowed down), each a packet
  // along the pipe as long as its bytes, until the screenshot comes back
  const SLOW = 25;

  function pipe() {
    const box = document.querySelector(".nk-pipe");
    if (!box) return;
    const replay = box.querySelector(".nk-pipe-replay");
    if (still) {
      if (replay) replay.hidden = true;
      return;
    }
    const log = box.querySelector(".nk-pipe-log");
    const lanes = { out: box.querySelector(".nk-pipe-out"), in: box.querySelector(".nk-pipe-in") };
    const ends = { py: box.querySelector(".nk-pipe-py"), chrome: box.querySelector(".nk-pipe-chrome") };
    const msgs = Array.from(log.querySelectorAll(".nk-msg")).map((el) => ({
      el,
      t: Number(el.dataset.t),
      bytes: Number(el.dataset.bytes),
      dir: el.classList.contains("nk-msg-out") ? "out" : el.classList.contains("nk-msg-in") ? "in" : "event",
      shot: el.classList.contains("nk-msg-in") && /captureScreenshot/.test(el.textContent),
    }));
    const COLORS = { out: "var(--nk-cmd)", in: "var(--nk-reply)", event: "var(--nk-event)" };
    let timers = [];

    function packet(m) {
      const lane = m.dir === "out" ? lanes.out : lanes.in;
      const p = document.createElement("i");
      p.className = "nk-packet";
      const len = clamp(6 + 9 * Math.log2(Math.max(1, m.bytes / 64)), 6, 110);
      p.style.setProperty("--len", `${len}px`);
      p.style.setProperty("--span", `${lane.clientWidth}px`);
      p.style.setProperty("--c", COLORS[m.dir]);
      p.style.setProperty("--dur", `${0.55 + len / 400}s`);
      p.addEventListener("animationend", () => p.remove());
      lane.append(p);
      const end = m.dir === "out" ? ends.py : ends.chrome;
      end.classList.add("nk-busy");
      setTimeout(() => end.classList.remove("nk-busy"), 220);
    }

    function play() {
      for (const t of timers) clearTimeout(t);
      timers = [];
      box.classList.remove("nk-arrived");
      box.classList.add("nk-playing");
      log.scrollTop = 0;
      let now = null;
      for (const m of msgs) {
        m.el.classList.remove("nk-seen", "nk-now");
        timers.push(
          setTimeout(() => {
            if (now) now.classList.remove("nk-now");
            now = m.el;
            m.el.classList.add("nk-seen", "nk-now");
            log.scrollTo({ top: Math.max(0, m.el.offsetTop - log.clientHeight * 0.55), behavior: "smooth" });
            packet(m);
            if (m.shot) timers.push(setTimeout(() => box.classList.add("nk-arrived"), 600));
          }, 300 + m.t * SLOW),
        );
      }
      const last = msgs[msgs.length - 1];
      timers.push(
        setTimeout(() => {
          if (now) now.classList.remove("nk-now");
          box.classList.remove("nk-playing");
        }, 300 + last.t * SLOW + 1600),
      );
    }

    if (replay) replay.addEventListener("click", play);
    watch(box, play, null, { threshold: 0.4 });
  }

  /* ── The feature cards ────────────────────────────────────────────────────────────────────── */

  function cards() {
    if (still) return;
    const draw = (icon, delay) => {
      icon.querySelectorAll("path").forEach((path, i) => {
        path.setAttribute("pathLength", "1");
        path.animate(
          [
            { strokeDasharray: "1 1", strokeDashoffset: 1 },
            { strokeDasharray: "1 1", strokeDashoffset: 0 },
          ],
          { duration: 600, delay: delay + i * 100, easing: "cubic-bezier(0.6, 0, 0.2, 1)", fill: "backwards" },
        );
      });
    };
    document.querySelectorAll(".nk-card .nk-icon").forEach((icon, i) => {
      const card = icon.closest(".nk-card");
      hooks.set(card, () => draw(icon, 250 + (i % 3) * 90));
      card.addEventListener("mouseenter", () => draw(icon, 0));
    });
  }

  /* ── The terminals ────────────────────────────────────────────────────────────────────────── */

  // The commands and Python typed, their output shown line by line (a good outcome in green)
  function terminals() {
    for (const term of document.querySelectorAll(".nk-term")) {
      const lines = Array.from(term.querySelectorAll(".nk-line")).map((el) => {
        if (/(\bOK\b|passed\.|succeeded\.)/.test(el.textContent) && el.classList.contains("nk-line-out")) {
          el.innerHTML = escape(el.textContent).replace(/\bOK\b|All checks passed\.|Done: .* succeeded\./g, '<span class="nk-line-ok">$&</span>');
        }
        if (/PosixPath\(/.test(el.textContent)) {
          el.innerHTML = escape(el.textContent).replace(/'[^']+'/, '<span class="nk-hot">$&</span>');
        }
        return { el, html: el.innerHTML, text: el.textContent, typed: !el.classList.contains("nk-line-out") };
      });
      if (still) continue;
      const fast = term.closest(".nk-agents") !== null;
      for (const line of lines) line.el.textContent = "";
      const caret = document.createElement("span");
      caret.className = "nk-caret";
      watch(
        term,
        async () => {
          await sleep(300);
          for (const line of lines) {
            if (!line.typed) {
              await sleep(fast ? 70 : 240);
              line.el.innerHTML = line.html;
              await sleep(fast ? 50 : 260);
              continue;
            }
            const prompt = line.text.match(/^(\$ |>>> )/)?.[0] ?? "";
            const typed = document.createTextNode(prompt);
            line.el.replaceChildren(typed, caret);
            await sleep(prompt === "$ " ? 380 : 240);
            for (const ch of line.text.slice(prompt.length)) {
              typed.data += ch;
              await sleep((fast ? 10 : 14) + Math.random() * (fast ? 22 : 26));
            }
            await sleep(fast ? 200 : 320);
            if (prompt === ">>> ") line.el.innerHTML = `${escape(prompt)}${highlight(line.text.slice(prompt.length))}`;
          }
          lines[lines.length - 1].el.append(caret);
        },
        null,
        { threshold: 0.5 },
      );
    }
  }

  /* ── Setting it all up ────────────────────────────────────────────────────────────────────── */

  const hero = document.querySelector(".gd-hero");
  if (hero && !still) {
    logo(hero);
    tagline(hero);
  }
  for (const button of document.querySelectorAll("[data-copy]")) {
    button.addEventListener("click", () => copy(button, button.dataset.copy));
  }
  eyebrows();
  cards();
  rise();
  stats();
  lab();
  loupe();
  pdf();
  race();
  pipe();
  terminals();
})();
