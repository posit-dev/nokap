#!/usr/bin/env python3
"""Draws the README's figures into `assets/readme/`, a light and a dark SVG of each.

They're the docs homepage's set pieces, redone for a README: the logo cutting itself in under a
viewfinder, a selector finding its element in a page and taking it, one capture as it went over
the pipe to Chrome, and the race between a warm renderer, a fresh browser for every shot and
Chrome's own `--screenshot`. A README image can't run a script, but it does play the CSS
animations in its own <style>, so that's all they use (with system fonts, since it can't load
any). The page, the boxes, the sizes, the pipe's messages and the timings all come from
`scripts/homepage_captures.py` (its `data.json`), so they're nokap's own. Every animation either
loops or finishes on the still picture, and with reduced motion (or wherever nothing animates)
the figures are complete as they stand.

Run it again after changing anything here, or after a new run of the captures:

    python scripts/readme_graphics.py
"""

from __future__ import annotations

import base64
import io
import json
import math
import random
import re
from html import escape
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "assets" / "readme"
CAPTURES = ROOT / "assets" / "homepage" / "captures"
LOGO = ROOT / "assets" / "logo"

SANS = "ui-sans-serif, system-ui, -apple-system, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif"
MONO = "ui-monospace, SFMono-Regular, 'SF Mono', Menlo, Consolas, 'Liberation Mono', monospace"

THEMES = {
    "light": {
        "ink": "#17181c",
        "muted": "#6b6f78",
        "faint": "#a3a7ae",
        "panel": "#ffffff",
        "surface": "#f6f5f2",
        "border": "#e4e2dd",
        "red": "#e0142f",
        "deep": "#8a0618",
        "glint": "#ff8a96",
        "ember": "#ff8a36",
        "gold": "#ffb020",
        "cmd": "#2563eb",
        "reply": "#059669",
        "event": "#c2410c",
        "string": "#0f766e",
        "dim": "rgba(23,24,28,0.42)",
        "flash": "#ffffff",
        "grid": 0.13,
    },
    "dark": {
        "ink": "#ece5d8",
        "muted": "#8b919a",
        "faint": "#5d636b",
        "panel": "#0d1117",
        "surface": "#161b22",
        "border": "#30363d",
        "red": "#ff3048",
        "deep": "#9e0a20",
        "glint": "#ffc2c8",
        "ember": "#ff9a4d",
        "gold": "#ffc94d",
        "cmd": "#58a6ff",
        "reply": "#3ddc97",
        "event": "#ff9a4d",
        "string": "#7ee0c3",
        "dim": "rgba(1,4,9,0.6)",
        "flash": "#ffecd6",
        "grid": 0.11,
    },
}

# What every figure's animations are built from: `--t` sets when
BASE_CSS = f"""
text {{ font-family: {SANS}; }}
.mono {{ font-family: {MONO}; font-variant-ligatures: none; }}
.rise {{ animation: rise 0.7s cubic-bezier(0.2, 0.8, 0.2, 1) var(--t, 0s) both; }}
@keyframes rise {{ from {{ opacity: 0; transform: translateY(8px); }} }}
.fade {{ animation: fade 0.8s ease-out var(--t, 0s) both; }}
@keyframes fade {{ from {{ opacity: 0; }} }}
.pop {{ transform-box: fill-box; transform-origin: center; animation: pop 0.5s cubic-bezier(0.3, 1.6, 0.5, 1) var(--t, 0s) both; }}
@keyframes pop {{ from {{ transform: scale(0); }} }}
.spark {{ opacity: 0; animation: spark var(--d, 0.7s) cubic-bezier(0.15, 0.7, 0.4, 1) var(--t, 0s) both; }}
@keyframes spark {{ 0% {{ opacity: 0; transform: none; }} 1% {{ opacity: 1; transform: none; }} 45% {{ opacity: 1; transform: translate(var(--mx), var(--my)); }} 100% {{ opacity: 0; transform: translate(var(--dx), var(--dy)); }} }}
"""
STILL_CSS = "@media (prefers-reduced-motion: reduce) { * { animation: none !important; } }\n"


def num(v: float) -> str:
    return f"{v:.2f}".rstrip("0").rstrip(".")


def width_of(text: str, size: float, mono: bool = True) -> float:
    """A system font's width for some text, near enough for laying out chips and labels."""
    return len(text) * size * (0.6 if mono else 0.53)


def svg(t: dict, width: int, height: int, title: str, css: str, defs: list[str], body: list[str]) -> str:
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
        f'width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" aria-label="{escape(title)}">\n'
        f"<title>{escape(title)}</title>\n"
        f"<style>{BASE_CSS}{css}{STILL_CSS}</style>\n"
        f"<defs>{''.join(defs)}</defs>\n"
        f'<rect x="0.5" y="0.5" width="{width - 1}" height="{height - 1}" rx="14" '
        f'fill="{t["panel"]}" stroke="{t["border"]}"/>\n' + "\n".join(body) + "\n</svg>\n"
    )


def keyframes(name: str, cycle: float, stops: list[tuple[float, str]]) -> str:
    """A @keyframes rule from (seconds into the cycle, declarations) pairs."""
    body = " ".join(f"{min(100, max(0, 100 * s / cycle)):.3f}% {{ {css} }}" for s, css in stops)
    return f"@keyframes {name} {{ {body} }}\n"


def webp(path: Path, width: int, quality: int = 78) -> str:
    """An image as a data URI, at `width` pixels across."""
    im = Image.open(path).convert("RGB")
    im = im.resize((width, round(im.height * width / im.width)), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, "WEBP", quality=quality, method=6)
    return "data:image/webp;base64," + base64.b64encode(buf.getvalue()).decode()


def brackets(x: float, y: float, w: float, h: float, arm: float = 12) -> str:
    """The four corners of a capture frame, as one path."""
    a = min(arm, w / 2.5, h / 2.5)
    return (
        f"M{num(x)},{num(y + a)}V{num(y)}H{num(x + a)}"
        f"M{num(x + w - a)},{num(y)}H{num(x + w)}V{num(y + a)}"
        f"M{num(x + w)},{num(y + h - a)}V{num(y + h)}H{num(x + w - a)}"
        f"M{num(x + a)},{num(y + h)}H{num(x)}V{num(y + h - a)}"
    )


