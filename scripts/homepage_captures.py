#!/usr/bin/env python3
"""Makes everything the homepage shows, with nokap, and writes it to `assets/homepage/captures/`.

The homepage doesn't fake its demos. A small report page is built here (KPI cards, a chart and a
Great Tables table) and nokap captures it every way the homepage's Capture Lab can show: by
selector (and by a union of them), with and without `expand=`, at several zooms, and as PDFs.
Along with those files, `data.json` records:

- the element boxes nokap measured on the page, and the size of every capture it made;
- the page sizes of a full-page PDF and of an element-bounded one;
- the CDP messages a single capture sends and receives over Chrome's pipe;
- timings: one Renderer reused, a new Renderer per capture, and `chrome --headless
  --screenshot` per capture; and
- what `nokap doctor`, `nokap batch` and `nokap --json webshot` print, and the MCP server's
  tools, with one call's JSON and the image it returns.

The docs build only reads these files (it doesn't run Chrome). Run this again after changing
anything nokap does (it needs Chrome, Great Tables and Pillow, and Poppler's `pdftoppm` to draw the
PDFs' first pages):

    python scripts/homepage_captures.py
"""

from __future__ import annotations

import asyncio
import base64
import html
import json
import math
import os
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from PIL import Image

import nokap
from nokap._pipe import SyncPipeCDP

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "assets" / "homepage" / "captures"
VIEWPORT = (992, 744)
HOME = str(Path.home())


def tidy(text: str) -> str:
    """Output as it'd look on anyone's machine (no home directory, no temp paths)."""
    text = text.replace(HOME, "~")
    text = re.sub(r"/(?:private/)?(?:var/folders|tmp)/[^\s'\"]*/(nk-[\w-]+)", r"./\1", text)
    return text.rstrip() + "\n"


# ── The demo page ──────────────────────────────────────────────────────────────────────────────


def _chart_svg() -> str:
    """A weekly chart of two made-up series, drawn by hand so the page needs nothing else."""
    w, h, pad_l, pad_b, pad_t = 860, 250, 44, 28, 14
    weeks = 26
    a = [3.1 + 1.4 * (i / weeks) + 0.32 * math.sin(i * 0.7) + 0.18 * math.sin(i * 1.9) for i in range(weeks)]
    b = [2.0 + 0.9 * (i / weeks) + 0.25 * math.sin(i * 0.55 + 1) for i in range(weeks)]
    top = 5.0

    def xy(i: int, v: float) -> tuple[float, float]:
        return (pad_l + (w - pad_l - 8) * i / (weeks - 1), pad_t + (h - pad_t - pad_b) * (1 - v / top))

    def line(vals: list[float]) -> str:
        return "M" + " L".join(f"{x:.1f},{y:.1f}" for x, y in (xy(i, v) for i, v in enumerate(vals)))

    base = h - pad_b
    grid = "".join(
        f'<line x1="{pad_l}" x2="{w - 8}" y1="{xy(0, v)[1]:.1f}" y2="{xy(0, v)[1]:.1f}" class="grid"/>'
        f'<text x="{pad_l - 10}" y="{xy(0, v)[1] + 4:.1f}" class="tick" text-anchor="end">{v:.0f}k</text>'
        for v in range(0, 6)
    )
    months = "".join(
        f'<text x="{xy(i, 0)[0]:.1f}" y="{h - 6}" class="tick" text-anchor="middle">{m}</text>'
        for i, m in ((0, "Jul"), (4, "Aug"), (9, "Sep"), (13, "Oct"), (17, "Nov"), (22, "Dec"))
    )
    area = line(a) + f" L{xy(weeks - 1, 0)[0]:.1f},{base} L{xy(0, 0)[0]:.1f},{base}Z"
    lx, ly = xy(weeks - 1, a[-1])
    return (
        f'<svg viewBox="0 0 {w} {h}" width="{w}" height="{h}" role="img" aria-label="Weekly active users">'
        '<defs><linearGradient id="fill" x1="0" x2="0" y1="0" y2="1">'
        '<stop offset="0" stop-color="#4f46e5" stop-opacity="0.28"/><stop offset="1" stop-color="#4f46e5" stop-opacity="0"/>'
        "</linearGradient></defs>"
        f"{grid}{months}"
        f'<path d="{area}" fill="url(#fill)"/>'
        f'<path d="{line(b)}" class="series-b"/>'
        f'<path d="{line(a)}" class="series-a"/>'
        f'<circle cx="{lx:.1f}" cy="{ly:.1f}" r="5" fill="#4f46e5" stroke="#fff" stroke-width="2.5"/>'
        "</svg>"
    )


