---
name: nokap-web-capture
description: >
  Capture screenshots from live web pages using nokap. Use when writing code
  that screenshots URLs, configures viewports, handles page load timing, or
  captures specific page elements from remote sites.
license: MIT
compatibility: Requires Python >=3.10, Chrome/Chromium, and network access for remote URLs.
---

# nokap: Web Page Capture

Capture screenshots and PDFs from live web pages (HTTP/HTTPS URLs) or local
HTML files served via `file://`.

## Basic Capture

```python
import nokap

# Screenshot a web page
nokap.webshot("https://example.com", "page.png")

# JPEG output (determined by extension)
nokap.webshot("https://example.com", "page.jpg")

# WebP output
nokap.webshot("https://example.com", "page.webp")
```

## Viewport Configuration

Control the browser viewport to simulate different devices or layouts:

```python
# Desktop (default: 992×744)
nokap.webshot("https://example.com", "desktop.png")

# Mobile viewport
nokap.webshot("https://example.com", "mobile.png", vwidth=375, vheight=812)

# Tablet viewport
nokap.webshot("https://example.com", "tablet.png", vwidth=768, vheight=1024)

# Wide viewport for dashboards
nokap.webshot("https://example.com", "wide.png", vwidth=1920, vheight=1080)
```

## High-Resolution Captures

Use `zoom` to produce Retina/HiDPI screenshots:

```python
# 2x resolution (double pixel density)
nokap.webshot("https://example.com", "retina.png", zoom=2)

# 3x for very sharp icons/logos
nokap.webshot("https://example.com", "logo.png", selector=".logo", zoom=3)
```

The output image dimensions are multiplied by the zoom factor (e.g., a 992px
viewport at zoom=2 produces a 1984px-wide image).

## Element Selection

Target specific page elements with CSS selectors:

```python
# Capture just the header
nokap.webshot("https://example.com", "header.png", selector="header")

# Capture a specific element by ID
nokap.webshot("https://example.com", "chart.png", selector="#main-chart")

# Capture by class
nokap.webshot("https://example.com", "nav.png", selector=".navbar")

# Add padding around the element
nokap.webshot("https://example.com", "card.png", selector=".card", expand=20)

# Asymmetric padding: (top, right, bottom, left)
nokap.webshot(
    "https://example.com", "hero.png",
    selector=".hero",
    expand=(10, 20, 10, 20),
)
```

## Page Load Timing

Control when the capture happens. nokap waits for the page to load, then for `wait_for` and `wait_js`, then for fonts and two animation frames, then `delay` seconds. `timeout` (default 30) covers loading and the waits:

```python
# Default: the load event, then 0.2s
nokap.webshot("https://example.com", "page.png")

# Wait for content that JavaScript adds (SPAs, charts)
nokap.webshot("https://example.com", "dashboard.png", wait_for="#chart svg")

# Wait for a flag the page sets, or a Promise to resolve
nokap.webshot("https://example.com", "report.png", wait_js="window.reportReady === true")

# Wait until there are no requests for 500 ms (fetched data, lazy loading)
nokap.webshot("https://example.com", "lazy.png", wait_until="networkidle", timeout=60)

# A fixed pause for animations; zero for static pages
nokap.webshot("https://example.com", "animated.png", delay=2.0)
nokap.webshot("https://example.com", "static.png", delay=0)
```

If a wait doesn't hold within `timeout`, `PageLoadTimeout` is raised and its message (and `.condition`) says which one. Problems that don't stop the capture, like JavaScript errors, failed requests or a blank image, are in `capture().diagnostics` and logged on the `nokap` logger; `strict=True` raises `CaptureProblemError` for the serious ones.

## Custom User-Agent

Spoof the browser identity for responsive sites or bot detection:

```python
# Mobile User-Agent for responsive content
nokap.webshot(
    "https://example.com", "mobile.png",
    vwidth=375, vheight=812,
    useragent="Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) ...",
)
```

## Explicit Clip Rectangles

Capture an exact pixel region (alternative to selectors):

```python
# Capture a 400×300 region starting at (100, 50)
nokap.webshot(
    "https://example.com", "region.png",
    cliprect=(100, 50, 400, 300),
)
```

Note: `cliprect` and `selector` are mutually exclusive.

## Batch Captures

For multiple captures, the browser stays alive between calls:

```python
import nokap

urls = [
    "https://example.com/page1",
    "https://example.com/page2",
    "https://example.com/page3",
]

for i, url in enumerate(urls):
    nokap.webshot(url, f"page_{i}.png")

# Clean up when done
nokap.close()
```

## Local File Capture

Local HTML files work the same way and nokap auto-converts paths to `file://`:

```python
# Path string
nokap.webshot("report.html", "report.png")

# pathlib.Path
from pathlib import Path
nokap.webshot(Path("output/chart.html"), "chart.png")
```

## CLI Usage

```bash
# Basic screenshot
nokap webshot https://example.com page.png

# With options
nokap webshot https://example.com hero.png -s "h1" -z 2 -e 10

# Mobile viewport
nokap webshot https://example.com mobile.png --vwidth 375 --vheight 812

# Wait for an SPA to render, and fail on JS errors or a blank image
nokap webshot https://example.com app.png --wait-for "#app main" --strict

# A fixed region, as a smaller JPEG
nokap webshot https://example.com top.jpg --cliprect 0,0,800,400 --quality 80
```

## Gotchas

1. The `delay` parameter counts from the end of the waits, not from navigation start. For JavaScript that runs after `load`, prefer `wait_for` or `wait_js` to a longer delay.
2. Selectors must match exactly one element. If the selector matches nothing, or an element with no size, `SelectorError` is raised. If the element appears later, add `wait_for=` with the same selector.
3. `zoom` multiplies the pixel dimensions so a 992×744 viewport at zoom=2 produces a 1984×1488 image file.
4. Wide elements (e.g., tables) are auto-detected. nokap temporarily widens the viewport to capture the full natural width without horizontal clipping.
5. For pages behind authentication, nokap cannot handle login flows. Pre-authenticate or use a session cookie via a custom user-agent workaround.

## Resources

- [Full documentation](https://posit-dev.github.io/nokap/)
- [Screenshots guide](https://posit-dev.github.io/nokap/user-guide/screenshots.html)
- [Selectors guide](https://posit-dev.github.io/nokap/user-guide/selectors-and-clipping.html)