def label(t: dict, x: float, y: float, text: str, size: float = 10.5, cls: str = "") -> str:
    """A capture frame's red tag, its bottom left at (x, y)."""
    w = width_of(text, size) + 10
    return (
        f'<g class="{cls}"><rect x="{num(x)}" y="{num(y - size - 6)}" width="{num(w)}" height="{num(size + 6)}" rx="2" fill="{t["red"]}"/>'
        f'<text class="mono" x="{num(x + 5)}" y="{num(y - 4.5)}" font-size="{size}" font-weight="600" fill="#fff">{escape(text)}</text></g>'
    )


def spark(t: dict, x: float, y: float, dx: float, dy: float, at: float, dur: float, color: str, length: float, width: float, fall: float) -> str:
    """One spark flying from (x, y) by (dx, dy), falling as it goes, its tail behind it."""
    d = math.hypot(dx, dy) or 1
    tx, ty = -dx / d * length, -dy / d * length
    style = (
        f"--t:{at:.3f}s;--d:{dur:.2f}s;--mx:{dx * 0.62:.1f}px;--my:{dy * 0.62 + fall * 0.2:.1f}px;"
        f"--dx:{dx:.1f}px;--dy:{dy + fall:.1f}px"
    )
    return (
        f'<line class="spark" style="{style}" x1="{num(x)}" y1="{num(y)}" x2="{num(x + tx)}" y2="{num(y + ty)}" '
        f'stroke="{color}" stroke-width="{width:.2f}" stroke-linecap="round"/>'
    )


def data() -> dict:
    return json.loads((CAPTURES / "data.json").read_text())


def thousands(n: float) -> str:
    return f"{round(n):,}"


def kb(n: float) -> str:
    return f"{n / 1000:.1f} KB" if n < 100_000 else f"{round(n / 1000)} KB"


# ── The hero: the logo, cut in under a viewfinder ──────────────────────────────────────────────

GEOMETRY = json.loads((LOGO / "geometry.json").read_text())
CUT = 0.85  # when the logo's swipe starts (its --cut)
SWIPE = 0.16  # and how long it takes


def lockup(theme: str, x: float, y: float, width: float) -> str:
    """The animated lockup, nested whole (its own <style>, masks and all) at (x, y)."""
    src = (LOGO / ("nokap-logo-animated-dark.svg" if theme == "dark" else "nokap-logo-animated.svg")).read_text()
    height = width * 256 / 860
    src = re.sub(r"<title>.*?</title>\s*", "", src, count=1, flags=re.S)
    src = src.replace(' xmlns="http://www.w3.org/2000/svg"', "", 1)
    return re.sub(
        r'width="860" height="256"',
        f'x="{num(x)}" y="{num(y)}" width="{num(width)}" height="{num(height)}"',
        src,
        count=1,
    ).strip()