def _cars_table():
    from great_tables import GT, loc, style
    from great_tables.data import gtcars

    cars = (
        gtcars[["mfr", "model", "year", "hp", "mpg_h", "msrp"]]
        .sort_values("hp", ascending=False)
        .head(6)
        .reset_index(drop=True)
    )
    return (
        GT(cars, id="cars")
        .tab_header(title="The six most powerful cars", subtitle="From Great Tables' gtcars dataset")
        .cols_label(mfr="Make", model="Model", year="Year", hp="Horsepower", mpg_h="Highway MPG", msrp="MSRP")
        .fmt_integer(columns=["year"], use_seps=False)
        .fmt_integer(columns=["hp"])
        .fmt_currency(columns="msrp", decimals=0)
        .data_color(columns="hp", palette=["#eef2ff", "#6366f1"])
        .tab_style(style=style.text(weight="bold"), locations=loc.body(columns="model"))
        .tab_source_note("Prices are the 2017 MSRP in US dollars.")
        .opt_table_font(stack="system-ui")
    )


def _wide_table():
    from great_tables import GT
    from great_tables.data import gtcars

    cols = ["mfr", "model", "year", "trim", "bdy_style", "hp", "hp_rpm", "trq", "trq_rpm", "mpg_c", "mpg_h", "drivetrain", "trsmn", "ctry_origin", "msrp"]
    cars = gtcars[cols].head(8)
    return (
        GT(cars, id="wide")
        .tab_header(title="All the columns at once", subtitle="Fifteen of them, wider than the 992-pixel viewport")
        .fmt_currency(columns="msrp", decimals=0)
        .fmt_integer(columns=["year"], use_seps=False)
        .fmt_integer(columns=["hp", "hp_rpm", "trq", "trq_rpm", "mpg_c", "mpg_h"])
        .opt_table_font(stack="system-ui")
        .opt_stylize(style=2, color="gray")
    )


REPORT_CSS = """
* { box-sizing: border-box; }
body { margin: 0; background: #f5f6fa; font-family: system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; color: #1e2235; }
main { max-width: 920px; margin: 0 auto; padding: 34px 0 40px; }
.masthead { display: flex; align-items: center; gap: 14px; margin-bottom: 26px; }
.masthead .dot { width: 38px; height: 38px; border-radius: 11px; background: linear-gradient(135deg, #6366f1, #06b6d4); box-shadow: 0 6px 18px rgba(79, 70, 229, 0.35); }
.masthead h1 { margin: 0; font-size: 25px; letter-spacing: -0.02em; }
.masthead p { margin: 2px 0 0; color: #6b7088; font-size: 14px; }
.masthead .pill { margin-left: auto; font-size: 13px; font-weight: 600; color: #4338ca; background: #e0e7ff; padding: 6px 12px; border-radius: 99px; }
.kpis { display: grid; grid-template-columns: repeat(3, 1fr); gap: 16px; margin-bottom: 20px; }
.kpi { background: #fff; border-radius: 16px; padding: 18px 20px 16px; box-shadow: 0 1px 2px rgba(20, 24, 60, 0.06), 0 8px 24px rgba(20, 24, 60, 0.06); }
.kpi .label { font-size: 13px; color: #6b7088; font-weight: 600; text-transform: uppercase; letter-spacing: 0.06em; }
.kpi .value { font-size: 32px; font-weight: 750; letter-spacing: -0.03em; margin: 6px 0 4px; }
.kpi .delta { font-size: 13.5px; font-weight: 650; color: #059669; }
.kpi .delta.down { color: #dc2626; }
.kpi svg { display: block; margin-top: 10px; }
#chart { margin: 0 0 20px; background: #fff; border-radius: 16px; padding: 18px 22px 14px; box-shadow: 0 1px 2px rgba(20, 24, 60, 0.06), 0 8px 24px rgba(20, 24, 60, 0.06); }
#chart figcaption { display: flex; align-items: baseline; gap: 14px; font-weight: 700; font-size: 16px; margin-bottom: 8px; }
#chart figcaption span { font-weight: 500; font-size: 13px; color: #6b7088; }
#chart figcaption i { display: inline-block; width: 10px; height: 10px; border-radius: 3px; margin-right: 5px; vertical-align: -1px; }
#chart svg { display: block; width: 100%; height: auto; }
#chart .grid { stroke: #eceef5; }
#chart .tick { font-size: 11px; fill: #8a8fa6; }
#chart .series-a { fill: none; stroke: #4f46e5; stroke-width: 3; stroke-linejoin: round; }
#chart .series-b { fill: none; stroke: #06b6d4; stroke-width: 2.5; stroke-dasharray: 6 5; stroke-linejoin: round; }
.table-card { background: #fff; border-radius: 16px; padding: 10px 14px 6px; box-shadow: 0 1px 2px rgba(20, 24, 60, 0.06), 0 8px 24px rgba(20, 24, 60, 0.06); }
footer { margin-top: 22px; font-size: 12.5px; color: #8a8fa6; text-align: center; }
"""


