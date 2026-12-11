#!/usr/bin/env python3
"""Draws nokap's logo and writes every file of it into `assets/logo/`.

The mark is a worn-out ball cap, frayed and patched, cut through by a red gash that throws
off shards and drops as it goes (it's "no cap", after all). The wordmark is drawn in
monoline strokes, so there's no font to load. From the one geometry come:

- the mark and the lockup (mark and wordmark), light and dark, still and animated (CSS only,
  so they play wherever an SVG <img> does, and they finish on the still picture);
- PNGs of both at a range of sizes, a simplified icon for favicons (an ICO, PNGs and an SVG
  that follows the system's color scheme) and an Apple touch icon;
- a social card for link previews; and
- `geometry.json`, the pieces the homepage's script animates.

The PNGs are rendered by nokap itself: each picture is captured twice, over white and over
black, and the two captures give back the exact alpha of every pixel. Run it again after
changing anything here (it needs Chrome, and Pillow and NumPy for the PNGs):

    python scripts/brand.py
"""

from __future__ import annotations

import io
import json
import math
import random
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "assets" / "logo"

Pt = tuple[float, float]

THEMES = {
    "light": {
        "cap": "#17181c",
        "word": "#17181c",
        "red": "#e0142f",
        "deep": "#8a0618",
        "glint": "#ff8a96",
        "paper": "#ffffff",
    },
    "dark": {
        "cap": "#ece5d8",
        "word": "#f3efe8",
        "red": "#ff3048",
        "deep": "#9e0a20",
        "glint": "#ffc2c8",
        "paper": "#0d1117",
    },
}


# ── Geometry helpers ───────────────────────────────────────────────────────────────────────────


def num(v: float) -> str:
    s = f"{v:.2f}".rstrip("0").rstrip(".")
    return "0" if s == "-0" else s


def bez(p0: Pt, p1: Pt, p2: Pt, p3: Pt, n: int = 20) -> list[Pt]:
    """Points along a cubic Bézier, from p0 up to (but not including) p3."""
    pts = []
    for i in range(n):
        t = i / n
        u = 1 - t
        pts.append(
            (
                u**3 * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0] + t**3 * p3[0],
                u**3 * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1] + t**3 * p3[1],
            )
        )
    return pts


def lerp(a: Pt, b: Pt, t: float) -> Pt:
    return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)


def line(a: Pt, b: Pt, n: int = 8) -> list[Pt]:
    return [lerp(a, b, i / n) for i in range(n)]


def arclen(points: list[Pt]) -> list[float]:
    s = [0.0]
    for (ax, ay), (bx, by) in zip(points, points[1:]):
        s.append(s[-1] + math.hypot(bx - ax, by - ay))
    return s


def wobble(points: list[Pt], amp: float, seed: int, closed: bool = True, waves: int = 5) -> list[Pt]:
    """Nudge each point along its normal by a smooth random amount: a hand-worn outline."""
    rng = random.Random(seed)
    terms = [(rng.randint(1, waves + 3), rng.uniform(0, math.tau), rng.uniform(0.4, 1)) for _ in range(waves)]
    total = sum(a for _, _, a in terms)
    s = arclen(points + ([points[0]] if closed else []))
    length = s[-1] or 1
    out = []
    n = len(points)
    for i, (x, y) in enumerate(points):
        a = points[(i - 1) % n] if closed or i > 0 else points[i]
        b = points[(i + 1) % n] if closed or i < n - 1 else points[i]
        dx, dy = b[0] - a[0], b[1] - a[1]
        d = math.hypot(dx, dy) or 1
        k = s[i] / length
        off = amp * sum(w * math.sin(math.tau * f * k + ph) for f, ph, w in terms) / total
        out.append((x - dy / d * off, y + dx / d * off))
    return out


def smooth(points: list[Pt], closed: bool = True) -> str:
    """A Catmull-Rom spline through the points, as an SVG path."""
    n = len(points)
    if n < 2:
        return ""
    d = [f"M{num(points[0][0])},{num(points[0][1])}"]
    last = n if closed else n - 1
    for i in range(last):
        p0 = points[(i - 1) % n] if closed or i > 0 else points[i]
        p1 = points[i]
        p2 = points[(i + 1) % n]
        p3 = points[(i + 2) % n] if closed or i + 2 < n else p2
        c1 = (p1[0] + (p2[0] - p0[0]) / 6, p1[1] + (p2[1] - p0[1]) / 6)
        c2 = (p2[0] - (p3[0] - p1[0]) / 6, p2[1] - (p3[1] - p1[1]) / 6)
        d.append(f"C{num(c1[0])},{num(c1[1])} {num(c2[0])},{num(c2[1])} {num(p2[0])},{num(p2[1])}")
    if closed:
        d.append("Z")
    return "".join(d)


def poly(points: list[Pt], closed: bool = True) -> str:
    d = "M" + " L".join(f"{num(x)},{num(y)}" for x, y in points)
    return d + ("Z" if closed else "")


