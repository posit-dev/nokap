<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/posit-dev/nokap/main/assets/readme/hero.dark.svg">
    <img src="https://raw.githubusercontent.com/posit-dev/nokap/main/assets/readme/hero.light.svg" width="100%" alt="The nokap logo, a battered ball cap with a red slash torn through it, cut in with a shower of sparks while capture frames lock onto selectors like #chart and #cars table around it. Below: 'Screenshots and PDFs of any web page, from Python. No cap.', the features webshot(), from_html(), selector=, zoom=, PNG · JPEG · WebP · PDF, CLI and MCP, and pip install nokap.">
  </picture>
</p>

<p align="center">
<a href="https://pypi.org/project/nokap/"><img src="https://img.shields.io/pypi/v/nokap?logo=python&logoColor=white&color=orange" alt="PyPI"></a>
<a href="https://pypi.org/project/nokap/"><img src="https://img.shields.io/pypi/pyversions/nokap.svg" alt="Python versions"></a>
<a href="https://pypistats.org/packages/nokap"><img src="https://img.shields.io/pypi/dm/nokap" alt="Downloads"></a>
<a href="https://choosealicense.com/licenses/mit/"><img src="https://img.shields.io/badge/License-MIT-blue.svg" alt="MIT License"></a>
<a href="https://github.com/posit-dev/nokap/actions/workflows/ci.yml"><img src="https://github.com/posit-dev/nokap/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI"></a>
</p>

<p align="center">
  <a href="https://posit-dev.github.io/nokap/"><strong>Documentation</strong></a> ·
  <a href="https://posit-dev.github.io/nokap/user-guide/get-started.html">User Guide</a> ·
  <a href="https://posit-dev.github.io/nokap/reference/">API Reference</a> ·
  <a href="https://posit-dev.github.io/nokap/user-guide/cli.html">CLI</a> ·
  <a href="https://posit-dev.github.io/nokap/user-guide/ai-agent-integration.html">MCP Server</a>
</p>

**nokap** takes screenshots and PDFs of web pages (or of local HTML, or an HTML string) with the headless Chrome you already have. It talks to Chrome directly over the [Chrome DevTools Protocol](https://chromedevtools.github.io/devtools-protocol/), so there's no Selenium, no Playwright and no driver binary to keep in step with your browser. Its only runtime dependencies are `websockets` and `click`.

Point it at a page and you get the page. Give it a CSS selector and you get just that element, cropped to its box, at any zoom, or as a tight-fit vector PDF. It's what [Great Tables](https://github.com/posit-dev/great-tables)' `GT.gtsave()` uses to turn a table into an image or a PDF.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/posit-dev/nokap/main/assets/readme/capture.dark.svg">
    <img src="https://raw.githubusercontent.com/posit-dev/nokap/main/assets/readme/capture.light.svg" width="100%" alt="A browser window showing a report page with KPI cards, a line chart and a table of cars. A red capture frame locks onto each in turn as its selector lights up (.kpis, then #chart, then #cars table), the rest of the page dims, and the element alone appears on a transparent stage as kpis.png, chart.png or cars.png with its real size at zoom=2 (for #chart, 1,840 × 625 px, 62.7 KB, 115 ms), above the nokap.webshot() call that took it.">
  </picture>
</p>

## Installation

```bash
pip install nokap
```

**nokap** uses the Chrome or Chromium already on your system and will hunt it down pretty quickly. If you don't have one, or you're running inside a sandbox where full Chrome can't start (such as a coding agent's sandbox on macOS), install Chrome's standalone headless build:

```bash
nokap install-chrome
```