def _spark(points: list[float], color: str) -> str:
    w, h = 240, 34
    lo, hi = min(points), max(points)
    pts = " ".join(f"{w * i / (len(points) - 1):.1f},{h - 3 - (h - 6) * (v - lo) / (hi - lo):.1f}" for i, v in enumerate(points))
    return f'<svg width="{w}" height="{h}" viewBox="0 0 {w} {h}"><polyline points="{pts}" fill="none" stroke="{color}" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"/></svg>'


def report_html() -> str:
    kpis = [
        ("Revenue", "$4.21M", "▲ 12.4% vs Q2", "", [3, 3.2, 3.1, 3.5, 3.6, 3.5, 3.9, 4.0, 4.2], "#4f46e5"),
        ("Active users", "38,410", "▲ 6.1% vs Q2", "", [30, 31, 33, 32, 34, 35, 35, 37, 38.4], "#06b6d4"),
        ("Churn", "2.1%", "▼ 0.4 pts vs Q2", " down", [2.8, 2.7, 2.7, 2.5, 2.4, 2.4, 2.3, 2.2, 2.1], "#f43f5e"),
    ]
    cards = "".join(
        f'<div class="kpi"><div class="label">{label}</div><div class="value">{value}</div>'
        f'<div class="delta{cls}">{delta}</div>{_spark(pts, color)}</div>'
        for label, value, delta, cls, pts, color in kpis
    )
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Q3 field report</title><style>{REPORT_CSS}</style></head>
<body><main>
<header class="masthead"><div class="dot"></div><div><h1>Q3 field report</h1><p>Acme Analytics · weekly numbers, July to December</p></div><span class="pill">Updated Monday</span></header>
<section class="kpis">{cards}</section>
<figure id="chart"><figcaption>Weekly active users <span><i style="background:#4f46e5"></i>Web <i style="background:#06b6d4;margin-left:10px"></i>Mobile</span></figcaption>{_chart_svg()}</figure>
<div class="table-card">{_cars_table().as_raw_html()}</div>
<footer>A demo page for the nokap homepage, made by scripts/homepage_captures.py</footer>
</main></body></html>
"""


def wide_html() -> str:
    return (
        '<!doctype html><html><head><meta charset="utf-8"><style>body{margin:0;background:#fff;font-family:system-ui,sans-serif}</style></head>'
        f"<body>{_wide_table().as_raw_html()}</body></html>"
    )


# ── Measuring ──────────────────────────────────────────────────────────────────────────────────


def image_info(path: Path) -> dict[str, Any]:
    with Image.open(path) as im:
        w, h = im.size
    return {"w": w, "h": h, "bytes": path.stat().st_size}


def pdf_info(path: Path) -> dict[str, Any]:
    """How many pages a PDF has, the size of its first (in points) and its size on disk."""
    data = path.read_bytes()
    pages = len(re.findall(rb"/Type\s*/Page(?![a-zA-Z])", data))
    x0, y0, x1, y1 = map(float, re.search(rb"/MediaBox\s*\[\s*([\d.\-]+)\s+([\d.\-]+)\s+([\d.\-]+)\s+([\d.\-]+)", data).groups())
    return {"file": path.name, "pages": pages, "size": [round(x1 - x0, 2), round(y1 - y0, 2)], "bytes": len(data)}


def pdf_thumb(path: Path, dpi: int = 144) -> str | None:
    """A WebP of a PDF's first page, as Poppler's `pdftoppm` draws it (if it's installed; the
    homepage keeps the last one otherwise)."""
    thumb = path.with_name(f"{path.stem}-pdf.webp")
    if shutil.which("pdftoppm") is None:
        return thumb.name if thumb.exists() else None
    with tempfile.TemporaryDirectory() as tmp:
        stem = Path(tmp) / "page"
        subprocess.run(["pdftoppm", "-png", "-r", str(dpi), "-singlefile", "-f", "1", str(path), str(stem)], check=True)
        with Image.open(stem.with_suffix(".png")) as im:
            im.save(thumb, "WEBP", quality=88)
    return thumb.name


def boxes(renderer: nokap.Renderer, url: str, selectors: list[str | list[str]]) -> dict[str, Any]:
    """The boxes nokap measures for each selector, and the page's full size."""
    session = nokap.Session(renderer._get_cdp(), *VIEWPORT)
    try:
        session.navigate(url)
        page = session.evaluate("[document.documentElement.scrollWidth, document.documentElement.scrollHeight]")
        out = {}
        for sel in selectors:
            b = session.get_elements_union_bounds(sel) if isinstance(sel, list) else session.get_element_bounds(sel)
            out[key(sel)] = [round(b.x, 1), round(b.y, 1), round(b.width, 1), round(b.height, 1)]
        return {"page": page, "boxes": out}
    finally:
        session.close()