def hero(t: dict, theme: str) -> str:
    W, H = 960, 384
    G = 24
    LX, LY, LW = 180, 30, 600
    s = LW / 860
    defs: list[str] = []
    body: list[str] = []
    css = ""

    # A viewfinder's grid: dots, and a registration mark at every eighth, hushed at the middle
    ox, oy = (W / 2) % G, 18
    defs.append(
        f'<pattern id="h-dots" width="{G}" height="{G}" patternUnits="userSpaceOnUse" x="{num(ox - G / 2)}" y="{num(oy - G / 2)}">'
        f'<rect x="{G / 2 - 0.7}" y="{G / 2 - 0.7}" width="1.4" height="1.4" fill="{t["ink"]}"/></pattern>'
        f'<radialGradient id="h-hush-g" gradientUnits="userSpaceOnUse" cx="480" cy="170" r="520" gradientTransform="translate(480 170) scale(1 0.62) translate(-480 -170)">'
        f'<stop offset="0.4" stop-color="#000"/><stop offset="0.78" stop-color="#fff"/></radialGradient>'
        f'<mask id="h-hush" maskUnits="userSpaceOnUse" x="0" y="0" width="{W}" height="{H}">'
        f'<rect width="{W}" height="{H}" fill="url(#h-hush-g)"/></mask>'
        f'<clipPath id="h-panel"><rect x="1" y="1" width="{W - 2}" height="{H - 2}" rx="13"/></clipPath>'
    )
    marks = []
    for i, gx in enumerate(range(int(ox), W, G)):
        for j, gy in enumerate(range(oy, H, G)):
            if (i - 4) % 8 == 0 and j % 8 == 4:
                marks.append(f"M{gx - 4},{gy}h8M{gx},{gy - 4}v8")
    body.append(
        f'<g clip-path="url(#h-panel)"><g mask="url(#h-hush)" opacity="{t["grid"] / 0.13 * 0.9:.2f}">'
        f'<rect width="{W}" height="{H}" fill="url(#h-dots)" opacity="0.55"/>'
        f'<path d="{"".join(marks)}" stroke="{t["ink"]}" stroke-width="1" opacity="0.6"/></g></g>'
    )

    # Capture frames in the margins, finding things to shoot (seeking in, locking on in red with
    # their selector and size, taking it with a flash and sparks), in a loop
    C = 9.0
    css += ".hf { opacity: 0; animation: hf-life 9s linear var(--t) infinite both; }\n"
    css += keyframes("hf-life", C, [(0, "opacity: 0"), (0.2, "opacity: 1"), (3.4, "opacity: 1"), (4.1, "opacity: 0"), (C, "opacity: 0")])
    css += ".hf-seek { transform-box: fill-box; transform-origin: center; animation: hf-seek 9s linear var(--t) infinite both; }\n"
    css += keyframes(
        "hf-seek",
        C,
        [
            (0, "transform: translate(var(--fx), var(--fy)) scale(1.45); animation-timing-function: cubic-bezier(0.3, 1.25, 0.5, 1)"),
            (0.9, "transform: none"),
            (C, "transform: none"),
        ],
    )
    css += ".hf-ink { opacity: 0; animation: hf-ink 9s linear var(--t) infinite both; }\n"
    css += keyframes("hf-ink", C, [(0, "opacity: 1"), (0.88, "opacity: 1"), (0.9, "opacity: 0"), (C, "opacity: 0")])
    css += ".hf-red { animation: hf-red 9s linear var(--t) infinite both; }\n"
    css += keyframes("hf-red", C, [(0, "opacity: 0"), (0.88, "opacity: 0"), (0.95, "opacity: 1"), (C, "opacity: 1")])
    css += ".hf-flash { opacity: 0; animation: hf-flash 9s linear var(--t) infinite both; }\n"
    css += keyframes("hf-flash", C, [(0, "opacity: 0"), (1.45, "opacity: 0"), (1.5, "opacity: 0.75"), (2.0, "opacity: 0"), (C, "opacity: 0")])
    css += ".hf-spark { opacity: 0; animation: hf-spark 9s cubic-bezier(0.15, 0.7, 0.4, 1) var(--t) infinite both; }\n"
    css += keyframes(
        "hf-spark",
        C,
        [
            (0, "opacity: 0; transform: none"),
            (1.48, "opacity: 0; transform: none"),
            (1.5, "opacity: 1; transform: none"),
            (1.8, "opacity: 1; transform: translate(var(--mx), var(--my))"),
            (2.2, "opacity: 0; transform: translate(var(--dx), var(--dy))"),
            (C, "opacity: 0; transform: translate(var(--dx), var(--dy))"),
        ],
    )
    rng = random.Random(7)
    frames = [
        # (x, y, w, h, on the grid, in the margins), its selector, when it starts, and whether
        # it's one of those left standing in the still picture
        (24, 66, 120, 72, "#chart", 0.3, True),
        (816, 42, 96, 96, ".kpis", 2.6, False),
        (48, 162, 96, 72, "svg", 4.8, False),
        (792, 186, 144, 48, "#cars table", 6.6, True),
    ]
    for x, y, w, h, sel, at, still in frames:
        fx, fy = rng.choice((-1, 1)) * rng.uniform(10, 26), rng.uniform(-14, 14)
        parts = [
            f'<g class="hf-seek" style="--t:{at}s;--fx:{fx:.0f}px;--fy:{fy:.0f}px">'
            f'<path class="hf-ink" style="--t:{at}s" d="{brackets(x, y, w, h)}" fill="none" stroke="{t["ink"]}" stroke-width="1.3" opacity="0.55"/>'
            f'<path class="hf-red" style="--t:{at}s" d="{brackets(x, y, w, h)}" fill="none" stroke="{t["red"]}" stroke-width="2" stroke-linecap="square"/></g>',
            f'<rect class="hf-red" style="--t:{at}s" x="{num(x + 0.5)}" y="{num(y + 0.5)}" width="{w - 1}" height="{h - 1}" fill="none" stroke="{t["red"]}" stroke-width="1" stroke-dasharray="4 4" opacity="0.6"/>',
            label(t, x, y - 3, f"{sel}  {w} × {h}", 10, "hf-red").replace('class="hf-red"', f'class="hf-red" style="--t:{at}s"'),
            f'<rect class="hf-flash" style="--t:{at}s" x="{x}" y="{y}" width="{w}" height="{h}" fill="{t["flash"]}"/>',
        ]
        for _ in range(14):
            sx = x + rng.uniform(0, w) if rng.random() < 0.7 else rng.choice((x, x + w))
            sy = y + h if sx not in (x, x + w) else y + rng.uniform(0, h)
            a = rng.uniform(-math.pi, 0)
            v = rng.uniform(25, 80)
            dx, dy = math.cos(a) * v, math.sin(a) * v * 0.7
            color = rng.choice((t["gold"], t["ember"], t["red"]))
            parts.append(
                f'<line class="hf-spark" style="--t:{at}s;--mx:{dx * 0.7:.1f}px;--my:{dy * 0.6:.1f}px;--dx:{dx:.1f}px;--dy:{dy + 26:.1f}px" '
                f'x1="{num(sx)}" y1="{num(sy)}" x2="{num(sx - dx * 0.07)}" y2="{num(sy - dy * 0.07)}" stroke="{color}" stroke-width="1.4" stroke-linecap="round"/>'
            )
        body.append(f'<g class="hf" style="--t:{at}s;opacity:{1 if still else 0}">{"".join(parts)}</g>')

    # The logo, nested whole: its cap comes in, the swipe cuts it, the word inks in
    body.append(lockup(theme, LX, LY, LW))

    def at(p: tuple[float, float]) -> tuple[float, float]:
        return LX + p[0] * s, LY + p[1] * s

    # The cut's sparks: thrown off along the swipe as it goes, and a burst where it leaves the cap
    (x0, y0), (x1, y1) = at(GEOMETRY["start"]), at(GEOMETRY["end"])
    ux, uy = GEOMETRY["along"]
    nx, ny = GEOMETRY["across"]
    palette = (t["gold"], t["ember"], t["red"], t["glint"], t["gold"])
    rng = random.Random(11)
    sparks = []
    for _ in range(34):
        k = rng.uniform(0.12, 1)
        px, py = x0 + (x1 - x0) * k, y0 + (y1 - y0) * k
        side = 1 if rng.random() < 0.6 else -1
        v = rng.uniform(30, 120)
        a, b = rng.uniform(0.5, 1) * side, rng.uniform(0.1, 0.8)
        dx, dy = (nx * a + ux * b) * v, (ny * a + uy * b) * v
        sparks.append(spark(t, px, py, dx, dy, CUT + SWIPE * k**1.4, rng.uniform(0.45, 0.85), rng.choice(palette), rng.uniform(4, 9), rng.uniform(1.1, 2), rng.uniform(20, 55)))
    for _ in range(30):
        a = math.atan2(uy, ux) + rng.uniform(-1.3, 1.3)
        v = rng.uniform(40, 170)
        dx, dy = math.cos(a) * v, math.sin(a) * v
        sparks.append(spark(t, x1, y1, dx, dy, CUT + SWIPE + rng.uniform(0, 0.07), rng.uniform(0.55, 1.05), rng.choice(palette), rng.uniform(5, 12), rng.uniform(1.2, 2.3), rng.uniform(30, 80)))
    body.append(f'<g aria-hidden="true">{"".join(sparks)}</g>')

    # And embers rising from the gash afterward, now and then
    css += ".ember { opacity: 0; animation: ember 6s ease-out var(--t) infinite both; }\n"
    css += keyframes(
        "ember",
        6,
        [
            (0, "opacity: 0; transform: none"),
            (0.25, "opacity: 0.95"),
            (1.6, "opacity: 0; transform: translate(var(--dx), var(--dy))"),
            (6, "opacity: 0; transform: translate(var(--dx), var(--dy))"),
        ],
    )
    embers = []
    for i in range(12):
        k = rng.uniform(0.25, 0.95)
        px, py = x0 + (x1 - x0) * k, y0 + (y1 - y0) * k
        embers.append(
            f'<circle class="ember" style="--t:{2.2 + i * 0.47:.2f}s;--dx:{rng.uniform(-10, 18):.1f}px;--dy:{-rng.uniform(18, 46):.1f}px" '
            f'cx="{num(px)}" cy="{num(py)}" r="{rng.uniform(0.9, 1.7):.2f}" fill="{rng.choice((t["gold"], t["ember"], t["glint"]))}"/>'
        )
    body.append(f'<g aria-hidden="true">{"".join(embers)}</g>')

    # Once it's all in, a frame closes in around it and takes it
    lx, ly, lw, lh = LX - 14, LY - 6, LW + 28, LW * 256 / 860 + 12
    css += ".h-take { opacity: 0; animation: h-take 2.4s linear 2.9s both; }\n"
    css += keyframes("h-take", 2.4, [(0, "opacity: 0"), (0.1, "opacity: 1"), (1.7, "opacity: 1"), (2.4, "opacity: 0")])
    css += ".h-take-in { transform-box: fill-box; transform-origin: center; animation: h-take-in 0.6s cubic-bezier(0.3, 1.25, 0.5, 1) 2.9s both; }\n"
    css += "@keyframes h-take-in { from { transform: scale(1.12); } }\n"
    css += ".h-flash { opacity: 0; animation: h-flash 0.6s ease-out 3.55s both; }\n"
    css += "@keyframes h-flash { 0% { opacity: 0; } 1% { opacity: 0.6; } 100% { opacity: 0; } }\n"
    body.append(
        f'<g class="h-take" aria-hidden="true">'
        f'<path class="h-take-in" d="{brackets(lx, ly, lw, lh, 18)}" fill="none" stroke="{t["red"]}" stroke-width="2"/>'
        + label(t, lx, ly - 4, '.nk-logo  860 × 256', 10)
        + f'<rect class="h-flash" x="{lx}" y="{ly}" width="{lw}" height="{lh}" rx="4" fill="{t["flash"]}"/></g>'
    )

    # The tagline, the formats and the install line
    body.append(
        f'<text class="rise" style="--t:1.9s" x="{W / 2}" y="262" text-anchor="middle" font-size="21" fill="{t["ink"]}">'
        f'Screenshots and PDFs of any web page, from Python. <tspan font-weight="800" fill="{t["red"]}">No cap.</tspan></text>'
    )
    chips = ["webshot()", "from_html()", "selector=", "zoom=", "PNG · JPEG · WebP · PDF", "CLI", "MCP"]
    size, pad, gap = 12, 10, 8
    widths = [width_of(c, size) + 2 * pad for c in chips]
    cx = (W - sum(widths) - gap * (len(chips) - 1)) / 2
    for i, (c, w) in enumerate(zip(chips, widths, strict=True)):
        hot = c.startswith("PNG")
        body.append(
            f'<g class="pop" style="--t:{2.1 + i * 0.06:.2f}s"><rect x="{num(cx)}" y="290" width="{num(w)}" height="26" rx="13" '
            f'fill="{t["red"] if hot else t["surface"]}" stroke="{t["red"] if hot else t["border"]}"/>'
            f'<text class="mono" x="{num(cx + w / 2)}" y="307.5" text-anchor="middle" font-size="{size}" '
            f'fill="{"#fff" if hot else t["ink"]}" font-weight="{600 if hot else 500}">{escape(c)}</text></g>'
        )
        cx += w + gap
    body.append(
        f'<text class="mono fade" style="--t:2.6s" x="{W / 2}" y="352" text-anchor="middle" font-size="13.5" fill="{t["muted"]}">'
        f'<tspan fill="{t["faint"]}">$ </tspan>pip install nokap</text>'
    )
    return svg(t, W, H, "nokap: Screenshots and PDFs of any web page, from Python. No cap.", css, defs, body)