# ── The cap ────────────────────────────────────────────────────────────────────────────────────


@dataclass
class Cap:
    """The cap's shapes (in a 256-unit square), each an SVG path."""

    crown: str
    bill: str
    # Cut out of the cap: lines (seams, the band, the bill's edge) and their widths, dashed
    # stitching, and holes
    cuts: list[tuple[str, float]] = field(default_factory=list)
    stitches: list[tuple[str, float]] = field(default_factory=list)
    holes: list[str] = field(default_factory=list)
    # Loose threads, in the cap's color
    threads: list[tuple[str, float]] = field(default_factory=list)
    button: Pt = (0, 0)
    outline: list[str] = field(default_factory=list)


def cap(detail: bool = True) -> Cap:
    worn = 1.6 if detail else 0.0
    # The crown, from the back of the band up over the top and down the front
    back, top, front = (32, 172), (104, 68), (194, 150)
    crown_pts = (
        bez(back, (24, 124), (52, 72), top, 26)
        + bez(top, (156, 62), (192, 98), front, 26)
        + bez(front, (194, 160), (190, 168), (184, 172), 4)
        + bez((184, 172), (140, 181), (80, 182), back, 22)
    )
    crown_pts = wobble(crown_pts, worn, seed=7)

    # The bill, a crescent seen a little from above, with a bite torn out of its edge
    tip = (250, 176)
    upper = bez((150, 150), (190, 140), (232, 148), tip, 22)
    rim = bez(tip, (254, 184), (248, 190), (238, 191), 5)
    edge = bez((238, 191), (214, 192), (190, 187), (156, 180), 20)
    if detail:
        # (The bite: a ragged notch in the rim)
        edge = edge[:5] + [(229, 189.5), (225, 183), (222, 188.2), (217, 185.5), (214, 190.5)] + edge[8:]
    bill_pts = upper + rim + edge + [(150, 172)]
    bill_pts = wobble(bill_pts, worn * 0.6, seed=11)

    c = Cap(crown=smooth(crown_pts), bill=smooth(bill_pts), button=(104, 67))
    c.outline = [c.crown, c.bill]

    bold = 1 if detail else 2.1
    # The bill tucks under the crown's front, with a line of shadow where they meet
    c.cuts.append((smooth(bez((146, 160), (166, 154), (180, 152), (196, 151), 10), closed=False), 4.2 * bold))
    # The band along the bottom of the crown
    c.cuts.append(
        (smooth(wobble(bez((38, 160), (84, 168), (140, 167), (184, 158), 18), worn * 0.5, 3, closed=False), closed=False), 3.4 * bold)
    )
    # The seams, from the button down
    seams = [
        bez((104, 70), (84, 90), (70, 130), (70, 162), 16),
        bez((104, 70), (124, 92), (136, 128), (138, 165), 16),
    ]
    for i, s in enumerate(seams if detail else []):
        c.cuts.append((smooth(wobble(s, worn * 0.7, 20 + i, closed=False), closed=False), 3.2))
    # The back strap's arch
    c.holes.append(smooth(bez((40, 175), (40, 150), (64, 148), (66, 175), 10) + [(54, 178)]))
    if detail:
        # Stitching beside the seams, along the band and across the bill
        for (dx, s) in ((7, seams[0]), (-7, seams[1])):
            c.stitches.append((smooth([(x + dx * (1 - (y - 62) / 140), y) for x, y in s[3:]], closed=False), 1.9))
        c.stitches.append((smooth(bez((44, 168), (88, 176), (140, 175), (182, 166), 18), closed=False), 1.9))
        c.stitches.append((smooth(bez((164, 162), (196, 156), (226, 162), (243, 176), 14), closed=False), 1.8))
        c.stitches.append((smooth(bez((168, 170), (198, 168), (222, 172), (236, 182), 14), closed=False), 1.8))
        # The eyelets
        for x, y in ((84, 100), (132, 98)):
            c.holes.append(_circle(x, y, 3.6))
        # A patch on the back of the crown, sewn on with crosses
        patch = [(46, 120), (68, 113), (73, 136), (50, 143)]
        c.cuts.append((poly(patch), 2.6))
        for (x, y) in ((52, 122), (63, 119), (55, 135), (66, 132)):
            c.cuts.append((f"M{x - 2.4},{y - 2.4} L{x + 2.4},{y + 2.4} M{x + 2.4},{y - 2.4} L{x - 2.4},{y + 2.4}", 1.6))
        # Frayed threads hanging off the bill and the band
        for x, y, dx, dy in ((241, 190, 3, 9), (232, 191, -1, 11), (203, 189, 2, 7), (196, 188, -3, 10)):
            c.threads.append((f"M{x},{y} q{dx * 0.2},{dy * 0.6} {dx},{dy}", 1.5))
        for x, y, dx, dy in ((92, 181, -2, 8), (99, 181, 2, 6), (150, 177, 1, 9)):
            c.threads.append((f"M{x},{y} q{dx * 0.4},{dy * 0.5} {dx},{dy}", 1.5))
    return c