def key(sel: str | list[str]) -> str:
    return ", ".join(sel) if isinstance(sel, list) else sel


def slug(sel: str | list[str]) -> str:
    return re.sub(r"[^a-z0-9]+", "-", key(sel).lower()).strip("-") or "page"


# ── The CDP log ────────────────────────────────────────────────────────────────────────────────


def _summary(value: Any, depth: int = 0) -> Any:
    """Params and results, shortened to what fits on a line."""
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if k == "data" and isinstance(v, str) and len(v) > 200:
                out[k] = f"<{len(v) * 3 // 4 / 1024:.1f} KB of base64 PNG>"
            elif k == "sessionId":
                continue
            else:
                out[k] = _summary(v, depth + 1)
        return out
    if isinstance(value, list):
        return [_summary(v, depth + 1) for v in value[:4]] + (["…"] if len(value) > 4 else [])
    if isinstance(value, str):
        value = value.replace(str(OUT.as_uri()), "file:///…").replace(str(OUT), "…")
        if value.startswith("file:///") and len(value) > 60:
            value = "file:///…/" + value.rsplit("/", 1)[-1]
        if len(value) > 90:
            value = value[:60] + "…" + value[-20:]
    return value


def cdp_log(url: str, selector: str) -> dict[str, Any]:
    """Every message one capture sends and receives over the pipe, with its time and size."""
    log: list[dict[str, Any]] = []
    with nokap.Renderer() as r:
        cdp = r._get_cdp()
        assert isinstance(cdp, SyncPipeCDP), "the pipe transport is the default on macOS and Linux"
        t0 = time.perf_counter()
        send, dispatch = cdp.send, cdp._dispatch

        def logged_send(method, params=None, session_id=None, timeout=None):
            entry = {"dir": "out", "id": cdp._cmd_id + 1, "method": method, "params": _summary(params or {}), "t": 0.0}
            entry["t"] = round((time.perf_counter() - t0) * 1000, 2)
            entry["bytes"] = len(json.dumps({"id": 0, "method": method, "params": params or {}, "sessionId": session_id or ""})) + 1
            log.append(entry)
            return send(method, params, session_id, timeout)

        def logged_dispatch(message):
            t = round((time.perf_counter() - t0) * 1000, 2)
            size = len(json.dumps(message)) + 1
            if "id" in message:
                result = message.get("result", {})
                log.append({"dir": "in", "id": message["id"], "result": _summary(result), "t": t, "bytes": size})
            else:
                log.append({"dir": "event", "method": message.get("method"), "params": _summary(message.get("params", {})), "t": t, "bytes": size})
            dispatch(message)

        cdp.send = logged_send
        cdp._dispatch = logged_dispatch
        out = OUT / "pipe-chart.png"
        r.webshot(url, out, selector=selector, delay=0)
        total = round((time.perf_counter() - t0) * 1000, 1)
    # (Match each reply to the command it answers)
    names = {e["id"]: e["method"] for e in log if e["dir"] == "out"}
    n = len(names)
    for e in log:
        if e["dir"] == "in":
            e["method"] = names.get(e["id"], "?")
    return {
        "selector": selector,
        "messages": log,
        "ms": total,
        "bytes": sum(e["bytes"] for e in log),
        "commands": n,
        "events": sum(e["dir"] == "event" for e in log),
        "capture": image_info(out),
    }