# ── The capture: a selector finds its element and takes it ────────────────────────────────────

TARGETS = [
    (".kpis", "kpis.png"),
    ("#chart", "chart.png"),
    ("#cars table", "cars.png"),
]


def capture(t: dict, d: dict, page_uri: str) -> str:
    W, H = 960, 556
    PW, PH = d["page"]
    X0, Y0, WW = 24, 24, 448
    BAR = 30
    ps = WW / PW
    ph = PH * ps
    defs = [
        f'<image id="c-page" width="{PW}" height="{PH}" preserveAspectRatio="none" href="{page_uri}"/>',
        f'<clipPath id="c-win"><rect x="{X0}" y="{Y0 + BAR}" width="{WW}" height="{num(ph)}"/></clipPath>',
        f'<pattern id="c-check" width="16" height="16" patternUnits="userSpaceOnUse">'
        f'<rect width="16" height="16" fill="{t["surface"]}"/><rect width="8" height="8" fill="{t["border"]}" opacity="0.55"/>'
        f'<rect x="8" y="8" width="8" height="8" fill="{t["border"]}" opacity="0.55"/></pattern>',
        '<filter id="c-shadow" x="-10%" y="-10%" width="120%" height="130%"><feDropShadow dx="0" dy="4" stdDeviation="6" flood-opacity="0.22"/></filter>',
    ]
    T = 3.6
    C = T * len(TARGETS)
    css = ""
    for name, stops in {
        "c-win": [(0, "opacity: 0"), (0.25, "opacity: 1"), (T - 0.3, "opacity: 1"), (T, "opacity: 0"), (C, "opacity: 0")],
        "c-seek": [
            (0, "opacity: 0; transform: scale(1.18); animation-timing-function: cubic-bezier(0.3, 1.3, 0.5, 1)"),
            (0.5, "opacity: 1; transform: none"),
            (T - 0.3, "opacity: 1; transform: none"),
            (T, "opacity: 0; transform: none"),
            (C, "opacity: 0; transform: none"),
        ],
        "c-flash": [(0, "opacity: 0"), (0.62, "opacity: 0"), (0.66, "opacity: 0.85"), (1.1, "opacity: 0"), (C, "opacity: 0")],
        "c-out": [
            (0, "opacity: 0; transform: translateY(10px)"),
            (0.7, "opacity: 0; transform: translateY(10px); animation-timing-function: cubic-bezier(0.2, 0.8, 0.2, 1)"),
            (1.1, "opacity: 1; transform: none"),
            (T - 0.3, "opacity: 1; transform: none"),
            (T, "opacity: 0; transform: none"),
            (C, "opacity: 0; transform: none"),
        ],
    }.items():
        css += f".{name} {{ animation: {name} {C:.1f}s linear var(--t) infinite both; }}\n" + keyframes(name, C, stops)
    css += ".c-seek { transform-box: fill-box; transform-origin: center; }\n.c-flash { opacity: 0; }\n"

    body = []
    # The browser window, with the page in it
    body.append(
        f'<rect x="{X0 - 0.5}" y="{Y0 - 0.5}" width="{WW + 1}" height="{num(ph + BAR + 1)}" rx="9" fill="{t["surface"]}" stroke="{t["border"]}"/>'
        + "".join(f'<circle cx="{X0 + 16 + i * 15}" cy="{Y0 + BAR / 2}" r="4.5" fill="{c}"/>' for i, c in enumerate((t["red"], t["gold"], t["faint"])))
        + f'<rect x="{X0 + 72}" y="{Y0 + 7}" width="{WW - 144}" height="{BAR - 14}" rx="8" fill="{t["panel"]}" stroke="{t["border"]}"/>'
        f'<text class="mono" x="{X0 + WW / 2}" y="{Y0 + BAR / 2 + 4}" text-anchor="middle" font-size="11" fill="{t["muted"]}">report.html · {PW} × {PH}</text>'
        f'<g clip-path="url(#c-win)"><use href="#c-page" xlink:href="#c-page" transform="translate({X0} {Y0 + BAR}) scale({ps:.5f})"/></g>'
    )

    # The right side: which selector, the capture itself, its size and the call that took it
    RX, RW = 500, 436
    SY = 36
    body.append(f'<text class="mono" x="{RX}" y="{SY + 4}" font-size="12" fill="{t["muted"]}">selector=</text>')
    chip_x = RX + width_of("selector=", 12) + 10
    chips = []
    for sel, _ in TARGETS:
        w = width_of(f'"{sel}"', 12) + 18
        chips.append((chip_x, w))
        body.append(
            f'<rect x="{num(chip_x)}" y="{SY - 13}" width="{num(w)}" height="24" rx="12" fill="{t["surface"]}" stroke="{t["border"]}"/>'
            f'<text class="mono" x="{num(chip_x + w / 2)}" y="{SY + 4}" text-anchor="middle" font-size="12" fill="{t["muted"]}">"{escape(sel)}"</text>'
        )
        chip_x += w + 8
    stage = (RX, 64, RW, 290)
    body.append(
        f'<rect x="{stage[0]}" y="{stage[1]}" width="{stage[2]}" height="{stage[3]}" rx="10" fill="url(#c-check)" stroke="{t["border"]}"/>'
    )
    code_y = 410
    body.append(f'<rect x="{RX}" y="{code_y}" width="{RW}" height="60" rx="10" fill="{t["surface"]}" stroke="{t["border"]}"/>')

    STILL = 1
    for k, ((sel, out), (chip_x, chip_w)) in enumerate(zip(TARGETS, chips, strict=True)):
        bx, by, bw, bh = d["boxes"][sel]
        x, y, w, h = X0 + bx * ps, Y0 + BAR + by * ps, bw * ps, bh * ps
        size = d["lab"][f"{sel}|0"]["sizes"]["2"]
        on = f"--t:{k * T:.1f}s;opacity:{1 if k == STILL else 0}"
        tag = f"{sel}  {round(bw)} × {round(bh)}"
        win = (
            f'<path d="M{X0},{Y0 + BAR}h{WW}v{num(ph)}h{-WW}z M{num(x)},{num(y)}v{num(h)}h{num(w)}v{num(-h)}z" '
            f'fill="{t["dim"]}" fill-rule="evenodd"/>'
        )
        frame = (
            f'<g class="c-seek" style="--t:{k * T:.1f}s">'
            f'<rect x="{num(x)}" y="{num(y)}" width="{num(w)}" height="{num(h)}" fill="none" stroke="{t["red"]}" stroke-width="1.5"/>'
            f'<path d="{brackets(x - 4, y - 4, w + 8, h + 8, 12)}" fill="none" stroke="{t["red"]}" stroke-width="2.5" stroke-linecap="square"/></g>'
            + label(t, x - 4, y - 7, tag, 10.5)
        )
        flash = f'<rect class="c-flash" style="--t:{k * T:.1f}s" x="{num(x)}" y="{num(y)}" width="{num(w)}" height="{num(h)}" fill="{t["flash"]}"/>'
        body.append(f'<g class="c-win" style="{on}">{win}{frame}</g>{flash}')

        # (Its chip, lit)
        body.append(
            f'<g class="c-win" style="{on}"><rect x="{num(chip_x)}" y="{SY - 13}" width="{num(chip_w)}" height="24" rx="12" fill="{t["red"]}"/>'
            f'<text class="mono" x="{num(chip_x + chip_w / 2)}" y="{SY + 4}" text-anchor="middle" font-size="12" font-weight="600" fill="#fff">"{escape(sel)}"</text></g>'
        )

        # (The capture, on the transparent stage)
        so = min((stage[2] - 56) / bw, (stage[3] - 56) / bh)
        cw, ch = bw * so, bh * so
        cx, cy = stage[0] + (stage[2] - cw) / 2, stage[1] + (stage[3] - ch) / 2
        defs.append(f'<clipPath id="c-crop{k}"><rect x="{num(cx)}" y="{num(cy)}" width="{num(cw)}" height="{num(ch)}"/></clipPath>')
        body.append(
            f'<g class="c-out" style="{on}">'
            f'<rect x="{num(cx)}" y="{num(cy)}" width="{num(cw)}" height="{num(ch)}" fill="#fff" filter="url(#c-shadow)"/>'
            f'<g clip-path="url(#c-crop{k})"><use href="#c-page" xlink:href="#c-page" transform="translate({num(cx)} {num(cy)}) scale({so:.5f}) translate({-bx} {-by})"/></g>'
            f'<text class="mono" x="{RX}" y="{stage[1] + stage[3] + 26}" font-size="13" font-weight="700" fill="{t["ink"]}">{out}</text>'
            f'<text class="mono" x="{RX + RW}" y="{stage[1] + stage[3] + 26}" text-anchor="end" font-size="12" fill="{t["muted"]}">'
            f'{thousands(size["w"])} × {thousands(size["h"])} px  ·  {kb(size["bytes"])}  ·  {round(size["ms"])} ms</text></g>'
        )

        # (And the call)
        q = f'<tspan fill="{t["string"]}">'
        line1 = f'nokap.<tspan font-weight="700">webshot</tspan>({q}"report.html"</tspan>, {q}"{out}"</tspan>,'
        line2 = f'{"&#160;" * 14}selector=<tspan fill="{t["red"]}" font-weight="700">"{escape(sel)}"</tspan>, zoom=2)'
        body.append(
            f'<g class="c-win" style="{on}"><text class="mono" font-size="12.5" fill="{t["ink"]}">'
            f'<tspan x="{RX + 16}" y="{code_y + 25}">{line1}</tspan><tspan x="{RX + 16}" y="{code_y + 44}">{line2}</tspan></text></g>'
        )

    body.append(
        f'<text x="{RX}" y="500" font-size="13" fill="{t["muted"]}">The element\'s own box, measured in the page, taken alone and at</text>'
        f'<text x="{RX}" y="519" font-size="13" fill="{t["muted"]}">twice the pixels. <tspan class="mono" fill="{t["ink"]}">expand=</tspan> pads it, and a list of selectors takes</text>'
        f'<text x="{RX}" y="538" font-size="13" fill="{t["muted"]}">the box around them all.</text>'
    )
    return svg(t, W, H, "A selector finds its element in a page and nokap captures just that box", css, defs, body)