def _angles(n: int) -> list[float]:
    return [math.tau * i / n for i in range(n)]


def _circle(x: float, y: float, r: float) -> str:
    return (
        f"M{num(x - r)},{num(y)} A{num(r)},{num(r)} 0 1 0 {num(x + r)},{num(y)} "
        f"A{num(r)},{num(r)} 0 1 0 {num(x - r)},{num(y)}Z"
    )


# ── The gash ───────────────────────────────────────────────────────────────────────────────────

# It runs from upper left to lower right, the way a "no" slash does
S0: Pt = (40, 24)
S1: Pt = (206, 236)
DIR = ((S1[0] - S0[0]), (S1[1] - S0[1]))
LEN = math.hypot(*DIR)
U = (DIR[0] / LEN, DIR[1] / LEN)  # along it
N = (U[1], -U[0])  # across it, toward the upper right


def gash_point(t: float, across: float = 0.0) -> Pt:
    """A point on the gash's centerline (which bows a little), `across` it."""
    bow = 7 * math.sin(math.pi * t)
    x = S0[0] + DIR[0] * t + N[0] * (bow + across)
    y = S0[1] + DIR[1] * t + N[1] * (bow + across)
    return (x, y)


def gash_width(t: float) -> float:
    # Deepest just past a third of the way, tapering to points at both ends
    k = t ** 0.75 * (1 - t) ** 1.15
    return 96 * k


def gash_shape(scale: float, seed: int, rough: float = 0.16, n: int = 46) -> str:
    rng = random.Random(seed)
    top, bottom = [], []
    for i in range(n + 1):
        t = i / n
        w = gash_width(t) * scale
        j = 1 + rough * rng.uniform(-1, 1) if 0 < i < n else 1
        k = 1 + rough * rng.uniform(-1, 1) if 0 < i < n else 1
        top.append(gash_point(t, w / 2 * j))
        bottom.append(gash_point(t, -w / 2 * k))
    return poly(top + bottom[::-1])


def glint_path() -> str:
    return smooth([gash_point(0.14 + 0.36 * i / 10, gash_width(0.14 + 0.36 * i / 10) * 0.26) for i in range(11)], closed=False)


@dataclass
class Particle:
    kind: str  # "shard", "drop", "fiber" or "dot"
    d: str  # its path, drawn around (0, 0)
    at: Pt  # where it ends up
    origin: Pt  # where it comes from, on the gash
    color: str  # "red", "deep" or "cap"
    rot: float = 0.0
    delay: float = 0.0


def particles(detail: bool = True, seed: int = 4) -> list[Particle]:
    """The spray: shards and drops thrown off the gash's far end, and a few bits of the cap."""
    rng = random.Random(seed)
    out: list[Particle] = []
    angle = math.atan2(U[1], U[0])

    def spray(count, t_lo, t_hi, spread, dist, kinds, side=0.0):
        for _ in range(count):
            t = rng.uniform(t_lo, t_hi)
            o = gash_point(t)
            a = angle + rng.uniform(-spread, spread) + side
            r = rng.uniform(*dist)
            at = (o[0] + math.cos(a) * r, o[1] + math.sin(a) * r)
            kind = rng.choice(kinds)
            size = rng.uniform(2.2, 5.4)
            rot = math.degrees(a) + rng.uniform(-25, 25)
            if kind == "shard":
                w = size * rng.uniform(0.45, 0.8)
                d = f"M{num(size * 1.9)},0 L{num(-size * 0.7)},{num(-w)} L{num(-size * 0.25)},0 L{num(-size * 0.8)},{num(w * 0.9)}Z"
            elif kind == "drop":
                s = size * 0.9
                d = f"M{num(s * 2.2)},0 C{num(s * 0.9)},{num(-s * 0.35)} {num(-s)},{num(-s)} {num(-s)},0 C{num(-s)},{num(s)} {num(s * 0.9)},{num(s * 0.35)} {num(s * 2.2)},0Z"
            elif kind == "fiber":
                d = f"M{num(-size * 1.4)},0 q{num(size * 0.8)},{num(-size * 0.9)} {num(size * 2.6)},{num(size * 0.2)}"
            else:
                d = _circle(0, 0, size * 0.42)
            color = "cap" if kind == "fiber" else rng.choice(["red", "red", "red", "deep"])
            out.append(Particle(kind, d, at, o, color, rot, rng.uniform(0, 0.12)))

    if detail:
        spray(9, 0.86, 0.98, 0.75, (18, 46), ["shard", "shard", "drop", "dot"])
        spray(5, 0.6, 0.84, 0.4, (18, 34), ["shard", "dot", "fiber"], side=-1.0)
        spray(4, 0.3, 0.6, 0.35, (16, 28), ["fiber", "dot", "shard"], side=1.2)
        spray(3, 0.02, 0.1, 0.6, (8, 16), ["dot", "shard"], side=math.pi)
    else:
        spray(3, 0.9, 0.97, 0.45, (22, 34), ["drop"])
    # (Keep the spray inside the picture)
    for p in out:
        p.at = (min(250, max(6, p.at[0])), min(250, max(6, p.at[1])))
    return out