# ── Timing ─────────────────────────────────────────────────────────────────────────────────────


def bench(url: str, runs: int) -> dict[str, Any]:
    tmp = Path(tempfile.mkdtemp(prefix="nk-bench-"))
    chrome = nokap.find_chrome()
    out: dict[str, Any] = {"runs": runs, "chrome": Path(chrome).name}
    try:
        # One renderer for every capture: Chrome starts once
        times = []
        t = time.perf_counter()
        r = nokap.Renderer()
        startup = (time.perf_counter() - t) * 1000
        try:
            r.webshot(url, tmp / "warm.png", delay=0)  # (Chrome's first page is always slower)
            for i in range(runs):
                t = time.perf_counter()
                r.webshot(url, tmp / f"r{i}.png", delay=0)
                times.append((time.perf_counter() - t) * 1000)
        finally:
            r.close()
        out["renderer"] = {"median": round(statistics.median(times), 1), "times": [round(v, 1) for v in times], "startup": round(startup, 1)}

        # A new renderer (and Chrome) for each capture
        times = []
        for i in range(runs):
            t = time.perf_counter()
            with nokap.Renderer() as r:
                r.webshot(url, tmp / f"n{i}.png", delay=0)
            times.append((time.perf_counter() - t) * 1000)
        out["fresh"] = {"median": round(statistics.median(times), 1), "times": [round(v, 1) for v in times]}

        # Chrome's own command line, once per capture
        times = []
        for i in range(runs):
            profile = tmp / f"profile-{i}"
            cmd = [chrome, "--headless", "--disable-gpu", "--hide-scrollbars", f"--user-data-dir={profile}",
                   "--no-first-run", "--no-default-browser-check", f"--window-size={VIEWPORT[0]},{VIEWPORT[1]}",
                   f"--screenshot={tmp / f'c{i}.png'}", url]
            t = time.perf_counter()
            subprocess.run(cmd, check=True, capture_output=True, timeout=60)
            times.append((time.perf_counter() - t) * 1000)
        out["chrome_cli"] = {"median": round(statistics.median(times), 1), "times": [round(v, 1) for v in times]}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return out


# ── The command line and the MCP server ────────────────────────────────────────────────────────


def nokap_cli(*args: str, cwd: Path | None = None) -> str:
    exe = Path(sys.executable).with_name("nokap")
    result = subprocess.run([str(exe), *args], capture_output=True, text=True, cwd=cwd, timeout=120)
    text = result.stdout + result.stderr
    if cwd is not None:
        for d in sorted({str(cwd), str(cwd.resolve())}, key=len, reverse=True):
            text = text.replace(d + os.sep, "")
    return tidy(text)


