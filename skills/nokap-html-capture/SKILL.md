---
name: nokap-html-capture
description: >
  Capture screenshots and PDFs from raw HTML strings or local HTML files using
  nokap. Use when rendering HTML output from packages like Great Tables, Plotly,
  or custom report generators to images or PDFs.
license: MIT
compatibility: Requires Python >=3.10 and Chrome/Chromium installed on the system.
---

# nokap: HTML Capture

Render raw HTML strings or local HTML files to images (PNG, JPEG, WebP) or PDFs.
This is the primary integration point for packages that generate HTML and need
to convert it to a visual format.

## `from_html()`: Core Function

```python
import nokap

html = "<h1>Hello World</h1><p>Rendered by nokap</p>"
nokap.from_html(html, "output.png")
```

Key differences from `webshot()`:

- Accepts an HTML string directly (no need to write a file manually)
- Defaults to `selector="html"` (the document element, content below the fold included)
- Sends the HTML straight to the browser, with no temp file, so any size works
- Resolves relative paths against `base_url` (default: the current directory)

## Capturing Generated HTML

### Great Tables Integration

Great Tables captures its tables with nokap itself, so use its methods rather than calling nokap on `as_raw_html()`. They select the table, pin a table in the `"auto"` theme mode to light (so the image doesn't follow the browser's color scheme), and leave out CSS that's shared across a page.

```python
import great_tables as gt

table = gt.GT(df).tab_header(title="Sales Report")

# A file: PNG, JPEG, WebP or PDF, chosen by the extension
table.gtsave("table.png", zoom=2, expand=10)
table.gtsave("table.pdf")

# In memory, for a web app, an email or a vision model (Great Tables newer than 1.3.0)
img = table.as_image(max_size=1568)
img.data, img.mime_type, img.width, img.height
img.data_url()  # for <img src=...>
img.alt_text    # the table in words, for alt=
```

`as_image()` returns a `TableImage`, which is a nokap `Capture` (`data`, `base64()`, `data_url()`, `save()`, `diagnostics`, `timing`) with `alt_text` added. It takes `format=` (`"png"`, `"jpeg"`, `"webp"`, `"pdf"`), `max_size=`, and `renderer=` (a `nokap.Renderer`) besides `gtsave()`'s `selector=`, `expand=`, `zoom=`, `delay=`, `vwidth=` and `vheight=`.

With a Great Tables that doesn't have `as_image()` yet (1.3.0 and earlier), or for a nokap option that Great Tables doesn't pass on (like `block_network=`), capture the HTML directly:

```python
import nokap

cap = nokap.capture(html=table.as_raw_html(), selector="table", expand=5, zoom=2)
```

### Plotly Integration

```python
import plotly.express as px
import nokap

fig = px.scatter(df, x="x", y="y", title="My Chart")
html = fig.to_html(include_plotlyjs="cdn")
nokap.from_html(html, "chart.png", selector=".plotly-graph-div", wait_for=".plotly-graph-div .main-svg")
```

### Custom HTML

```python
import nokap

html = """
<!DOCTYPE html>
<html>
<head>
  <style>
    .card { padding: 20px; border: 1px solid #ddd; border-radius: 8px; }
  </style>
</head>
<body>
  <div class="card">
    <h2>Status: Active</h2>
    <p>All systems operational.</p>
  </div>
</body>
</html>
"""
nokap.from_html(html, "card.png", selector=".card", expand=5)
```

## Selector Strategies for HTML Capture

| HTML Structure | Selector | Notes |
|----------------|----------|-------|
| Full document | `"html"` (default) | Captures everything |
| A single table | `"table"` | Element-bounded capture |
| Table by class | `"table.gt_table"` | Great Tables default class |
| Div by ID | `"#my-chart"` | Plotly containers, custom widgets |
| First match | `".card"` | Takes first matching element |
| Body content | `"body"` | Excludes html margins |

## Controlling Output Size

```python
# Natural width: nokap auto-detects wide elements (tables, charts)
# and expands the viewport to avoid clipping
nokap.from_html(wide_table_html, "table.png", selector="table")

# Force a specific viewport width
nokap.from_html(html, "narrow.png", vwidth=600)

# High-resolution output
nokap.from_html(html, "sharp.png", selector="table", zoom=2)

# Padding around element
nokap.from_html(html, "padded.png", selector=".widget", expand=15)

# Asymmetric padding: (top, right, bottom, left)
nokap.from_html(html, "padded.png", selector=".widget", expand=(5, 10, 5, 10))
```

## HTML to PDF

```python
# Element-bounded PDF (sized exactly to the element)
nokap.from_html(html, "table.pdf", selector="table")

# Full-page PDF with standard paper size
nokap.from_html(html, "report.pdf", selector="html", page_size="letter")

# Landscape PDF
nokap.from_html(html, "wide.pdf", selector="html", landscape=True)

# PDF with CSS backgrounds printed
nokap.from_html(html, "styled.pdf", selector="table", print_background=True)
```