def drips() -> list[tuple[Pt, float]]:
    """Where drops gather and run off the gash's lower edge, and how far they fall."""
    out = []
    for t, fall in ((0.46, 12), (0.62, 18), (0.74, 9)):
        w = gash_width(t)
        out.append((gash_point(t, -w / 2 + 1), fall))
    return out


def drip_path(at: Pt, fall: float, r: float = 3.0) -> str:
    x, y = at
    return (
        f"M{num(x - r * 0.8)},{num(y)} C{num(x - r * 0.6)},{num(y + fall * 0.55)} {num(x - r)},{num(y + fall - r)} "
        f"{num(x - r)},{num(y + fall)} A{num(r)},{num(r)} 0 0 0 {num(x + r)},{num(y + fall)} "
        f"C{num(x + r)},{num(y + fall - r)} {num(x + r * 0.6)},{num(y + fall * 0.55)} {num(x + r * 0.8)},{num(y)}Z"
    )


# ── The wordmark ───────────────────────────────────────────────────────────────────────────────

# Monoline strokes on an x-height of 96 (y from 0 to 96), stroke 24, left to right
WORD_STROKE = 24


def _ring(cx: float, cy: float, r: float) -> str:
    # (A circle as a path that starts at its top and runs clockwise, to be drawn in)
    return (
        f"M{num(cx)},{num(cy - r)} A{num(r)},{num(r)} 0 1 1 {num(cx)},{num(cy + r)} "
        f"A{num(r)},{num(r)} 0 1 1 {num(cx)},{num(cy - r)}"
    )


def wordmark() -> tuple[list[str], float]:
    x = 0.0
    strokes = []
    # n
    strokes.append(f"M{num(x)},96 V44 A40,40 0 0 1 {num(x + 80)},44 V96")
    x += 80 + 46
    # o
    strokes.append(_ring(x + 48, 48, 48))
    x += 96 + 46
    # k
    strokes.append(f"M{num(x)},-58 V96")
    strokes.append(f"M{num(x + 64)},2 L{num(x + 4)},60")
    strokes.append(f"M{num(x + 25)},40 L{num(x + 66)},96")
    x += 66 + 42
    # a
    strokes.append(_ring(x + 48, 48, 48))
    strokes.append(f"M{num(x + 96)},0 V96")
    x += 96 + 46
    # p
    strokes.append(f"M{num(x)},0 V152")
    strokes.append(_ring(x + 48, 48, 48))
    x += 96
    return strokes, x


# ── Pictures ───────────────────────────────────────────────────────────────────────────────────

SHIFT = 3.4  # how far the cut halves of the cap slip apart


def _halfplane(sign: int) -> str:
    """The side of the gash's line a half of the cap is on, as a big polygon."""
    a = (S0[0] - U[0] * 400, S0[1] - U[1] * 400)
    b = (S0[0] + U[0] * 800, S0[1] + U[1] * 800)
    far = 600 * sign
    return poly([a, b, (b[0] + N[0] * far, b[1] + N[1] * far), (a[0] + N[0] * far, a[1] + N[1] * far)])