def mcp_info() -> dict[str, Any]:
    from nokap import mcp
    from nokap._policy import Policy

    tools = asyncio.run(mcp.list_tools())
    prompts = asyncio.run(mcp.list_prompts())
    resources = asyncio.run(mcp.list_resources())
    tmp = Path(tempfile.mkdtemp(prefix="nk-mcp-"))
    try:
        call = {"html": "<h1 style='font:700 48px system-ui;margin:24px'>Hello from an agent</h1>", "file": str(tmp / "hello.png"), "selector": "h1", "zoom": 2}
        # The result's JSON, then the image the model sees
        text, image = mcp._handle_screenshot_html(call, Policy())
        reply = json.loads(text.text)
        reply["path"] = "hello.png"
        reply["timing"] = {step: round(seconds, 3) for step, seconds in reply["timing"].items()}
        (OUT / "mcp-hello.png").write_bytes(base64.b64decode(image.data))
    finally:
        mcp._close_renderer()
        shutil.rmtree(tmp, ignore_errors=True)
    return {
        "tools": [{"name": t.name, "description": t.description.strip().split("\n\n")[0], "params": list((t.inputSchema or {}).get("properties", {}))} for t in tools],
        "prompts": [p.name for p in prompts],
        "resources": [str(r.uri) for r in resources],
        "call": {"tool": "screenshot_html", "arguments": {**call, "file": "hello.png"}, "reply": reply},
        "image": {"file": "mcp-hello.png", "mime_type": image.mimeType, **image_info(OUT / "mcp-hello.png")},
    }


def tests_collected() -> int:
    result = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q"], capture_output=True, text=True, cwd=ROOT)
    m = re.search(r"(\d+) tests? collected", result.stdout)
    return int(m.group(1)) if m else 0


# ── Everything ─────────────────────────────────────────────────────────────────────────────────

SELECTORS: list[str | list[str]] = [".kpis", ".kpi:nth-child(2)", "#chart", "#cars table", [".kpis", "#chart"]]


