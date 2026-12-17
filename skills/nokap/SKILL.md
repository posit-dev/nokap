---
name: nokap
description: >
  Capture screenshots and PDFs from web pages using headless Chrome via CDP.
  Use when writing Python code that captures, screenshots, or renders web
  pages, local HTML files, or raw HTML strings to images or PDFs.
license: MIT
compatibility: Requires Python >=3.10 and Chrome/Chromium installed on the system.
---

# nokap

Capture screenshots and PDFs from web pages using headless Chrome via CDP.

## Installation

```bash
pip install nokap
```

Chrome or Chromium must be installed separately. nokap auto-discovers the
browser binary, or you can set `CHROME_PATH`.

## Decision Table

| Need | Use |
|------|-----|
| Screenshot a URL | `nokap.webshot(url, "out.png")` |
| Screenshot a local HTML file | `nokap.webshot("page.html", "out.png")` |
| Screenshot raw HTML string | `nokap.from_html(html_str, "out.png")` |
| Capture specific element | `nokap.webshot(url, "out.png", selector="table")` |
| High-resolution capture (2x) | `nokap.webshot(url, "out.png", zoom=2)` |
| Add padding around element | `nokap.webshot(url, "out.png", selector="h1", expand=10)` |
| Full-page PDF | `nokap.webshot(url, "out.pdf")` |
| Element-bounded PDF | `nokap.webshot(url, "out.pdf", selector="table")` |
| Capture from HTML to PDF | `nokap.from_html(html_str, "out.pdf", selector="table")` |
| Bytes without writing a file | `nokap.capture(url, format="png")` or `nokap.capture(html=html_str)` |
| A Great Tables table as a file | `table.gtsave("out.png")` (or `.pdf`), which uses nokap |
| A Great Tables table as bytes (e.g., for a vision model) | `table.as_image(max_size=1568)` (Great Tables newer than 1.3.0), a `Capture` with `alt_text` |
| Dark mode or print styles | `nokap.webshot(url, "out.png", color_scheme="dark")` or `media="print"` |
| Transparent background | `nokap.from_html(html_str, "out.png", background="transparent")` |
| HTML with relative paths | `nokap.from_html(html_str, "out.png", base_url="site/")` |
| Own a browser for a task | `with nokap.Renderer() as renderer:` |
| Clean up shared default renderer | `nokap.close()` |
| CLI screenshot | `nokap webshot URL file.png` |
| CLI from HTML file | `nokap from-html file.html out.png` |
| CLI region as JPEG | `nokap webshot URL out.jpg --cliprect 0,0,800,400 --quality 80` |
| CLI with pipes | `cat page.html \| nokap from-html - - > out.png` |
| CLI result as JSON | `nokap --json webshot URL out.png` |
| HTML you don't trust | `nokap.from_html(html_str, "out.png", block_network=True)` |
| Check Chrome availability | `nokap doctor` or `nokap info` |

## Core API

### `webshot(url, file, *, ...)`

Main capture function. Output format determined by file extension (`.png`,
`.jpg`, `.webp`, `.pdf`).

Key parameters:

- `url`: URL or local file path (auto-converted to `file://`)
- `file`: Output path (default: `"webshot.png"`)
- `selector`: CSS selector to crop to element's bounding box
- `cliprect`: Explicit `(x, y, width, height)` clip rectangle
- `expand`: Padding around selector (int for all sides, or 4-tuple)
- `zoom`: Scale factor for raster images (>1 = higher resolution)
- `max_size` / `max_pixels`: Largest edge / area of the image in pixels; Chrome draws a bigger one smaller, keeping text sharp (about 1568 suits a vision model)
- `wait_for`: Wait until this CSS selector matches a visible element
- `wait_until`: `"load"` (default), `"domcontentloaded"` or `"networkidle"` (500 ms without requests)
- `wait_js`: Wait until this JavaScript expression is truthy (a Promise is awaited)
- `timeout`: Seconds for loading plus all the waits (default: 30); raises `PageLoadTimeout` naming the condition
- `delay`: Seconds to wait after the page loads and the waits are done (default: 0.2)
- `strict`: Raise `CaptureProblemError` (and write nothing) if the capture has a problem of severity `"error"`
- `vwidth` / `vheight`: Viewport dimensions (default: 992×744)
- `quality`: JPEG/WebP quality, 0 to 100
- `useragent`: Custom User-Agent string
- `color_scheme`: `"light"` or `"dark"`, for `prefers-color-scheme` (default: light, whatever the system's is)
- `reduced_motion`: Match `prefers-reduced-motion: reduce`
- `media`: `"screen"` or `"print"`, the CSS media type (a PDF uses print styles unless this is `"screen"`)
- `background`: A CSS color for the page's default background, or `"transparent"` (PNG, WebP); the page's own background still wins
- `block_network`: Fail every request the page makes (network or local files) except `data:` and `blob:` URLs; the page itself still loads
- `allow_urls`: Glob patterns for what may load (everything else is blocked): a host (`"example.com"`, `"*.example.com"`, `"localhost:8000"`) or, with `://`, a whole URL
- `renderer`: Borrow an existing `Renderer` without closing it

Returns the absolute path of the file it wrote.

### `from_html(html, file, *, selector="html", encoding="utf-8", base_url=".", **kwargs)`

Render an HTML string to image or PDF, without writing it to a file. Accepts
all `webshot()` keyword arguments. Relative paths in the HTML resolve against
`base_url`: a directory (default: the current one), or an http or https URL.
`None` resolves nothing.

### `capture(url=None, *, html=None, file=None, format=None, ...)`

Takes the same options as `webshot()`, from a URL or (with `html=`) an HTML string, and returns a `Capture` instead of a path. Writes a file only if `file` is given. `format` defaults to the extension of `file`, else PNG.

A `Capture` has `data` (bytes), `format`, `mime_type`, `width` and `height` (pixels, or points for a PDF), `url` (None for HTML), `path`, `timing` (seconds for `launch`, `navigate`, `wait`, `capture`), and `diagnostics`. Its methods are `save(file)`, `base64()`, `data_url()` and `to_dict(data=False)`.

### `Renderer(path=None, *, headless=True, extra_args=None, timeout=20, transport=None, cdp_url=None)`

Starts Chrome and connects immediately. Reuse its `webshot()`, `from_html()` and `capture()` methods, or pass it as `renderer=` to module functions. `renderer.browser` exposes the underlying `Chrome`. Browser environment settings are read at construction; use separate instances for independent tasks or settings.

With `cdp_url` (a browser-level `ws://` or `wss://` address, the `webSocketDebuggerUrl` from `/json/version`), it borrows a running browser instead: no launch options, no `renderer.browser`, and closing only disconnects. Each capture gets a fresh browser context. The remote browser can't see local files, so `webshot()` needs an HTTP, HTTPS or data URL, and relative paths in `from_html()` HTML load only with an http or https `base_url` (otherwise they show up in `diagnostics`).

Use a context manager or call `renderer.close()` to close its browser and connection. Closing is repeat-safe and final. A closed renderer or one whose browser has exited raises on capture; construct a new renderer to continue.

### `close()`

Close the shared default renderer used by module calls without `renderer=`. Explicit instances are unaffected. Called automatically at process exit.

## Gotchas

1. The module name is `nokap`, not `no-kap` or `no_kap`.
2. `selector` and `cliprect` are mutually exclusive: never pass both.
3. For content drawn by JavaScript after `load` (charts, fetched data), use `wait_for=` or `wait_js=` instead of a long `delay`. Raise `timeout` for slow pages, not `delay`.
4. `zoom` only affects raster images (PNG/JPEG/WebP), not PDF output. PDFs are vector and always sharp.
5. `from_html()` defaults to `selector="html"` (the document element), while `webshot()` defaults to `selector=None` (the whole page). Both include content below the fold; only `selector=None` includes content that overflows sideways.
6. Module calls without `renderer=` create a shared default on first use, and replace it after it is closed or its browser exits. Explicit renderers do not restart their browser.
7. Local file paths are auto-converted to `file://` URLs: no manual conversion needed.
8. `expand` uses CSS pixel units and applies padding around the selector bounding box.
9. For wide elements (tables), nokap auto-detects intrinsic width and widens the viewport to avoid clipping.
10. Chrome must be installed separately: nokap does not bundle a browser.
11. Set `CHROME_PATH` environment variable if Chrome is not in a standard location.
12. For CLI output a program can read, pass `--json` (before or after the command). Each command prints one JSON object with `"schema": 1` and a `"status"`; an error is `{"status": "error", "error": {"type", "message", "hint"}}` with a non-zero exit. `batch --json` prints one line per job, then a summary line.
13. `block_network` and `allow_urls` limit what the page loads, its frames included, but not WebSockets or shared workers' requests, and they don't stop its scripts running. A blocked request is a `"blocked"` diagnostic; a blocked page raises `BlockedError`. The MCP server always limits local files (pages and outputs) to the client's roots, or its working directory, and blocks cloud metadata addresses; `nokap-mcp --allow-files PATH --allow-url GLOB --block-network` changes that.
14. In the CLI, an output of `-` writes the image to stdout (`--format` picks the type, default PNG), and `from-html -` reads HTML from stdin. Relative paths resolve against the HTML file's directory, or the current directory for stdin; `--base-url` overrides either.

## Diagnostics

Every capture records problems that don't stop it but may spoil it, as `Diagnostic(kind, severity, message, hint, url, line)` in `Capture.diagnostics` (and `to_dict()`). Kinds: `"exception"` (uncaught JS error), `"request"` (failed request or 4xx/5xx), `"blank"` (every pixel is the page background), `"selector"` (zero-size element with `expand`), `"console"` (warn/error/assert), `"font"` (web font didn't load), `"blocked"` (stopped by `block_network`, `allow_urls` or the MCP server's limits), `"limit"` (more than 50). Exceptions, failed requests for the page or its own resources, blank images and zero-size elements are `"error"`; the rest are `"warning"`. Each is also logged at WARNING on the `nokap` logger, and the CLI prints them as `Warning:` lines on stderr.

## Error Handling

All nokap errors inherit from `NokapError`:

```python
import nokap

try:
    nokap.webshot("https://example.com", "out.png", selector="#missing")
except nokap.SelectorError:
    print("Element not found")
except nokap.PageLoadTimeout as e:
    print(f"Timed out waiting for {e.condition}")
except nokap.CaptureProblemError as e:  # Only with strict=True
    print(e.diagnostics)
except nokap.BlockedError as e:  # The page itself isn't allowed
    print(e.target, e.reason)
except nokap.ChromeNotFoundError:
    print("Install Chrome first")
except nokap.NokapError as e:
    print(f"Capture failed: {e}")
```

## Resources

- [Full documentation](https://posit-dev.github.io/nokap/)
- [llms.txt](https://posit-dev.github.io/nokap/llms.txt): API overview for LLMs
- [llms-full.txt](https://posit-dev.github.io/nokap/llms-full.txt): Complete reference
- [Source code](https://github.com/posit-dev/nokap)