def mark_parts(t: dict, ids: str, detail: bool = True, animated: bool = False) -> tuple[list[str], list[str]]:
    """The mark's <defs> and body, in a 256-unit square at the origin."""
    c = cap(detail)
    defs = []
    # The cap's cloth: the crown and bill, less the cuts and holes
    m = [f'<mask id="{ids}cloth" maskUnits="userSpaceOnUse" x="-20" y="-20" width="300" height="300">']
    m.append(f'<path d="{c.crown}" fill="#fff"/><path d="{c.bill}" fill="#fff"/>')
    for d, w in c.cuts:
        m.append(f'<path d="{d}" fill="none" stroke="#000" stroke-width="{num(w)}" stroke-linecap="round" stroke-linejoin="round"/>')
    for d, w in c.stitches:
        m.append(f'<path d="{d}" fill="none" stroke="#000" stroke-width="{num(w)}" stroke-dasharray="4 3.2" stroke-linecap="round"/>')
    for d in c.holes:
        m.append(f'<path d="{d}" fill="#000"/>')
    # (The button sits on its own little gap)
    bx, by = c.button
    if detail:
        m.append(f'<path d="{_circle(bx, by, 9.5)}" fill="#000"/><path d="{_circle(bx, by - 0.5, 6.5)}" fill="#fff"/>')
    else:
        m.append(f'<path d="{_circle(bx, by - 2, 9)}" fill="#fff"/>')
    m.append("</mask>")
    defs.append("".join(m))
    for sign, name in ((1, "hi"), (-1, "lo")):
        defs.append(f'<clipPath id="{ids}{name}"><path d="{_halfplane(sign)}"/></clipPath>')

    cloth = f'<rect x="-20" y="-20" width="300" height="300" fill="{t["cap"]}" mask="url(#{ids}cloth)"/>'
    threads = "".join(
        f'<path d="{d}" fill="none" stroke="{t["cap"]}" stroke-width="{num(w)}" stroke-linecap="round"/>' for d, w in c.threads
    )
    body = []
    # The two halves of the cut cap, slipped apart along the gash
    for sign, name in ((1, "hi"), (-1, "lo")):
        dx = N[0] * SHIFT * sign - U[0] * 1.2 * sign
        dy = N[1] * SHIFT * sign - U[1] * 1.2 * sign
        cls = f' class="nk-half nk-half-{name}"' if animated else ""
        style = f' style="--sx:{num(dx)}px;--sy:{num(dy)}px"' if animated else ""
        inner = f'<g transform="translate({num(dx)} {num(dy)})">{cloth}{threads}</g>' if not animated else f"<g>{cloth}{threads}</g>"
        body.append(f'<g clip-path="url(#{ids}{name})"><g{cls}{style}>{inner}</g></g>')

    # The gash: its ragged edge, its dark depth and a glint along it
    g = 1.0 if detail else 1.55
    gash = [
        f'<path class="nk-gash-flesh" d="{gash_shape(g, 2, 0.16 if detail else 0.08)}" fill="{t["red"]}"/>',
        f'<path class="nk-gash-deep" d="{gash_shape(0.36 * g, 9, 0.3 if detail else 0.12)}" fill="{t["deep"]}"/>',
    ]
    if detail:
        gash.append(f'<path class="nk-gash-glint" d="{glint_path()}" fill="none" stroke="{t["glint"]}" stroke-width="1.6" stroke-linecap="round" pathLength="1"/>')
    for at, fall in drips() if detail else []:
        gash.append(f'<path class="nk-drip" d="{drip_path(at, fall)}" fill="{t["red"]}" style="--fall:{num(fall)}px"/>')
    if animated:
        # (Revealed by a swipe along it)
        defs.append(
            f'<mask id="{ids}swipe" maskUnits="userSpaceOnUse" x="-20" y="-20" width="300" height="300">'
            f'<path class="nk-swipe" d="M{num(S0[0] - U[0] * 8)},{num(S0[1] - U[1] * 8)} L{num(S1[0] + U[0] * 8)},{num(S1[1] + U[1] * 8)}" '
            f'stroke="#fff" stroke-width="64" fill="none" pathLength="1"/></mask>'
        )
        body.append(f'<g mask="url(#{ids}swipe)"><g class="nk-gash">{"".join(gash)}</g></g>')
    else:
        body.append(f'<g class="nk-gash">{"".join(gash)}</g>')

    spray = []
    for p in particles(detail):
        color = t[p.color] if p.color != "cap" else t["cap"]
        paint = f'fill="none" stroke="{color}" stroke-width="1.5" stroke-linecap="round"' if p.kind == "fiber" else f'fill="{color}"'
        shape = f'<path d="{p.d}" {paint} transform="rotate({num(p.rot)})"/>'
        if animated:
            dx, dy = p.origin[0] - p.at[0], p.origin[1] - p.at[1]
            spray.append(
                f'<g transform="translate({num(p.at[0])} {num(p.at[1])})"><g class="nk-bit" '
                f'style="--dx:{num(dx)}px;--dy:{num(dy)}px;--pd:{num(p.delay)}s">{shape}</g></g>'
            )
        else:
            spray.append(f'<g transform="translate({num(p.at[0])} {num(p.at[1])})">{shape}</g>')
    body.append(f'<g class="nk-spray">{"".join(spray)}</g>')
    return defs, body