# ── The pipe: one capture, message by message ──────────────────────────────────────────────────

SLOW = 25  # how much slower than it happened
SHOWN = [
    ("out", "Target.createTarget"),
    ("event", "Target.attachedToTarget"),
    ("out", "Emulation.setDeviceMetricsOverride"),
    ("out", "Page.navigate"),
    ("event", "Page.frameNavigated"),
    ("event", "Page.loadEventFired"),
    ("out", "Runtime.evaluate"),
    ("in", "Runtime.evaluate"),
    ("out", "Page.captureScreenshot"),
    ("in", "Page.captureScreenshot"),
    ("out", "Target.closeTarget"),
    ("in", "Target.closeTarget"),
]


def pipe(t: dict, d: dict, chart_uri: str) -> str:
    p = d["pipe"]
    W, H = 960, 520
    C = 8.5
    LEAD = 0.5  # (when the first command goes)
    TRAVEL = 0.5  # (how long a message takes to cross)
    A, B = 196, 764  # (the lanes' ends)
    OUT_Y, IN_Y = 48, 78
    when = lambda ms: LEAD + ms * SLOW / 1000  # noqa: E731
    colors = {"out": t["cmd"], "in": t["reply"], "event": t["event"]}
    css = ""
    defs = [
        f'<marker id="p-arrow" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
        f'<path d="M0,0.5 7.5,4 0,7.5z" fill="{t["faint"]}"/></marker>'
    ]
    body = []

    # The two ends, and the pipe between them
    for x, name, sub in ((24, "nokap", "Python"), (W - 24 - 160, "Chrome", d["chrome"].replace("/", " ").split(".")[0] + " · headless")):
        body.append(
            f'<rect x="{x}" y="24" width="160" height="78" rx="12" fill="{t["surface"]}" stroke="{t["border"]}"/>'
            f'<text x="{x + 80}" y="58" text-anchor="middle" font-size="19" font-weight="800" fill="{t["red"] if name == "nokap" else t["ink"]}">{name}</text>'
            f'<text class="mono" x="{x + 80}" y="80" text-anchor="middle" font-size="11" fill="{t["muted"]}">{escape(sub)}</text>'
        )
    body.append(
        f'<line x1="{A}" y1="{OUT_Y}" x2="{B}" y2="{OUT_Y}" stroke="{t["border"]}" stroke-width="12" stroke-linecap="round"/>'
        f'<line x1="{A}" y1="{IN_Y}" x2="{B}" y2="{IN_Y}" stroke="{t["border"]}" stroke-width="12" stroke-linecap="round"/>'
        f'<text class="mono" x="{(A + B) / 2}" y="{OUT_Y - 13}" text-anchor="middle" font-size="11" fill="{t["muted"]}">fd 3 · commands →</text>'
        f'<text class="mono" x="{(A + B) / 2}" y="{IN_Y + 24}" text-anchor="middle" font-size="11" fill="{t["muted"]}">← replies and events · fd 4</text>'
    )

    # The messages, crossing (each one as long as it is big)
    css += ".pk { opacity: 0; animation: pk 8.5s linear var(--t) infinite both; }\n"
    css += keyframes(
        "pk",
        C,
        [
            (0, "opacity: 0; transform: none; animation-timing-function: cubic-bezier(0.4, 0, 0.6, 1)"),
            (0.02, "opacity: 1"),
            (TRAVEL, "opacity: 1; transform: translateX(var(--L))"),
            (TRAVEL + 0.08, "opacity: 0; transform: translateX(var(--L))"),
            (C, "opacity: 0; transform: translateX(var(--L))"),
        ],
    )
    packets = []
    for m in p["messages"]:
        w = max(10, min(150, 10 + 11 * math.log2(max(1, m["bytes"] / 64))))
        if m["dir"] == "out":
            x, L, y, start = A, B - A - w, OUT_Y, when(m["t"])
        else:
            x, L, y, start = B - w, -(B - A - w), IN_Y, when(m["t"]) - TRAVEL
        packets.append(
            f'<rect class="pk" style="--t:{start:.3f}s;--L:{L:.1f}px" x="{num(x)}" y="{y - 4.5}" width="{num(w)}" height="9" rx="4.5" fill="{colors[m["dir"]]}"/>'
        )
    body.append(f'<g aria-hidden="true">{"".join(packets)}</g>')

    # The log, a line for each of the messages that matter as it's sent or comes in
    LY0, LH = 150, 25
    body.append(
        f'<text class="mono" font-size="10.5" fill="{t["faint"]}" letter-spacing="0.5">'
        f'<tspan x="80" y="{LY0 - 14}" text-anchor="end">MS</tspan><tspan x="122" y="{LY0 - 14}">ID</tspan>'
        f'<tspan x="160" y="{LY0 - 14}">METHOD</tspan><tspan x="596" y="{LY0 - 14}" text-anchor="end">BYTES</tspan></text>'
        f'<line x1="24" x2="604" y1="{LY0 - 7}" y2="{LY0 - 7}" stroke="{t["border"]}"/>'
    )
    picked, taken = [], set()
    for want in SHOWN:
        for i, m in enumerate(p["messages"]):
            if i not in taken and (m["dir"], m["method"]) == want:
                picked.append(m)
                taken.add(i)
                break
    for r, m in enumerate(picked):
        y = LY0 + 10 + r * LH
        at = when(m["t"])
        css += f".lr{r} {{ animation: lr{r} {C}s ease-out infinite both; }}\n" + keyframes(
            f"lr{r}",
            C,
            [(0, "opacity: 0; transform: translateX(-6px)"), (at, "opacity: 0; transform: translateX(-6px)"), (at + 0.25, "opacity: 1; transform: none"), (C - 0.6, "opacity: 1"), (C - 0.2, "opacity: 0"), (C, "opacity: 0")],
        )
        arrow = {"out": "→", "in": "←", "event": "•"}[m["dir"]]
        mid = f'#{m["id"]}' if m.get("id") is not None else ""
        big = m["bytes"] > 10_000
        body.append(
            f'<g class="lr{r}"><text class="mono" font-size="12.5" fill="{t["ink"]}">'
            f'<tspan x="80" y="{y}" text-anchor="end" fill="{t["muted"]}">{m["t"]:.1f}</tspan>'
            f'<tspan x="96" y="{y}" fill="{colors[m["dir"]]}" font-weight="700">{arrow}</tspan>'
            f'<tspan x="122" y="{y}" fill="{t["faint"]}">{mid}</tspan>'
            f'<tspan x="160" y="{y}" font-weight="{700 if m["dir"] == "out" else 400}">{escape(m["method"])}</tspan>'
            f'<tspan x="596" y="{y}" text-anchor="end" fill="{t["red"] if big else t["muted"]}" font-weight="{700 if big else 400}">{thousands(m["bytes"])}</tspan>'
            f"</text></g>"
        )

    # What came back: the chart, the moment its screenshot's reply is in
    shot = next(m for m in p["messages"] if m["dir"] == "in" and m["method"] == "Page.captureScreenshot")
    got = when(shot["t"])
    cap = p["capture"]
    KX, KY, KW = 628, 128, 308
    kh = KW * cap["h"] / cap["w"]
    body.append(
        f'<rect x="{KX}" y="{KY}" width="{KW}" height="{num(kh + 16)}" rx="10" fill="url(#p-wait)" stroke="{t["border"]}" stroke-dasharray="4 4"/>'
        f'<text class="mono" x="{KX + KW / 2}" y="{num(KY + kh / 2 + 12)}" text-anchor="middle" font-size="11" fill="{t["faint"]}">selector="{p["selector"]}"</text>'
    )
    defs.append(f'<pattern id="p-wait" width="8" height="8" patternUnits="userSpaceOnUse"><rect width="8" height="8" fill="{t["panel"]}"/></pattern>')
    css += f".p-got {{ animation: p-got {C}s ease-out infinite both; }}\n" + keyframes(
        "p-got",
        C,
        [(0, "opacity: 0; transform: scale(0.94)"), (got, "opacity: 0; transform: scale(0.94); animation-timing-function: cubic-bezier(0.3, 1.5, 0.5, 1)"), (got + 0.45, "opacity: 1; transform: none"), (C - 0.6, "opacity: 1"), (C - 0.2, "opacity: 0"), (C, "opacity: 0")],
    )
    css += ".p-got { transform-box: fill-box; transform-origin: center; }\n"
    body.append(
        f'<g class="p-got"><rect x="{KX}" y="{KY}" width="{KW}" height="{num(kh + 16)}" rx="10" fill="#fff" stroke="{t["border"]}"/>'
        f'<image x="{KX + 8}" y="{KY + 8}" width="{KW - 16}" height="{num(kh)}" href="{chart_uri}" xlink:href="{chart_uri}"/>'
        f'<text class="mono" x="{KX}" y="{num(KY + kh + 40)}" font-size="12.5" font-weight="700" fill="{t["ink"]}">chart.png</text>'
        f'<text class="mono" x="{KX + KW}" y="{num(KY + kh + 40)}" text-anchor="end" font-size="12" fill="{t["muted"]}">{cap["w"]} × {cap["h"]} px · {kb(cap["bytes"])}</text></g>'
    )

    # The whole exchange, in four numbers
    stats = [(f'{round(p["ms"])} ms', "start to finish"), (str(p["commands"]), "commands"), (str(p["events"]), "events"), (kb(p["bytes"]), "over the pipe")]
    for i, (big, small) in enumerate(stats):
        sx, sy = KX + (i % 2) * (KW / 2 + 6), KY + kh + 66 + (i // 2) * 62
        body.append(
            f'<rect x="{num(sx)}" y="{num(sy)}" width="{num(KW / 2 - 6)}" height="52" rx="9" fill="{t["surface"]}" stroke="{t["border"]}"/>'
            f'<text x="{num(sx + 14)}" y="{num(sy + 25)}" font-size="19" font-weight="800" fill="{t["ink"]}">{big}</text>'
            f'<text x="{num(sx + 14)}" y="{num(sy + 42)}" font-size="11.5" fill="{t["muted"]}">{small}</text>'
        )

    # A timeline of it all along the bottom, with its playhead
    TX0, TX1, TY = 24, W - 24, 470
    span = p["ms"]
    ticks = "".join(
        f'<line x1="{num(TX0 + (TX1 - TX0) * m["t"] / span)}" x2="{num(TX0 + (TX1 - TX0) * m["t"] / span)}" y1="{TY - 7}" y2="{TY + 7}" stroke="{colors[m["dir"]]}" stroke-width="2"/>'
        for m in p["messages"]
    )
    body.append(f'<line x1="{TX0}" x2="{TX1}" y1="{TY}" y2="{TY}" stroke="{t["border"]}" stroke-width="2"/>{ticks}')
    css += f".p-head {{ animation: p-head {C}s linear infinite both; }}\n" + keyframes(
        "p-head",
        C,
        [(0, "transform: none; opacity: 1"), (LEAD, "transform: none"), (when(span), f"transform: translateX({TX1 - TX0}px)"), (C - 0.6, f"transform: translateX({TX1 - TX0}px); opacity: 1"), (C - 0.2, f"transform: translateX({TX1 - TX0}px); opacity: 0"), (C, "opacity: 0")],
    )
    body.append(
        f'<g style="transform: translateX({TX1 - TX0}px)" class="p-head"><line x1="{TX0}" x2="{TX0}" y1="{TY - 13}" y2="{TY + 13}" stroke="{t["red"]}" stroke-width="2.5" stroke-linecap="round"/></g>'
        f'<text class="mono" x="{TX0}" y="{TY + 28}" font-size="11" fill="{t["faint"]}">0 ms</text>'
        f'<text class="mono" x="{TX1}" y="{TY + 28}" text-anchor="end" font-size="11" fill="{t["faint"]}">{span:.0f} ms</text>'
        f'<text x="{W / 2}" y="{TY + 28}" text-anchor="middle" font-size="12" fill="{t["muted"]}">'
        f'One <tspan class="mono" fill="{t["ink"]}">webshot(selector="{p["selector"]}")</tspan> on a warm renderer, played back {SLOW}× slower</text>'
    )
    return svg(t, W, H, f"One capture over Chrome's pipe: {p['commands']} commands, {p['events']} events, {round(p['ms'])} ms", css, defs, body)


# ── The race: twelve captures, three ways ──────────────────────────────────────────────────────


def race(t: dict, d: dict) -> str:
    b = d["bench"]
    lanes = [
        ("nokap.Renderer()", "one browser, kept warm", [b["renderer"]["startup"]] + b["renderer"]["times"], True, b["renderer"]["median"]),
        ("nokap.webshot() × 12", "a fresh browser for each", b["fresh"]["times"], False, b["fresh"]["median"]),
        ("chrome --screenshot × 12", "Chrome's own CLI", b["chrome_cli"]["times"], False, b["chrome_cli"]["median"]),
    ]
    W, H = 960, 330
    X0, X1 = 300, 812
    longest = max(sum(times) for _, _, times, _, _ in lanes)
    C = round(longest / 1000 + 2.8, 1)
    px = (X1 - X0) / longest
    css = ""
    body = [
        f'<text x="24" y="38" font-size="15" font-weight="700" fill="{t["ink"]}">Twelve captures of the same page, in real time</text>'
        f'<text class="mono" x="{W - 24}" y="38" text-anchor="end" font-size="11" fill="{t["faint"]}">{escape(d["chrome"].replace("/", " "))}</text>'
    ]
    defs = [
        f'<linearGradient id="r-heat" x1="0" x2="1"><stop offset="0" stop-color="{t["red"]}"/><stop offset="1" stop-color="{t["ember"]}"/></linearGradient>'
    ]
    n = 0
    for li, (name, sub, times, warm, median) in enumerate(lanes):
        y = 84 + li * 68
        body.append(
            f'<text class="mono" x="24" y="{y}" font-size="13.5" font-weight="700" fill="{t["red"] if warm else t["ink"]}">{escape(name)}</text>'
            f'<text x="24" y="{y + 19}" font-size="12" fill="{t["muted"]}">{escape(sub)}</text>'
            f'<rect x="{X0}" y="{y - 10}" width="{X1 - X0}" height="20" rx="5" fill="{t["surface"]}" stroke="{t["border"]}"/>'
        )
        start = 0.0
        for i, ms in enumerate(times):
            x, w = X0 + start * px, ms * px
            a, z = start / 1000, (start + ms) / 1000
            startup = warm and i == 0
            css += f".rs{n} {{ animation: rs{n} {C}s linear infinite both; transform-box: fill-box; transform-origin: 0 50%; }}\n" + keyframes(
                f"rs{n}", C, [(0, "transform: scaleX(0); opacity: 1"), (a, "transform: scaleX(0)"), (z, "transform: none"), (C - 0.5, "transform: none; opacity: 1"), (C - 0.1, "opacity: 0"), (C, "transform: scaleX(0); opacity: 0")]
            )
            fill = t["deep"] if startup else ("url(#r-heat)" if warm else t["faint"])
            body.append(
                f'<rect class="rs{n}" x="{num(x + 0.75)}" y="{y - 8}" width="{num(max(1, w - 1.5))}" height="16" rx="3" fill="{fill}"'
                f' opacity="{1 if warm else 0.9}"/>'
            )
            n += 1
            start += ms
        if warm:
            body.append(
                f'<text class="mono fade" style="--t:0.2s" x="{num(X0 + times[0] * px / 2)}" y="{y + 25}" text-anchor="middle" font-size="9.5" fill="{t["muted"]}">start</text>'
            )
        end = start / 1000
        css += f".rt{li} {{ animation: rt{li} {C}s ease-out infinite both; }}\n" + keyframes(
            f"rt{li}", C, [(0, "opacity: 0"), (end, "opacity: 0"), (end + 0.25, "opacity: 1"), (C - 0.5, "opacity: 1"), (C - 0.1, "opacity: 0"), (C, "opacity: 0")]
        )
        body.append(
            f'<g class="rt{li}"><text x="{W - 24}" y="{y + 2}" text-anchor="end" font-size="20" font-weight="800" fill="{t["red"] if warm else t["ink"]}">{start / 1000:.1f} s</text>'
            f'<text class="mono" x="{W - 24}" y="{y + 20}" text-anchor="end" font-size="11" fill="{t["muted"]}">{round(median)} ms each</text></g>'
        )

    # The clock along the bottom, and the playhead sweeping through them
    AY = 84 + 3 * 68 - 22
    ticks = []
    for s in range(0, int(longest // 1000) + 1):
        x = X0 + s * 1000 * px
        ticks.append(
            f'<line x1="{num(x)}" x2="{num(x)}" y1="{AY - 4}" y2="{AY + 4}" stroke="{t["faint"]}"/>'
            f'<text class="mono" x="{num(x)}" y="{AY + 18}" text-anchor="middle" font-size="10.5" fill="{t["faint"]}">{s} s</text>'
        )
    body.append(f'<line x1="{X0}" x2="{X1}" y1="{AY}" y2="{AY}" stroke="{t["border"]}"/>' + "".join(ticks))
    css += f".r-head {{ animation: r-head {C}s linear infinite both; }}\n" + keyframes(
        "r-head", C, [(0, "transform: none; opacity: 0.8"), (longest / 1000, f"transform: translateX({X1 - X0}px); opacity: 0.8"), (longest / 1000 + 0.4, f"transform: translateX({X1 - X0}px); opacity: 0"), (C, "opacity: 0")]
    )
    body.append(f'<line class="r-head" style="opacity:0" x1="{X0}" x2="{X0}" y1="62" y2="{AY}" stroke="{t["red"]}" stroke-width="1.5" stroke-dasharray="3 3"/>')
    r, f = b["renderer"], b["fresh"]
    body.append(
        f'<text x="24" y="{H - 22}" font-size="12.5" fill="{t["muted"]}">The warm renderer pays for Chrome\'s start once ({round(r["startup"])} ms) and then takes each shot in '
        f'<tspan font-weight="700" fill="{t["ink"]}">{round(r["median"])} ms</tspan>, {f["median"] / r["median"]:.1f}× quicker than starting a browser for each.</text>'
    )
    return svg(t, W, H, "Twelve captures: a warm nokap Renderer against a fresh browser each time and chrome --screenshot", css, defs, body)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    d = data()
    page_uri = webp(CAPTURES / d["page_shot"]["file"], d["page"][0], 74)
    chart_uri = webp(CAPTURES / "pipe-chart.png", 584, 80)
    for theme, t in THEMES.items():
        figures = {
            "hero": hero(t, theme),
            "capture": capture(t, d, page_uri),
            "pipe": pipe(t, d, chart_uri),
            "race": race(t, d),
        }
        for name, text in figures.items():
            path = OUT / f"{name}.{theme}.svg"
            path.write_text(text)
            print(f"{path.relative_to(ROOT)}  {len(text.encode()) / 1024:.0f} KB")


if __name__ == "__main__":
    main()