## Encoding

```python
# Default UTF-8
nokap.from_html(html, "out.png")

# Explicit encoding for non-UTF-8 content
nokap.from_html(html, "out.png", encoding="latin-1")
```

The browser reads the HTML with this encoding, whatever its `<meta charset>` says.

## Relative Paths

Relative paths in the HTML (stylesheets, images, scripts) resolve against
`base_url`, which defaults to the current directory:

```python
# Files next to a template
nokap.from_html(html, "report.png", base_url="templates/")

# Paths relative to a site
nokap.from_html(html, "page.png", base_url="https://example.com/docs/")

# Resolve nothing
nokap.from_html(html, "page.png", base_url=None)
```

A directory, a file (its directory is used), a `file://` URL, or an http or
https URL all work. Scripts see the page at that address in `location.href`.
A path that doesn't load shows up in `Capture.diagnostics`, with a hint naming
where it looked.

## Dark Mode, Print Styles and Backgrounds

```python
# Match prefers-color-scheme: dark
nokap.from_html(html, "dark.png", color_scheme="dark")

# Screenshot with @media print styles
nokap.from_html(html, "print.png", media="print")

# Turn off animations written for prefers-reduced-motion
nokap.from_html(html, "still.png", reduced_motion=True)

# A transparent background around the content (PNG or WebP, not JPEG)
nokap.from_html(html, "logo.png", selector=".logo", background="transparent")
```

`background` only fills where the page has no background of its own. A PDF
uses print styles unless `media="screen"`.

## Batch HTML Capture

```python
import nokap

tables = [generate_table(data) for data in datasets]

for i, html in enumerate(tables):
    nokap.from_html(html, f"table_{i}.png", selector="table", zoom=2)

nokap.close()
```

## Capturing Local HTML Files

For existing HTML files on disk, use `webshot()` with a file path:

```python
import nokap

# String path
nokap.webshot("report.html", "report.png", selector="table")

# pathlib.Path
from pathlib import Path
nokap.webshot(Path("output/chart.html"), "chart.png")
```

To read a file and use `from_html()` instead (useful when you want to
modify the HTML first):

```python
from pathlib import Path
import nokap

html = Path("template.html").read_text()
html = html.replace("{{TITLE}}", "My Report")
nokap.from_html(html, "report.png")
```

## CLI for HTML Files

```bash
# Render a local HTML file
nokap from-html report.html report.png

# With selector and zoom
nokap from-html data.html table.png -s "table" -z 2

# With padding
nokap from-html gt_table.html table.png -s "table" -e 10

# To PDF
nokap from-html invoice.html invoice.pdf -s "table"

# HTML from stdin, image to stdout
generate_report | nokap from-html - - > report.png

# Dark mode, transparent background, result as JSON
nokap --json from-html card.html card.png --dark --background transparent

# Full-document PDF on A4 paper
nokap from-html invoice.html invoice.pdf --page-size a4 --print-background
```

`from-html` takes every `webshot` option, including `--cliprect`, `--quality` and `--margins`. Relative paths resolve against the HTML file's directory (the current directory for stdin); `--base-url` sets another directory or site.

## Gotchas

1. `from_html()` defaults to `selector="html"`, the document element, while `webshot()` defaults to `selector=None`, the whole page. Both include content below the fold; only `selector=None` includes content that overflows sideways.
2. Relative paths resolve against `base_url`, the current directory by default, not the directory of the script that made the HTML. Set `base_url=` to where the files are.
3. External CSS and scripts (CDN links) load before the capture. For content those scripts draw afterward, add `wait_for=` (a selector inside the drawn content) or `wait_js=`. A script error or a resource that failed to load shows up in `capture().diagnostics`, with line numbers counted in your HTML string.
4. nokap auto-detects wide elements (tables wider than viewport) and expands the viewport. You generally don't need to set `vwidth` manually for tables.
5. `zoom` does not affect PDF output. PDFs are vector format and always render at full resolution.
6. For HTML already in a file, `webshot()` with the file path resolves its relative paths against the file's directory, as `from_html(html, base_url=that_file)` does.
7. For HTML you didn't write, pass `block_network=True` (`--block-network` in the CLI): nothing loads but `data:` and `blob:` URLs, and each blocked request is a `"blocked"` diagnostic. `allow_urls=["cdn.example.com"]` lets the listed hosts through.

## Resources

- [Full documentation](https://posit-dev.github.io/nokap/)
- [Screenshots guide](https://posit-dev.github.io/nokap/user-guide/screenshots.html)
- [Quick start](https://posit-dev.github.io/nokap/user-guide/quick-start.html)