MARK_CSS = """
.nk-half { animation: nk-slip 0.5s cubic-bezier(0.2, 1.6, 0.4, 1) var(--cut) both; }
@keyframes nk-slip { from { transform: none; } to { transform: translate(var(--sx), var(--sy)); } }
.nk-cap-in { animation: nk-cap-in 0.7s cubic-bezier(0.2, 0.8, 0.2, 1) 0.1s both; transform-box: view-box; transform-origin: 50% 70%; }
@keyframes nk-cap-in { from { opacity: 0; transform: translateY(10px) scale(0.94) rotate(-4deg); } }
.nk-swipe { stroke-dasharray: 1 2; animation: nk-swipe 0.16s cubic-bezier(0.5, 0, 1, 0.6) var(--cut) both; }
@keyframes nk-swipe { from { stroke-dashoffset: 1; } to { stroke-dashoffset: 0; } }
.nk-gash-glint { stroke-dasharray: 0.25 1.5; stroke-dashoffset: 0.25; animation: nk-glint 6s ease-in-out calc(var(--cut) + 0.8s) infinite; }
@keyframes nk-glint { 0% { stroke-dashoffset: 0.25; opacity: 0; } 4% { opacity: 1; } 14% { stroke-dashoffset: -1; opacity: 1; } 15%, 100% { stroke-dashoffset: -1; opacity: 0; } }
.nk-bit { animation: nk-burst 0.7s cubic-bezier(0.1, 0.9, 0.25, 1) calc(var(--cut) + 0.06s + var(--pd)) both; }
@keyframes nk-burst { from { transform: translate(var(--dx), var(--dy)) scale(0.2); opacity: 0; } 20% { opacity: 1; } }
.nk-drip { transform-box: fill-box; transform-origin: 50% 0; animation: nk-drip 1.6s cubic-bezier(0.5, 0, 0.6, 1) calc(var(--cut) + 0.3s) both; }
@keyframes nk-drip { from { transform: scaleY(0.05); } }
.nk-flash { animation: nk-flash 0.45s ease-out var(--cut) both; }
@keyframes nk-flash { 0%, 100% { opacity: 0; } 10% { opacity: 0.85; } }
.nk-shake { animation: nk-shake 0.32s linear var(--cut) both; }
@keyframes nk-shake { 0%, 100% { transform: none; } 20% { transform: translate(2px, -1.5px); } 45% { transform: translate(-2px, 1.5px); } 70% { transform: translate(1px, -0.5px); } }
"""

WORD_CSS = """
.nk-word path { stroke-dasharray: 1 2; animation: nk-ink 0.55s cubic-bezier(0.65, 0, 0.35, 1) var(--t) both; }
@keyframes nk-ink { from { stroke-dashoffset: 1.01; } to { stroke-dashoffset: 0; } }
"""

STILL_CSS = "@media (prefers-reduced-motion: reduce) { .nk-logo * { animation: none !important; } }\n"


def _svg(width: float, height: float, title: str, defs: list[str], body: list[str], css: str = "") -> str:
    style = f"<style>{css}{STILL_CSS}</style>\n" if css else ""
    # (Its classes all start `nk-`, so that the homepage can set it inline, without clashes)
    root = ' class="nk-logo" style="--cut:0.85s"' if css else ""
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg"{root} width="{num(width)}" height="{num(height)}" '
        f'viewBox="0 0 {num(width)} {num(height)}" role="img" aria-label="{title}">\n'
        f"<title>{title}</title>\n{style}<defs>{''.join(defs)}</defs>\n" + "\n".join(body) + "\n</svg>\n"
    )


def mark_svg(theme: str, animated: bool = False, detail: bool = True) -> str:
    t = THEMES[theme]
    defs, body = mark_parts(t, "nk-", detail, animated)
    css = ""
    if animated:
        css = MARK_CSS
        body = [f'<g class="nk-shake"><g class="nk-cap-in">{body[0]}{body[1]}</g>{"".join(body[2:])}</g>']
        body.append(f'<rect class="nk-flash" x="-10" y="-10" width="276" height="276" fill="{t["glint"]}" style="mix-blend-mode:screen" opacity="0"/>')
    return _svg(256, 256, "nokap", defs, body, css)


def word_parts(t: dict, x0: float, y0: float, scale: float, animated: bool, start: float = 1.2) -> str:
    strokes, _ = wordmark()
    paths = []
    for i, d in enumerate(strokes):
        extra = f' pathLength="1" style="--t:{num(start + i * 0.09)}s"' if animated else ""
        paths.append(f'<path d="{d}"{extra}/>')
    return (
        f'<g class="nk-word" transform="translate({num(x0)} {num(y0)}) scale({num(scale)})" fill="none" '
        f'stroke="{t["word"]}" stroke-width="{WORD_STROKE}" stroke-linecap="round" stroke-linejoin="round">'
        + "".join(paths)
        + "</g>"
    )


LOCKUP = {"width": 860, "height": 256, "word_x": 292, "word_y": 92, "word_scale": 0.86}


def lockup_svg(theme: str, animated: bool = False) -> str:
    t = THEMES[theme]
    defs, body = mark_parts(t, "nk-", True, animated)
    css = ""
    if animated:
        css = MARK_CSS + WORD_CSS
        body = [f'<g class="nk-shake"><g class="nk-cap-in">{body[0]}{body[1]}</g>{"".join(body[2:])}</g>']
    body.append(word_parts(t, LOCKUP["word_x"], LOCKUP["word_y"], LOCKUP["word_scale"], animated))
    return _svg(LOCKUP["width"], LOCKUP["height"], "nokap", defs, body, css)