This downloads `chrome-headless-shell` from [Chrome for Testing](https://googlechromelabs.github.io/chrome-for-testing/) into nokap's cache, and nokap uses it from then on. Nothing is downloaded unless you run this command. Check your setup with `nokap doctor`.

## Quick Start

```python
import nokap

# Screenshot a URL
nokap.webshot("https://example.com", "example.png")

# Save as PDF (the extension decides the format)
nokap.webshot("https://example.com", "example.pdf")

# Just one element, at twice the pixels, with a little room around it
nokap.webshot("report.html", "chart.png", selector="#chart", zoom=2, expand=8)

# Wait for content that JavaScript draws after the page loads
nokap.webshot("dashboard.html", "chart.png", selector="#chart", wait_for="#chart svg")

# From an HTML string (great for table libraries)
nokap.from_html("<h1>Hello, world!</h1>", "hello.png")

# A batch of captures from one browser, kept warm
with nokap.Renderer() as renderer:
    for page in ["q1.html", "q2.html", "q3.html"]:
        renderer.webshot(page, page.replace(".html", ".png"), selector="table")

# The bytes, without writing a file
shot = nokap.capture("https://example.com", selector="h1", format="webp")
print(shot.width, shot.height, shot.mime_type)
```

The same captures work from the shell, with no Python to write:

```bash
nokap webshot https://example.com hero.png -s "h1" -z 2
nokap webshot report.html report.pdf --landscape --print-background
nokap webshot https://example.com top.jpg --cliprect 0,0,800,400 --quality 80
nokap webshot https://example.com app.png --wait-until networkidle --strict
nokap webshot https://example.com dark.png --dark --background transparent
cat report.html | nokap from-html - - > report.png
nokap --json webshot https://example.com hero.png
nokap batch manifest.json -o shots/
nokap doctor
```

With `--json`, each command prints a JSON object (or JSON Lines for `batch`) for a program or an agent to read.

And an AI agent can take them itself: `pip install nokap[mcp]` adds an [MCP server](https://posit-dev.github.io/nokap/user-guide/ai-agent-integration.html) with `screenshot_url`, `screenshot_html`, `generate_pdf` and `doctor` tools. The capture tools return the image itself, sized for a vision model, and keep one browser running between captures.

## API

### `nokap.webshot()`

Take a screenshot or PDF of a web page.

```python
nokap.webshot(
    url,                # URL or local file path
    file="webshot.png", # Output path (.png, .jpg, .webp, .pdf)
    *,
    vwidth=992,         # Viewport width (px)
    vheight=744,        # Viewport height (px)
    selector=None,      # CSS selector (or a list of them) to capture
    cliprect=None,      # Clip rectangle (x, y, width, height)
    expand=0,           # Padding around selector (px)
    wait_for=None,      # Wait until this selector matches a visible element
    wait_until="load",  # "load", "domcontentloaded" or "networkidle"
    wait_js=None,       # Wait until this JavaScript expression is truthy
    timeout=30,         # Seconds for loading and all the waits together
    delay=0.2,          # Then wait this much longer (seconds)
    zoom=1,             # Scale factor (2 = retina)
    quality=None,       # JPEG/WebP only: quality (0-100)
    useragent=None,     # Custom User-Agent string
    color_scheme="light",  # Or "dark", for prefers-color-scheme
    reduced_motion=False,  # Match prefers-reduced-motion: reduce
    media=None,         # "screen" or "print" (a PDF uses print by default)
    background=None,    # Default background color, or "transparent"
    block_network=False,  # Block every request but data: and blob: URLs
    allow_urls=None,    # Or allow only these glob patterns (hosts or URLs)
    renderer=None,      # Use an existing Renderer
    strict=False,       # Raise CaptureProblemError if the capture looks wrong
    page_size="letter", # PDF only: paper size
    margins=0.5,        # PDF only: margins (inches)
    landscape=False,    # PDF only: orientation
    print_background=False,  # PDF only: print CSS backgrounds
)
```

### `nokap.from_html()`

Render an HTML string to an image or PDF. Designed for integration with table/report libraries.

```python
nokap.from_html(
    html,               # HTML content
    file="webshot.png", # Output path
    *,
    selector="html",    # CSS selector to capture
    encoding="utf-8",   # How to encode the HTML for the browser
    base_url=".",       # Where relative paths resolve (None for nowhere)
    renderer=None,      # Use an existing Renderer
    **kwargs,           # All webshot() options
)
```

The HTML goes straight to the browser, with no temporary file, and its relative paths resolve against `base_url`: a directory (the current one by default), or an http or https URL for a site's paths.

### `nokap.capture()`

Take the same screenshot or PDF and get it back as a `Capture`, without having to write a file. It takes a `url` or `html=`, and all the `webshot()` options.

```python
shot = nokap.capture(
    url=None,           # URL or local file path...
    *,
    html=None,          # ...or an HTML string (give exactly one)
    file=None,          # Also write the output here (optional)
    format=None,        # "png", "jpeg", "webp" or "pdf" (default: from file, else PNG)
    **options,          # All webshot() options
)

shot.data               # The encoded bytes
shot.format, shot.mime_type
shot.width, shot.height # Pixels, or points for a PDF
shot.url, shot.path     # What was loaded (None for HTML) and where it was written
shot.timing             # Seconds for launch, navigate, wait and capture
shot.diagnostics        # Problems noticed, such as script errors (see below)
shot.save("out.png")    # Write it later
shot.data_url()         # "data:image/png;base64,...", for an LLM message
shot.to_dict()          # JSON-ready metadata (data=True adds the base64)
```

`webshot()` and `from_html()` are built on it and still return the path they wrote.

### Waiting and diagnostics

By default nokap captures once the page's load event has fired, its web fonts are in and the final frame is drawn, plus `delay`. For content that appears later, say what to wait for rather than guessing at a delay: `wait_for="#chart svg"` waits for a selector to match a visible element, `wait_js="window.chartReady"` for an expression to be truthy (a Promise is awaited), and `wait_until="networkidle"` for half a second without network requests. One `timeout` covers loading and all the waits, and if it runs out, `PageLoadTimeout` names the condition that didn't hold.

While it captures, nokap watches for problems: uncaught JavaScript errors, console warnings and errors, requests that failed, web fonts that didn't load, an element with no size, and an image that's blank. Each is a `Diagnostic` in `Capture.diagnostics` (with a `kind`, a `severity`, a `message` and often a `hint`), and is logged as a warning on the `nokap` logger, so `webshot()` callers hear about them too. With `strict=True` (`--strict` in the CLI), a problem of severity `"error"` raises `CaptureProblemError` and no file is written:

```python
try:
    nokap.webshot("report.html", "report.png", wait_for="table", strict=True)
except nokap.CaptureProblemError as e:
    print(e)              # The capture has 1 problem: - Uncaught TypeError: ...
    e.diagnostics         # Every problem, warnings included
    e.capture.data        # The image, to look at
```

### `nokap.Renderer()`

Own a browser and its CDP connection explicitly. Construction starts Chrome and connects immediately:

```python
with nokap.Renderer(extra_args=["--lang=de"]) as renderer:
    renderer.webshot("https://example.com", "example.png")
    nokap.from_html("<h1>Hello</h1>", "hello.png", renderer=renderer)
    print(renderer.browser.transport)
```

The constructor is `Renderer(path=None, *, headless=True, extra_args=None, timeout=20, transport=None, cdp_url=None)`. Its `webshot()`, `from_html()` and `capture()` methods accept the same capture options as the module functions. `renderer.browser` exposes the underlying `Chrome`, including its `pid` and `transport`.

To use a browser that is already running, perhaps in another container, pass its browser-level CDP address as `cdp_url` (the `webSocketDebuggerUrl` from `/json/version`). nokap then launches nothing, gives each capture a fresh browser context, and only disconnects on close. The remote browser can't see your files, so capture URLs it can reach, or HTML strings with their resources embedded or a `base_url` it can reach.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/posit-dev/nokap/main/assets/readme/race.dark.svg">
    <img src="https://raw.githubusercontent.com/posit-dev/nokap/main/assets/readme/race.light.svg" width="100%" alt="A race of twelve captures of the same page, in real time. A warm nokap.Renderer() starts Chrome once (316 ms) and then takes each shot in about 150 ms, finishing in 2.1 s; nokap.webshot() with a fresh browser for each takes 6.7 s (555 ms each); and chrome --screenshot takes 5.4 s (449 ms each).">
  </picture>
</p>

Reuse one renderer for a batch. Use separate instances for independent tasks or browser settings. Each browser gets its own temporary profile by default. Passing `renderer=` to a module function borrows the instance; the caller remains responsible for closing it.

Leaving the `with` block closes the browser and connection. You can also call `renderer.close()` explicitly; repeated calls are safe. Closing is final: captures on a closed renderer or one whose browser has exited raise an error. Construct a new renderer to continue.

### `nokap.close()`

Close the shared default renderer used by module calls without `renderer=`. Explicitly constructed renderers are unaffected. The next convenience call creates a new default renderer; it also replaces a default whose browser has exited. Cleanup runs automatically at process exit.

```python
nokap.close()
```

### `nokap.install_chrome()`

Download `chrome-headless-shell` into nokap's cache and return its path. Same as `nokap install-chrome` on the command line.

```python
nokap.install_chrome(
    version="stable",   # Channel (stable/beta/dev/canary), milestone ("156"), or exact version
    *,
    force=False,        # Reinstall even if already present
)
```

## How It Works

nokap communicates directly with Chrome over the [Chrome DevTools Protocol](https://chromedevtools.github.io/devtools-protocol/), using pipes by default on macOS and Linux and WebSockets on Windows. No browser driver binaries, no heavyweight automation frameworks.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/posit-dev/nokap/main/assets/readme/pipe.dark.svg">
    <img src="https://raw.githubusercontent.com/posit-dev/nokap/main/assets/readme/pipe.light.svg" width="100%" alt="One webshot(selector='#chart') on a warm renderer, played back 25 times slower. Messages cross between nokap and Chrome on two pipes, commands on fd 3 and replies and events on fd 4, each as long as it is big, while a log fills in: Target.createTarget, Target.attachedToTarget, Emulation.setDeviceMetricsOverride, Page.navigate, Page.frameNavigated, Page.loadEventFired, Runtime.evaluate and its reply, Page.captureScreenshot and its 36,336-byte reply, and Target.closeTarget. The chart arrives as chart.png (920 × 313 px, 27.2 KB). In all: 138 ms, 11 commands, 16 events, 42.7 KB over the pipe.">
  </picture>
</p>

The architecture:

1. **Launch**: Finds and starts headless Chrome with pipes or a debugging port
2. **Connect**: Opens the connection to Chrome's CDP endpoint
3. **Capture**: Creates a tab, navigates, waits for the page (and any `wait_for` or `wait_js`), then calls `Page.captureScreenshot` or `Page.printToPDF`, noting any problems along the way
4. **Cleanup**: Closes the tab; Chrome stays running for reuse until its renderer is closed or the process exits

## Features

| Feature | Details |
|---------|---------|
| **Image formats** | PNG, JPEG, WebP (with a quality setting for JPEG and WebP) |
| **In-memory output** | `capture()` returns the bytes, size and timing, with or without a file |
| **PDF generation** | Configurable page size, margins, orientation |
| **CSS selectors** | Capture specific elements (or union of multiple) |
| **Wait conditions** | Wait for a selector, a JavaScript expression or an idle network |
| **Diagnostics** | Script errors, failed requests, missing fonts and blank images, with `strict=True` to fail on them |
| **Zoom/scale** | Produce retina-quality (2×, 3×) images |
| **Size limits** | `max_size` and `max_pixels` have Chrome draw a big capture smaller, so it stays sharp |
| **Expand/padding** | Add whitespace around captured elements |
| **Local HTML** | Render HTML strings or local `.html` files, with relative paths resolved against a `base_url` |
| **Emulation** | Dark or light color scheme, reduced motion, print or screen styles, and a transparent or colored background |
| **Untrusted pages** | `block_network=True` or `allow_urls=[...]` limit what a page loads; the MCP server also limits local files to the client's roots and blocks cloud metadata addresses |
| **CLI for scripts** | JSON output with `--json`, HTML from stdin and images to stdout |
| **MCP server** | Capture tools return the image itself, model-sized, with the diagnostics, from a browser kept warm between calls |
| **Remote browsers** | `Renderer(cdp_url=...)` captures in a browser that's already running, perhaps in another container |
| **Viewport control** | Set width/height for responsive layouts |
| **Custom User-Agent** | Override the browser UA string |
| **Auto-cleanup** | Chrome process managed via `atexit` |
| **Jupyter-safe** | Works in notebooks (no event loop conflicts) |
| **Sandbox-friendly** | Runs in macOS agent sandboxes with `chrome-headless-shell` |

## Browser Discovery

nokap uses the first browser it finds, in this order:

1. `CHROME_PATH`
2. `chrome-headless-shell` installed by `nokap install-chrome`
3. `chrome-headless-shell` on `PATH`
4. Chrome, Chromium, or another Chromium-based browser (such as Edge) in its standard install location

## Configuration

| Environment Variable | Purpose |
|---------------------|---------|
| `CHROME_PATH` | Override Chrome binary location |
| `NOKAP_TRANSPORT` | Override CDP transport: `pipe` (default on macOS/Linux) or `websocket` (default on Windows) |
| `NOKAP_CHROME_ARGS` | Extra Chrome command-line flags for every launch (shell-style quoting) |
| `NOKAP_CACHE_DIR` | Where `nokap install-chrome` stores browsers |

To use WebSockets explicitly on macOS or Linux:

```bash
NOKAP_TRANSPORT=websocket python render.py
```

In pipe mode, nokap starts Chrome with `--remote-debugging-pipe`. CDP commands and responses use inherited file descriptors, so nokap does not open a listening TCP port or connect to one. This also applies to libraries that call nokap, including Great Tables' `GT.gtsave()`. Both transports use a separate temporary profile for each browser unless `--user-data-dir` is supplied explicitly.

The sandbox must still allow the selected browser to start and write temporary files. For MCP Console on macOS, install `chrome-headless-shell` with `nokap install-chrome` outside the sandbox. nokap uses pipes automatically and selects `--single-process` if the required macOS user-directory lookups fail with an I/O error. It also retries with `--single-process` when Chrome reports a Mach service registration denial. See the [MCP Console example](https://posit-dev.github.io/nokap/user-guide/ai-agent-integration.html#mcp-console) for returning a Great Tables table as an MCP image without changing sandbox permissions.

Configuration is read once when a renderer is constructed. Later environment changes do not reconfigure that instance. Construct another renderer for different settings, or call `nokap.close()` to reset the shared default. For `Renderer` and `Chrome`, explicit `transport=` overrides `NOKAP_TRANSPORT`; `extra_args=` are appended after `NOKAP_CHROME_ARGS`.

`Chrome.port` and `Chrome.ws_url` require WebSocket transport. Use `Renderer(transport="websocket")` and access them through `renderer.browser`, or construct `Chrome(transport="websocket")` directly. Pipe transport requires POSIX and is not supported on Windows.

## Requirements

- Python ≥ 3.10
- Chrome or Chromium installed on the system, or `chrome-headless-shell` installed with `nokap install-chrome`

## License

MIT