def main() -> None:
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True)
    report = OUT / "report.html"
    report.write_text(report_html())
    wide = OUT / "wide.html"
    wide.write_text(wide_html())
    url = report.as_uri()
    from importlib.metadata import version

    data: dict[str, Any] = {"viewport": list(VIEWPORT), "nokap": version("nokap")}

    with nokap.Renderer() as r:
        data["chrome"] = r._get_cdp().send("Browser.getVersion")["product"]
        data["transport"] = r.browser.transport
        data.update(boxes(r, url, SELECTORS))

        # The whole page, to show the boxes on
        r.webshot(url, OUT / "page.webp", selector="html", zoom=2)
        data["page_shot"] = {"file": "page.webp", **image_info(OUT / "page.webp")}

        # Every selector, with and without expand=, for the Capture Lab
        lab = {}
        for sel in SELECTORS:
            for expand in (0, 16):
                name = f"{slug(sel)}-e{expand}"
                shown = OUT / f"{name}.webp"
                r.webshot(url, shown, selector=sel, expand=expand, zoom=2)
                sizes = {}
                for zoom in (1, 2, 3):
                    tmp = OUT / f".{name}-z{zoom}.png"
                    t = time.perf_counter()
                    r.webshot(url, tmp, selector=sel, expand=expand, zoom=zoom, delay=0)
                    ms = (time.perf_counter() - t) * 1000
                    sizes[str(zoom)] = {**image_info(tmp), "ms": round(ms, 1)}
                    tmp.unlink()
                lab[f"{key(sel)}|{expand}"] = {"file": shown.name, "sizes": sizes}
        data["lab"] = lab

        # A pixel loupe: the same small square at zoom 1 and zoom 3
        x, y, w, h = data["boxes"][".kpi:nth-child(2)"]
        clip = (round(x + 16), round(y + 40), 120, 66)
        for zoom in (1, 3):
            r.webshot(url, OUT / f"loupe-z{zoom}.png", cliprect=clip, zoom=zoom)
        data["loupe"] = {"clip": list(clip), "z1": image_info(OUT / "loupe-z1.png"), "z3": image_info(OUT / "loupe-z3.png")}

        # PDFs: the full page on letter paper, and the table on a page cut to fit it
        r.webshot(url, OUT / "report.pdf", print_background=True)
        r.webshot(url, OUT / "cars.pdf", selector="#cars table", print_background=True)
        data["pdf"] = {
            "page": {**pdf_info(OUT / "report.pdf"), "thumb": pdf_thumb(OUT / "report.pdf")},
            "element": {**pdf_info(OUT / "cars.pdf"), "selector": "#cars table", "thumb": pdf_thumb(OUT / "cars.pdf")},
        }

        # A table wider than the viewport: as the page lays it out, and as nokap captures it
        r.webshot(wide, OUT / "wide-page.webp", selector="html", zoom=2)
        r.webshot(wide, OUT / "wide-table.webp", selector="#wide table", zoom=2)
        r.webshot(wide, OUT / ".wide.png", selector="#wide table")
        data["wide"] = {"page": image_info(OUT / "wide-page.webp"), "table": image_info(OUT / "wide-table.webp"), "png": image_info(OUT / ".wide.png")}
        (OUT / ".wide.png").unlink()

    # Great Tables saves through nokap
    tbl = _cars_table()
    t = time.perf_counter()
    tbl.gtsave(OUT / "gt-cars.png")
    gt_ms = (time.perf_counter() - t) * 1000
    tbl.gtsave(OUT / "gt-cars.pdf")
    data["gt"] = {"png": {**image_info(OUT / "gt-cars.png"), "ms": round(gt_ms, 1)}, "pdf": pdf_info(OUT / "gt-cars.pdf")}
    nokap.close()

    print("Logging one capture's CDP messages…")
    data["pipe"] = cdp_log(url, "#chart")
    print("Timing…")
    data["bench"] = bench(url, runs=12)

    print("Running the CLI…")
    work = Path(tempfile.mkdtemp(prefix="nk-cli-"))
    try:
        shutil.copy(report, work / "report.html")
        manifest = [
            {"url": "report.html", "file": "kpis.png", "selector": ".kpis", "zoom": 2},
            {"url": "report.html", "file": "chart.webp", "selector": "#chart"},
            {"url": "report.html", "file": "cars.pdf", "selector": "#cars table"},
            {"html": "<h1 style='font:700 40px system-ui'>Hello, batch</h1>", "file": "hello.png", "selector": "h1"},
        ]
        (work / "captures.json").write_text(json.dumps(manifest))
        t = time.perf_counter()
        batch = nokap_cli("batch", "captures.json", "-o", "out", cwd=work)
        batch_ms = (time.perf_counter() - t) * 1000
        t = time.perf_counter()
        shot = nokap_cli("webshot", "report.html", "chart.png", "--selector", "#chart", "--zoom", "2", cwd=work)
        shot_ms = (time.perf_counter() - t) * 1000
        # The same, as JSON for a script (the path is relative and the times rounded, to fit)
        shot_json = json.loads(nokap_cli("--json", "webshot", "report.html", "chart.png", "--selector", "#chart", "--zoom", "2", cwd=work))
        shot_json["url"] = "file:///…/report.html"
        shot_json["path"] = "chart.png"
        shot_json["timing"] = {step: round(seconds, 3) for step, seconds in shot_json["timing"].items()}
        data["cli"] = {
            "json": shot_json,
            "doctor": nokap_cli("doctor"),
            "info": nokap_cli("info"),
            "batch": batch,
            "batch_ms": round(batch_ms),
            "webshot": shot,
            "webshot_ms": round(shot_ms),
            "manifest": manifest,
        }
    finally:
        shutil.rmtree(work, ignore_errors=True)

    data["mcp"] = mcp_info()
    data["tests"] = tests_collected()
    data["made"] = time.strftime("%Y-%m-%d")
    (OUT / "data.json").write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n")
    total = sum(p.stat().st_size for p in OUT.iterdir())
    print(f"Wrote {len(list(OUT.iterdir()))} files ({total / 1024:.0f} KB) to {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    os.environ.setdefault("PYTHONUNBUFFERED", "1")
    main()