def icon_svg(theme: str | None = None, tile: bool = False, rx: float = 56) -> str:
    """The simplified mark for small sizes. With no theme, it follows the system's color scheme;
    with `tile`, it sits on a rounded square of the theme's paper."""
    t = THEMES[theme or "light"]
    defs, body = mark_parts(t, "nk-", detail=False)
    css = ""
    if theme is None:
        d = THEMES["dark"]
        css = "@media (prefers-color-scheme: dark) {" + "".join(
            f' [fill="{t[k]}"] {{ fill: {d[k]}; }}' for k in ("cap", "red", "deep")
        ) + " }\n"
    if tile:
        body = [f'<rect x="0" y="0" width="256" height="256" rx="{num(rx)}" fill="{t["paper"]}"/>',
                f'<g transform="translate(128 128) scale(0.84) translate(-136 -130)">{"".join(body)}</g>']
    out = _svg(256, 256, "nokap", defs, body)
    if css:
        out = out.replace("<defs>", f"<style>{css}</style>\n<defs>", 1)
    return out


def social_card() -> str:
    """The 1280×640 preview shown where links to nokap are shared."""
    t = THEMES["dark"]
    lockup = lockup_svg("dark").split("\n", 1)[1]  # (Its <svg> tag goes, to be sized here)
    lockup = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{pw}" style="display:block">'.format(
        w=LOCKUP["width"], h=LOCKUP["height"], pw=760
    ) + lockup
    chips = "".join(f"<span>{f}</span>" for f in ("PNG", "JPEG", "WebP", "PDF"))
    return f"""<!doctype html><meta charset="utf-8">
<style>
  html, body {{ margin: 0; }}
  #card {{ width: 1280px; height: 640px; box-sizing: border-box; padding: 84px 110px; position: relative; overflow: hidden;
    background: radial-gradient(900px 520px at 78% 18%, #2a0d14 0%, transparent 60%), {t["paper"]};
    font-family: -apple-system, "Segoe UI", Roboto, Helvetica, Arial, sans-serif; color: #c9d1d9; }}
  #card::before {{ content: ""; position: absolute; inset: 0;
    background-image: radial-gradient(circle, rgba(255,255,255,0.09) 1.2px, transparent 1.4px); background-size: 28px 28px;
    mask-image: linear-gradient(to bottom, transparent, #000 40%, #000 70%, transparent); }}
  .frame {{ position: relative; display: inline-block; padding: 20px 34px 14px 16px; margin-left: -16px; border: 2px solid rgba(255, 48, 72, 0.55); }}
  .frame i {{ position: absolute; width: 18px; height: 18px; border: 3px solid #ff3048; }}
  .frame i:nth-child(1) {{ left: -6px; top: -6px; border-right: 0; border-bottom: 0; }}
  .frame i:nth-child(2) {{ right: -6px; top: -6px; border-left: 0; border-bottom: 0; }}
  .frame i:nth-child(3) {{ left: -6px; bottom: -6px; border-right: 0; border-top: 0; }}
  .frame i:nth-child(4) {{ right: -6px; bottom: -6px; border-left: 0; border-top: 0; }}
  .frame b {{ position: absolute; right: 0; top: -32px; font: 600 15px ui-monospace, Menlo, monospace; color: #ff8a96; }}
  p {{ position: relative; margin: 34px 0 0; font-size: 40px; line-height: 1.25; color: #f3efe8; font-weight: 600; letter-spacing: -0.01em; }}
  p em {{ display: block; font-style: normal; color: #ff3048; }}
  .chips {{ position: relative; display: flex; gap: 14px; margin-top: 40px; }}
  .chips span {{ font: 600 20px ui-monospace, Menlo, monospace; padding: 8px 16px; border-radius: 10px;
    border: 1.5px solid rgba(243, 239, 232, 0.22); color: #f3efe8; }}
  .url {{ position: absolute; right: 110px; bottom: 64px; font: 500 22px ui-monospace, Menlo, monospace; color: #8b949e; }}
</style>
<div id="card">
  <div class="frame"><i></i><i></i><i></i><i></i><b>810 × 260</b>{lockup}</div>
  <p>Screenshots and PDFs of any web page, from Python. <em>No cap.</em></p>
  <div class="chips">{chips}<span>CLI</span><span>MCP</span></div>
  <div class="url">posit-dev.github.io/nokap</div>
</div>"""


def geometry() -> dict:
    """What the homepage needs to throw sparks from the gash as it opens."""
    return {
        "viewBox": 256,
        "start": [round(v, 2) for v in S0],
        "end": [round(v, 2) for v in S1],
        "along": [round(v, 4) for v in U],
        "across": [round(v, 4) for v in N],
        "spine": [[*map(lambda v: round(v, 2), gash_point(i / 24)), round(gash_width(i / 24), 2)] for i in range(25)],
        "spray": [{"from": [round(v, 2) for v in p.origin], "to": [round(v, 2) for v in p.at], "kind": p.kind} for p in particles()],
    }


# ── PNGs, by nokap ─────────────────────────────────────────────────────────────────────────────


def _page(svg: str, width: float, height: float, bg: str) -> str:
    svg = svg.replace("<svg ", f'<svg style="display:block;width:{num(width)}px;height:{num(height)}px" ', 1)
    return (
        f'<!doctype html><meta charset="utf-8"><style>html,body{{margin:0;background:{bg}}}'
        f"#s{{width:{num(width)}px;height:{num(height)}px}}</style><div id=\"s\">{svg}</div>"
    )


def rasterize(renderer, svg: str, width: int, height: int, files: list[tuple[Path, int, int]], opaque: str | None = None):
    """Render an SVG with nokap and save it at each (file, width, height).

    Each picture is captured large, once over white and once over black: where a pixel is
    covered, the two agree; where it's clear, they're 255 apart. That gives back its alpha
    (and its color, which is the capture over black divided by it). The big picture is then
    downsampled in premultiplied form, so edges stay clean at every size.
    """
    import numpy as np
    from PIL import Image

    zoom = max(1, min(4, 4096 / max(width, height)))
    shots = {}
    for bg in ([opaque] if opaque else ["#ffffff", "#000000"]):
        tmp = OUT / f".tmp-{bg[1:]}.png"
        renderer.from_html(_page(svg, width, height, bg), tmp, selector="#s", zoom=zoom, delay=0.05)
        shots[bg] = np.asarray(Image.open(tmp).convert("RGB"), dtype=np.float64)
        tmp.unlink()
    if opaque:
        rgb, alpha = shots[opaque], np.full(shots[opaque].shape[:2], 255.0)
        premult = rgb
    else:
        w, b = shots["#ffffff"], shots["#000000"]
        alpha = np.clip(255 - (w - b).mean(axis=2), 0, 255)
        premult = b  # (Over black, the color is already multiplied by its alpha)

    def resample(channel, size):
        return np.asarray(Image.fromarray(channel.astype(np.float32), mode="F").resize(size, Image.Resampling.LANCZOS))

    for file, fw, fh in files:
        a = np.clip(resample(alpha, (fw, fh)), 0, 255)
        safe = np.where(a > 0, a, 1)
        rgb = np.stack([np.clip(resample(premult[..., i], (fw, fh)) * 255 / safe, 0, 255) for i in range(3)], axis=2)
        img = np.dstack([rgb, a]).round().astype(np.uint8)
        im = Image.fromarray(img, "RGBA")
        if opaque:
            im = im.convert("RGB")
        file.parent.mkdir(parents=True, exist_ok=True)
        im.save(file, optimize=True)


def main() -> None:
    import nokap
    from PIL import Image

    OUT.mkdir(parents=True, exist_ok=True)
    png = OUT / "png"
    svgs = {}
    for theme in THEMES:
        sfx = "" if theme == "light" else "-dark"
        svgs[f"nokap-mark{sfx}.svg"] = mark_svg(theme)
        svgs[f"nokap-mark-animated{sfx}.svg"] = mark_svg(theme, animated=True)
        svgs[f"nokap-logo{sfx}.svg"] = lockup_svg(theme)
        svgs[f"nokap-logo-animated{sfx}.svg"] = lockup_svg(theme, animated=True)
        svgs[f"nokap-icon{sfx}.svg"] = icon_svg(theme)
    svgs["nokap-icon-auto.svg"] = icon_svg()
    svgs["favicon.svg"] = icon_svg()
    for name, text in svgs.items():
        (OUT / name).write_text(text)
    (OUT / "geometry.json").write_text(json.dumps(geometry(), indent=1) + "\n")

    with nokap.Renderer() as r:
        for theme in THEMES:
            sfx = "" if theme == "light" else "-dark"
            rasterize(r, mark_svg(theme), 256, 256, [(png / f"nokap-mark{sfx}-{n}.png", n, n) for n in (64, 128, 256, 512, 1024)])
            rasterize(r, icon_svg(theme), 256, 256, [(png / f"nokap-icon{sfx}-{n}.png", n, n) for n in (16, 32, 48, 64)])
            w, h = LOCKUP["width"], LOCKUP["height"]
            rasterize(r, lockup_svg(theme), w, h, [(png / f"nokap-logo{sfx}-{n}.png", round(w * n / h), n) for n in (64, 128, 256, 512)])
        # The favicon set: a dark tile reads on light and dark tabs alike
        tile = icon_svg("dark", tile=True)
        rasterize(r, tile, 256, 256, [(OUT / "favicon-512.png", 512, 512), (OUT / "favicon-32x32.png", 32, 32), (OUT / "favicon-16x16.png", 16, 16)])
        rasterize(r, icon_svg("dark", tile=True, rx=0), 256, 256, [(OUT / "apple-touch-icon.png", 180, 180)], opaque=THEMES["dark"]["paper"])
        r.from_html(social_card(), OUT / "social-card.png", selector="#card", delay=0.1)
    Image.open(OUT / "favicon-512.png").save(OUT / "favicon.ico", sizes=[(16, 16), (32, 32), (48, 48)])


if __name__ == "__main__":
    main()
