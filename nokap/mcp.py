"""
The nokap MCP server. Run it with `nokap-mcp` or `python -m nokap.mcp`; it
talks to the client on stdin and stdout.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
from collections.abc import AsyncGenerator, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast
from urllib.parse import urlsplit
from urllib.request import url2pathname

import anyio
import anyio.to_thread

try:
    from mcp.server import Server
except ImportError as error:  # pragma: no cover
    raise ImportError(
        "The nokap MCP server needs the mcp package: pip install 'nokap[mcp]'"
    ) from error
from mcp.types import (
    BlobResourceContents,
    ClientCapabilities,
    Completion,
    CompletionArgument,
    EmbeddedResource,
    GetPromptResult,
    ImageContent,
    Prompt,
    PromptArgument,
    PromptMessage,
    PromptReference,
    Resource,
    ResourceTemplateReference,
    RootsCapability,
    TextContent,
    Tool,
)
from pydantic import AnyUrl

from nokap import _api
from nokap._api import Renderer
from nokap._capture import Capture
from nokap._errors import BlockedError, ConnectionError_
from nokap._policy import Policy
from nokap._types import PaperSize

# What a tool can return
_Content = TextContent | ImageContent | EmbeddedResource


@dataclass(frozen=True)
class _Settings:
    """What the server was started with, to limit what captures may load."""

    # Directories for local files, instead of the client's roots
    allow_files: tuple[Path, ...] | None = None
    allow_urls: tuple[str, ...] | None = None
    block_network: bool = False


_settings = _Settings()

# Seconds to wait for the client to list its roots
_ROOTS_TIMEOUT = 5

# The browser the tools capture with: started by the first capture, kept for
# the ones after, and replaced if it stops
_renderer: Renderer | None = None
_renderer_lock = threading.Lock()


def _get_renderer() -> Renderer:
    """The server's renderer, started if there isn't a running one."""
    global _renderer
    with _renderer_lock:
        if _renderer is not None and not _renderer.browser.is_alive():
            _renderer.close()
            _renderer = None
        if _renderer is None:
            renderer = Renderer()
            # Captures run side by side, so none should see another's cookies
            renderer._isolated = True  # pyright: ignore[reportPrivateUsage]
            _renderer = renderer
        return _renderer


def _discard_renderer(renderer: Renderer) -> None:
    """Close `renderer`, so the next capture starts another."""
    global _renderer
    with _renderer_lock:
        if _renderer is renderer:
            _renderer = None
    renderer.close()


def _close_renderer() -> None:
    """Close the server's renderer, if it has one."""
    global _renderer
    with _renderer_lock:
        renderer, _renderer = _renderer, None
    if renderer is not None:
        renderer.close()


@asynccontextmanager
async def _lifespan(_: Server[dict[str, Any], Any]) -> AsyncGenerator[dict[str, Any]]:
    """Close the server's browser when the server stops."""
    try:
        yield {}
    finally:
        # Close it even when the server is stopped by cancellation
        with anyio.CancelScope(shield=True):
            await anyio.to_thread.run_sync(_close_renderer)


server = Server("nokap", lifespan=_lifespan)
server.instructions = (
    "You are connected to the nokap MCP server for capturing screenshots and "
    "PDFs from web pages, local HTML files, or raw HTML strings using headless "
    "Chrome. Use `screenshot_url` for web pages and local files, "
    "`screenshot_html` for raw HTML strings, and `generate_pdf` for PDF output. "
    "Each returns the image for you to look at (scaled down to `max_size` if "
    "the capture is bigger), and a JSON summary with the saved file's path and "
    "full size, the time taken, and any problems noticed, such as script errors "
    "or failed requests. The browser stays running between captures, and each "
    "capture starts without cookies or storage. Local files (pages to load and "
    "files to write) must be inside the client's roots, or the server's "
    "working directory, and cloud metadata addresses are blocked; a blocked "
    "request is listed in the diagnostics. If a capture fails, `doctor` "
    "checks whether Chrome is available."
)


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------

# The waiting options, the same for each capture tool
_WAIT_PROPERTIES: dict[str, Any] = {
    "wait_for": {
        "type": "string",
        "description": (
            "CSS selector to wait for before capturing: it must match a visible "
            "element. Use it for content drawn by JavaScript, such as charts."
        ),
    },
    "wait_until": {
        "type": "string",
        "description": (
            "Page event to wait for: 'load' (default), 'domcontentloaded', or "
            "'networkidle' (the load event, then half a second without network "
            "requests)."
        ),
        "enum": ["load", "domcontentloaded", "networkidle"],
        "default": "load",
    },
    "wait_js": {
        "type": "string",
        "description": (
            "JavaScript expression to wait for until it's truthy, such as "
            "'window.chartReady === true'. A Promise is awaited."
        ),
    },
    "timeout": {
        "type": "number",
        "description": (
            "Seconds to wait for the page to load and for wait_for / wait_js. "
            "If they don't hold in time, the error names the one that didn't."
        ),
        "default": 30,
    },
}

# How the page is drawn, the same for each capture tool
_EMULATION_PROPERTIES: dict[str, Any] = {
    "color_scheme": {
        "type": "string",
        "description": (
            "The color scheme the page's prefers-color-scheme media queries "
            "see: 'light' or 'dark'. Defaults to light, whatever the "
            "system's is."
        ),
        "enum": ["light", "dark"],
        "default": "light",
    },
    "reduced_motion": {
        "type": "boolean",
        "description": (
            "Tell the page the user prefers reduced motion, which turns off "
            "animations on many sites."
        ),
        "default": False,
    },
    "media": {
        "type": "string",
        "description": (
            "CSS media type to draw with: 'screen' or 'print'. Defaults to "
            "screen for images and print for PDFs."
        ),
        "enum": ["screen", "print"],
    },
    "background": {
        "type": "string",
        "description": (
            "CSS color to draw where the page has no background of its own, "
            "instead of white. 'transparent' leaves those pixels transparent "
            "(PNG or WebP only)."
        ),
    },
}

# Where an output file may go, for its description
_WHERE = (
    "It must be inside the client's roots (or the server's working directory, "
    "if there are none), and a relative path is in the first of them."
)

# What the page may load, the same for each capture tool
_SAFETY_PROPERTIES: dict[str, Any] = {
    "block_network": {
        "type": "boolean",
        "description": (
            "Fail every request the page makes (to the network or to local "
            "files), except for data: and blob: URLs. The page itself loads. "
            "Use it for HTML you don't trust."
        ),
        "default": False,
    },
}

# The options passed on as they are, when given
_PASSED_ON = (*_WAIT_PROPERTIES, *_EMULATION_PROPERTIES, *_SAFETY_PROPERTIES)

_BASE_URL_PROPERTY: dict[str, Any] = {
    "base_url": {
        "type": "string",
        "description": (
            "Directory, file or http/https URL that relative paths in the HTML "
            "(to images, stylesheets or scripts) resolve against. Defaults to "
            "the client's first root (or the server's working directory). A "
            "local one must be inside the roots."
        ),
    }
}


def _passed_on(arguments: dict[str, Any]) -> dict[str, Any]:
    """The waiting and drawing options given to a tool."""
    return {name: arguments[name] for name in _PASSED_ON if name in arguments}


# The long edge of an image a vision model takes without scaling it down
_MAX_SIZE = 1568


def _max_size_property(shown: str) -> dict[str, Any]:
    """The `max_size` option, for a tool that returns `shown`."""
    return {
        "max_size": {
            "type": "integer",
            "description": (
                f"Largest width or height of {shown}, in pixels. A bigger one "
                "is drawn smaller for you, and the saved file keeps its full "
                "size. 0 for no limit."
            ),
            "default": _MAX_SIZE,
            "minimum": 0,
        }
    }


def _local(path: str, policy: Policy) -> str:
    """
    A local path given to a tool, where a relative one is in the client's
    first root (or the server's first directory).
    """
    path = os.path.expanduser(path)
    # An absolute path is kept, as is a trailing slash
    return os.path.join(policy.allow_files[0], path) if policy.allow_files else path


def _capture(
    arguments: dict[str, Any], policy: Policy, **options: Any
) -> tuple[Capture, Capture]:
    """
    Capture with the server's renderer, within `policy`, and make the image to
    return.
    """
    file = options["file"] = _local(options["file"], policy)
    for name in ("url", "base_url"):
        value = options.get(name)
        # A path, not a URL (a one-letter scheme is a Windows drive)
        if isinstance(value, str) and len(urlsplit(value).scheme) <= 1:
            options[name] = _local(value, policy)
    reason = policy.check_path(file)
    if reason is not None:
        raise BlockedError(str(Path(file).resolve()), reason, action="write")
    renderer = _get_renderer()
    try:
        result, image = _api._capture(  # pyright: ignore[reportPrivateUsage]
            renderer=renderer,
            inline=arguments.get("max_size", _MAX_SIZE),
            policy=policy,
            **options,
            **_passed_on(arguments),
        )
    except ConnectionError_:
        # The browser is gone, or unreachable; the next capture starts another
        _discard_renderer(renderer)
        raise
    assert image is not None
    return result, image


def _success(
    result: Capture, image: Capture, note: str | None = None, **details: Any
) -> list[_Content]:
    """The JSON summary of a capture, then the image to look at."""
    summary: dict[str, Any] = {"status": "success", **result.to_dict(), **details}
    summary["image"] = {
        "format": image.format,
        "width": image.width,
        "height": image.height,
    }
    notes = [note] if note else []
    scaled = (image.width, image.height) != (result.width, result.height)
    if scaled and result.format != "pdf":
        notes.append(
            f"The image shown is scaled down to {image.width}x{image.height}; "
            f"the file has the full {result.width}x{result.height}."
        )
    if image.format == "webp" and result.format != "webp":
        notes.append("The image shown is a WebP, as a PNG would be over 1 MB.")
    if notes:
        summary["note"] = " ".join(notes)
    return [
        TextContent(type="text", text=json.dumps(summary)),
        ImageContent(type="image", data=image.base64(), mimeType=image.mime_type),
    ]


def _failure(error: Exception) -> list[_Content]:
    return [
        TextContent(
            type="text", text=json.dumps({"status": "error", "error": str(error)})
        )
    ]


@server.list_tools()  # type: ignore[reportUntypedFunctionDecorator]
async def list_tools() -> list[Tool]:
    return [
        Tool(
            name="screenshot_url",
            description=(
                "Capture a screenshot of a web page or local HTML file, and "
                "save it to `file`. Returns a JSON summary (the file's path and "
                "full size, the time taken, and any problems noticed on the "
                "page), then the image to look at, scaled down to max_size if "
                "bigger. Supports targeting specific elements via CSS "
                "selectors, viewport configuration, and zoom for high-DPI output."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "url": {
                        "type": "string",
                        "description": (
                            "URL to capture. Can be an http/https URL or a local "
                            "file path (automatically converted to file:// URL)."
                        ),
                    },
                    "file": {
                        "type": "string",
                        "description": (
                            "Output file path. Format determined by extension: "
                            ".png, .jpg, .webp. Defaults to 'screenshot.png'. " + _WHERE
                        ),
                        "default": "screenshot.png",
                    },
                    "selector": {
                        "type": "string",
                        "description": (
                            "CSS selector to capture a specific element. The "
                            "screenshot is cropped to the element's bounding box."
                        ),
                    },
                    "vwidth": {
                        "type": "integer",
                        "description": "Viewport width in pixels.",
                        "default": 992,
                    },
                    "vheight": {
                        "type": "integer",
                        "description": "Viewport height in pixels.",
                        "default": 744,
                    },
                    "zoom": {
                        "type": "number",
                        "description": (
                            "Zoom/scale factor. Values > 1 produce higher "
                            "resolution images (e.g., 2 for Retina)."
                        ),
                        "default": 1,
                    },
                    "expand": {
                        "type": "integer",
                        "description": (
                            "Pixels to expand around the selector bounding box "
                            "(padding on all sides)."
                        ),
                        "default": 0,
                    },
                    "delay": {
                        "type": "number",
                        "description": (
                            "Seconds to wait after the page loads (and any "
                            "wait_for / wait_js) before capturing. For content "
                            "drawn by JavaScript, prefer wait_for or wait_js."
                        ),
                        "default": 0.2,
                    },
                    **_WAIT_PROPERTIES,
                    **_EMULATION_PROPERTIES,
                    **_SAFETY_PROPERTIES,
                    **_max_size_property("the image returned"),
                },
                "required": ["url"],
            },
        ),
        Tool(
            name="screenshot_html",
            description=(
                "Capture a screenshot from a raw HTML string. Renders the HTML "
                "in a headless browser and captures the result. Ideal for "
                "converting generated HTML (from Great Tables, Plotly, custom "
                "templates) to images. Saves the image to `file`, and returns "
                "a JSON summary (the file's path and full size, the time taken, "
                "and any problems noticed), then the image to look at, scaled "
                "down to max_size if bigger."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "html": {
                        "type": "string",
                        "description": "The HTML content to render and capture.",
                    },
                    "file": {
                        "type": "string",
                        "description": (
                            "Output file path. Format determined by extension: "
                            ".png, .jpg, .webp. Defaults to 'screenshot.png'. " + _WHERE
                        ),
                        "default": "screenshot.png",
                    },
                    "selector": {
                        "type": "string",
                        "description": (
                            "CSS selector to capture. Defaults to 'html' (full "
                            "document). Use 'table', '.class', or '#id' to "
                            "capture specific elements."
                        ),
                        "default": "html",
                    },
                    "vwidth": {
                        "type": "integer",
                        "description": "Viewport width in pixels.",
                        "default": 992,
                    },
                    "vheight": {
                        "type": "integer",
                        "description": "Viewport height in pixels.",
                        "default": 744,
                    },
                    "zoom": {
                        "type": "number",
                        "description": (
                            "Zoom/scale factor. Values > 1 produce higher "
                            "resolution images."
                        ),
                        "default": 1,
                    },
                    "expand": {
                        "type": "integer",
                        "description": (
                            "Pixels to expand around the selector bounding box."
                        ),
                        "default": 0,
                    },
                    "delay": {
                        "type": "number",
                        "description": (
                            "Seconds to wait after the page loads (and any "
                            "wait_for / wait_js) before capturing."
                        ),
                        "default": 0.2,
                    },
                    **_BASE_URL_PROPERTY,
                    **_WAIT_PROPERTIES,
                    **_EMULATION_PROPERTIES,
                    **_SAFETY_PROPERTIES,
                    **_max_size_property("the image returned"),
                },
                "required": ["html"],
            },
        ),
        Tool(
            name="generate_pdf",
            description=(
                "Generate a PDF from a URL, local file, or raw HTML string. "
                "Supports full-page PDFs with standard paper sizes and "
                "element-bounded PDFs sized exactly to a selected element. "
                "Element-bounded PDFs preserve selectable text. Saves the PDF "
                "to `file`, and returns a JSON summary, the PDF itself, and a "
                "preview image of its first page (or the element) to look at, "
                "drawn by Chrome with the page's print styles (or those of "
                "`media`)."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "source": {
                        "type": "string",
                        "description": (
                            "The content to convert to PDF. Can be: a URL "
                            "(http/https), a local file path, or raw HTML "
                            "string. The type is auto-detected."
                        ),
                    },
                    "file": {
                        "type": "string",
                        "description": "Output PDF file path. " + _WHERE,
                        "default": "output.pdf",
                    },
                    "selector": {
                        "type": "string",
                        "description": (
                            "CSS selector for element-bounded PDF. When set to "
                            "a specific element (not 'html'), creates a PDF "
                            "sized exactly to that element."
                        ),
                    },
                    "page_size": {
                        "type": "string",
                        "description": (
                            "Paper size for full-page PDF. Options: letter, "
                            "legal, tabloid, a3, a4, a5, a6."
                        ),
                        "default": "letter",
                        "enum": [
                            "letter",
                            "legal",
                            "tabloid",
                            "ledger",
                            "a3",
                            "a4",
                            "a5",
                            "a6",
                        ],
                    },
                    "landscape": {
                        "type": "boolean",
                        "description": "Use landscape orientation.",
                        "default": False,
                    },
                    "margins": {
                        "type": "number",
                        "description": (
                            "Margins in inches (applied to all sides). "
                            "Only used for full-page PDFs."
                        ),
                        "default": 0.5,
                    },
                    "print_background": {
                        "type": "boolean",
                        "description": (
                            "Print CSS background colors and images. "
                            "Recommended for styled tables."
                        ),
                        "default": False,
                    },
                    "expand": {
                        "type": "integer",
                        "description": (
                            "Pixels of padding around element-bounded PDFs."
                        ),
                        "default": 0,
                    },
                    "vwidth": {
                        "type": "integer",
                        "description": "Viewport width in pixels.",
                        "default": 992,
                    },
                    "delay": {
                        "type": "number",
                        "description": (
                            "Seconds to wait after the page loads (and any "
                            "wait_for / wait_js) before generating."
                        ),
                        "default": 0.2,
                    },
                    **_BASE_URL_PROPERTY,
                    **_WAIT_PROPERTIES,
                    **_EMULATION_PROPERTIES,
                    **_SAFETY_PROPERTIES,
                    **_max_size_property("the preview image"),
                },
                "required": ["source"],
            },
        ),
        Tool(
            name="doctor",
            description=(
                "Check system readiness for captures. Verifies Chrome/Chromium "
                "is installed and accessible, reports the browser path and "
                "version, and performs a test capture to confirm everything works."
            ),
            inputSchema={
                "type": "object",
                "properties": {},
            },
        ),
    ]


@server.call_tool()  # type: ignore[reportUntypedFunctionDecorator]
async def call_tool(name: str, arguments: dict[str, Any]) -> list[_Content]:
    handler = _HANDLERS.get(name)
    if handler is None:
        raise ValueError(f"Unknown tool: {name}")
    policy = Policy.of(
        block_network=_settings.block_network,
        allow_urls=_settings.allow_urls,
        allow_files=await _allowed_files(),
        block_metadata=True,
    )
    # In a worker thread, so the server can answer other requests meanwhile
    return await anyio.to_thread.run_sync(
        handler, arguments, policy, abandon_on_cancel=True
    )


async def _allowed_files() -> tuple[Path, ...]:
    """
    The directories local files may be read from and written to: those the
    server was started with, or else the client's roots, or else the
    server's working directory.
    """
    if _settings.allow_files is not None:
        return _settings.allow_files
    return await _client_roots() or (Path.cwd(),)


async def _client_roots() -> tuple[Path, ...]:
    """The local directories the client has declared as its roots, if any."""
    try:
        session = server.request_context.session
    except LookupError:
        # Not called by a client
        return ()
    if not session.check_client_capability(ClientCapabilities(roots=RootsCapability())):
        return ()
    with anyio.move_on_after(_ROOTS_TIMEOUT):
        try:
            result = await session.list_roots()
        except Exception:
            return ()
        return tuple(
            path for root in result.roots if (path := _root_path(str(root.uri)))
        )
    return ()


def _root_path(uri: str) -> Path | None:
    """The directory a root's `file:` URI names, or None for another kind."""
    parts = urlsplit(uri)
    if parts.scheme != "file" or parts.netloc not in ("", "localhost"):
        return None
    return Path(url2pathname(parts.path))


def _handle_screenshot_url(arguments: dict[str, Any], policy: Policy) -> list[_Content]:
    """Handle the screenshot_url tool."""
    try:
        result, image = _capture(
            arguments,
            policy,
            url=arguments["url"],
            file=arguments.get("file", "screenshot.png"),
            selector=arguments.get("selector"),
            vwidth=arguments.get("vwidth", 992),
            vheight=arguments.get("vheight", 744),
            zoom=arguments.get("zoom", 1),
            expand=arguments.get("expand", 0),
            delay=arguments.get("delay", 0.2),
        )
        return _success(result, image)
    except Exception as e:
        return _failure(e)


def _handle_screenshot_html(
    arguments: dict[str, Any], policy: Policy
) -> list[_Content]:
    """Handle the screenshot_html tool."""
    try:
        result, image = _capture(
            arguments,
            policy,
            html=arguments["html"],
            base_url=arguments.get("base_url", "."),
            file=arguments.get("file", "screenshot.png"),
            selector=arguments.get("selector", "html"),
            vwidth=arguments.get("vwidth", 992),
            vheight=arguments.get("vheight", 744),
            zoom=arguments.get("zoom", 1),
            expand=arguments.get("expand", 0),
            delay=arguments.get("delay", 0.2),
        )
        return _success(result, image)
    except Exception as e:
        return _failure(e)


def _handle_generate_pdf(arguments: dict[str, Any], policy: Policy) -> list[_Content]:
    """Handle the generate_pdf tool."""
    from nokap._utils import is_url

    source: str = arguments["source"]
    selector: str | None = arguments.get("selector")
    page_size = cast(PaperSize, arguments.get("page_size", "letter"))
    landscape: bool = arguments.get("landscape", False)
    media: str = arguments.get("media") or "print"

    try:
        options: dict[str, Any] = {
            "file": arguments.get("file", "output.pdf"),
            "format": "pdf",
            "vwidth": arguments.get("vwidth", 992),
            "delay": arguments.get("delay", 0.2),
            "page_size": page_size,
            "margins": arguments.get("margins", 0.5),
            "landscape": landscape,
            "print_background": arguments.get("print_background", False),
            "expand": arguments.get("expand", 0),
        }
        # Determine if source is a URL/path or raw HTML
        if not is_url(source) and not Path(_local(source, policy)).exists():
            options |= {
                "html": source,
                "selector": selector or "html",
                "base_url": arguments.get("base_url", "."),
            }
        else:
            options |= {"url": source, "selector": selector}
        result, image = _capture(arguments, policy, **options)

        element = bool(selector and selector != "html")
        assert result.path is not None
        content = _success(
            result,
            image,
            note=(
                "The image shown is a preview of the "
                + ("element" if element else "first page's printable area")
                + f", drawn by Chrome with the page's {media} styles."
            ),
            mode="element-bounded" if element else "full-page",
            page_size=None if element else page_size,
            landscape=landscape,
        )
        pdf = EmbeddedResource(
            type="resource",
            resource=BlobResourceContents(
                uri=AnyUrl(result.path.as_uri()),
                mimeType=result.mime_type,
                blob=result.base64(),
            ),
        )
        return [content[0], pdf, *content[1:]]
    except Exception as e:
        return _failure(e)


def _handle_doctor(arguments: dict[str, Any], policy: Policy) -> list[_Content]:
    """Handle the doctor tool: system readiness check."""
    from nokap._browser import find_chrome, is_headless_shell
    from nokap._errors import ChromeNotFoundError

    results: dict[str, Any] = {
        "python_version": sys.version.split()[0],
        "platform": sys.platform,
    }

    # Check Chrome availability
    try:
        chrome_path = find_chrome()
        results["chrome_found"] = True
        results["chrome_path"] = str(chrome_path)
        results["chrome_headless_shell"] = is_headless_shell(chrome_path)

        # Try to get Chrome version
        try:
            version_output = subprocess.run(
                [str(chrome_path), "--version"],
                capture_output=True,
                text=True,
                timeout=5,
            )
            results["chrome_version"] = version_output.stdout.strip()
        except Exception:
            results["chrome_version"] = "unknown"

    except ChromeNotFoundError:
        results["chrome_found"] = False
        results["chrome_path"] = None
        results["chrome_version"] = None
        results["hint"] = (
            "Install Chrome, run `nokap install-chrome`, or set CHROME_PATH."
        )

    # Test capture if Chrome is available
    if results["chrome_found"]:
        import nokap

        try:
            # With the browser the tools use, which this starts if need be
            test = nokap.capture(
                html="<html><body><p>nokap test</p></body></html>",
                selector="html",
                renderer=_get_renderer(),
            )
            results["test_capture"] = "success"
            results["test_file_size"] = len(test.data)
        except Exception as e:
            results["test_capture"] = "failed"
            results["test_error"] = str(e)
    else:
        results["test_capture"] = "skipped (no Chrome)"

    is_ready = results.get("test_capture") == "success"
    results["status"] = "ready" if is_ready else "not ready"
    results["limits"] = {
        "files": [str(path) for path in policy.allow_files or ()],
        "allow_urls": list(policy.allow_urls) if policy.allow_urls else None,
        "block_network": policy.block_network,
        "block_metadata": policy.block_metadata,
    }

    return [TextContent(type="text", text=json.dumps(results, indent=2))]


_HANDLERS: dict[str, Callable[[dict[str, Any], Policy], list[_Content]]] = {
    "screenshot_url": _handle_screenshot_url,
    "screenshot_html": _handle_screenshot_html,
    "generate_pdf": _handle_generate_pdf,
    "doctor": _handle_doctor,
}


# ---------------------------------------------------------------------------
# Resources
# ---------------------------------------------------------------------------


@server.list_resources()  # type: ignore[reportUntypedFunctionDecorator]
async def list_resources() -> list[Resource]:
    return [
        Resource(
            uri=AnyUrl("nokap://capabilities"),
            name="Capture Capabilities",
            description=(
                "Summary of nokap's capture capabilities including supported "
                "output formats, paper sizes, and configuration options."
            ),
            mimeType="application/json",
        ),
    ]


@server.read_resource()  # type: ignore[reportUntypedFunctionDecorator]
async def read_resource(uri: AnyUrl) -> str:
    if str(uri) == "nokap://capabilities":
        return json.dumps(
            {
                "image_formats": ["png", "jpeg", "webp"],
                "pdf_paper_sizes": [
                    "letter",
                    "legal",
                    "tabloid",
                    "ledger",
                    "a0",
                    "a1",
                    "a2",
                    "a3",
                    "a4",
                    "a5",
                    "a6",
                ],
                "viewport_defaults": {"width": 992, "height": 744},
                "zoom_range": {"min": 0.1, "max": 10},
                "features": [
                    "CSS selector targeting",
                    "Element bounding box detection",
                    "Auto-detection of wide elements (tables)",
                    "High-DPI capture via zoom",
                    "Element-bounded vector PDFs",
                    "Full-page PDFs with paper sizes",
                    "Custom viewport dimensions",
                    "Waiting for a selector, a JavaScript condition or an idle network",
                    "Page load delay for JavaScript content",
                    "Diagnostics: script errors, failed requests, blank images",
                    "Expand/padding around selectors",
                    "Dark mode, reduced motion, screen or print media, and a "
                    "transparent or colored default background",
                    "Relative paths in HTML strings resolved against base_url",
                    "Images returned inline, scaled down to max_size (default "
                    f"{_MAX_SIZE}) while the saved file keeps its full size",
                    "PDFs returned as an embedded resource, with a preview "
                    "image of the first page",
                    "One browser kept running between captures, with each "
                    "capture in its own browser context (no shared cookies or "
                    "storage)",
                    "Local files limited to the client's roots (or the "
                    "server's working directory), cloud metadata addresses "
                    "blocked, and block_network to block every request",
                ],
            },
            indent=2,
        )
    raise ValueError(f"Unknown resource: {uri}")


# ---------------------------------------------------------------------------
# Prompts
# ---------------------------------------------------------------------------


@server.list_prompts()  # type: ignore[reportUntypedFunctionDecorator]
async def list_prompts() -> list[Prompt]:
    return [
        Prompt(
            name="capture_strategy",
            description=(
                "Determine the best nokap capture approach for a given use case. "
                "Provides guidance on format, selector, zoom, delay, and other "
                "settings based on what you're trying to capture."
            ),
            arguments=[
                PromptArgument(
                    name="target",
                    description=(
                        "What you want to capture (e.g., 'a data table from "
                        "Great Tables', 'a full web page', 'a chart element')."
                    ),
                    required=True,
                ),
                PromptArgument(
                    name="output_use",
                    description=(
                        "How the output will be used (e.g., 'embed in a slide "
                        "deck', 'include in documentation', 'share on social "
                        "media', 'print at high quality')."
                    ),
                    required=False,
                ),
            ],
        ),
        Prompt(
            name="batch_capture",
            description=(
                "Generate a Python script for batch-capturing multiple pages "
                "or HTML outputs. Tailored to your specific data source and "
                "output requirements."
            ),
            arguments=[
                PromptArgument(
                    name="source_type",
                    description=(
                        "Type of content to capture in batch (e.g., 'list of "
                        "URLs', 'generated HTML tables', 'HTML files in a "
                        "directory')."
                    ),
                    required=True,
                ),
                PromptArgument(
                    name="output_format",
                    description=("Desired output format: png, jpg, webp, or pdf."),
                    required=True,
                ),
                PromptArgument(
                    name="naming",
                    description=(
                        "How to name output files (e.g., 'sequential numbers', "
                        "'based on URL', 'based on input filename')."
                    ),
                    required=False,
                ),
            ],
        ),
    ]


@server.get_prompt()  # type: ignore[reportUntypedFunctionDecorator]
async def get_prompt(name: str, arguments: dict[str, str] | None) -> GetPromptResult:
    if name == "capture_strategy":
        return GetPromptResult(messages=_prompt_capture_strategy(arguments or {}))
    elif name == "batch_capture":
        return GetPromptResult(messages=_prompt_batch_capture(arguments or {}))
    raise ValueError(f"Unknown prompt: {name}")


def _prompt_capture_strategy(arguments: dict[str, str]) -> list[PromptMessage]:
    """Generate guidance for the best capture approach."""
    target = arguments.get("target", "a web page")
    output_use = arguments.get("output_use", "general use")

    text = f"""Determine the best nokap capture approach for this use case:

**Target:** {target}
**Output use:** {output_use}

Consider these factors and provide specific recommendations:

1. **Format choice:**
   - PNG: Best for screenshots with transparency, UI captures, and general use
   - JPEG: Smaller files for photographs or complex images (no transparency)
   - WebP: Smallest files with good quality (modern format)
   - PDF: Vector output for print, presentations, or selectable text

2. **Function choice:**
   - `nokap.webshot(url, file)`: For live URLs or local files
   - `nokap.from_html(html_str, file)`: For HTML strings (Great Tables, Plotly)

3. **Selector strategy:**
   - No selector: Captures the whole page, including content below the fold
   - `selector="html"`: Captures the full document (handles scroll)
   - `selector="table"` / `selector=".class"` / `selector="#id"`: Element-bounded

4. **Quality settings:**
   - `zoom=2`: Retina/HiDPI quality (2x pixel density) (recommended for presentations)
   - `zoom=3`: Very high resolution for print
   - `zoom=1`: Standard screen resolution

5. **Timing:**
   - `delay=0.2`: Static pages (default)
   - `delay=1.0-2.0`: Pages with JavaScript rendering (charts, SPAs)
   - `delay=3.0+`: Heavy dashboards with lazy-loaded content

6. **PDF-specific:**
   - Element-bounded PDF (`selector="table"`): Exact size, vector, selectable
   - Full-page PDF (no selector or `selector="html"`): Standard paper with margins
   - `print_background=True`: Required for colored/styled tables

Provide a specific code example with the recommended settings for this use case."""

    return [PromptMessage(role="user", content=TextContent(type="text", text=text))]


def _prompt_batch_capture(arguments: dict[str, str]) -> list[PromptMessage]:
    """Generate a batch capture script template."""
    source_type = arguments.get("source_type", "list of URLs")
    output_format = arguments.get("output_format", "png")
    naming = arguments.get("naming", "sequential numbers")

    text = f"""Generate a Python script for batch capturing with nokap:

**Source:** {source_type}
**Output format:** {output_format}
**File naming:** {naming}

Requirements for the script:
- Import nokap at the top
- Call `nokap.close()` at the end to clean up Chrome
- Use appropriate error handling (try/except for NokapError)
- Print progress as each capture completes
- Use `zoom=2` for high-quality output unless the format is PDF
- For HTML strings, use `nokap.from_html()` with `selector="html"` or specific
- For URLs/files, use `nokap.webshot()`
- The browser stays alive between captures (no need to restart per item)
- For PDF output, consider using `print_background=True` for styled content

Generate a complete, runnable script."""

    return [PromptMessage(role="user", content=TextContent(type="text", text=text))]


# ---------------------------------------------------------------------------
# Completions
# ---------------------------------------------------------------------------

# Completion values for each prompt argument
_COMPLETIONS: dict[str, dict[str, list[str]]] = {
    "capture_strategy": {
        "target": [
            "a data table from Great Tables",
            "a full web page",
            "a Plotly chart",
            "a hero section or banner",
            "a navigation menu",
            "a dashboard with multiple charts",
            "an HTML email template",
            "a styled code snippet",
            "a social media card (Open Graph image)",
            "a PDF invoice or receipt",
        ],
        "output_use": [
            "embed in a slide deck",
            "include in documentation",
            "share on social media",
            "print at high quality",
            "use as a thumbnail",
            "embed in a PDF report",
            "attach to an email",
            "display in a README",
            "archive for compliance",
            "visual regression testing",
        ],
    },
    "batch_capture": {
        "source_type": [
            "list of URLs",
            "generated HTML tables from Great Tables",
            "HTML files in a directory",
            "Plotly figures",
            "Jinja2 templates with different data",
            "pages from a sitemap",
        ],
        "output_format": [
            "png",
            "jpg",
            "webp",
            "pdf",
        ],
        "naming": [
            "sequential numbers (001, 002, ...)",
            "based on URL slug",
            "based on input filename",
            "timestamp-based",
            "custom prefix with index",
        ],
    },
}


@server.completion()  # type: ignore[reportUntypedFunctionDecorator]
async def handle_completion(
    ref: PromptReference | ResourceTemplateReference,
    argument: CompletionArgument,
    context: Any | None = None,
) -> Completion | None:
    """Provide auto-complete suggestions for prompt arguments."""
    # Only handle prompt completions
    if not isinstance(ref, PromptReference):
        return None

    prompt_name = ref.name
    arg_name = argument.name
    prefix = argument.value.lower()

    # Look up completions for this prompt + argument
    prompt_completions = _COMPLETIONS.get(prompt_name)
    if not prompt_completions:
        return None

    all_values = prompt_completions.get(arg_name)
    if not all_values:
        return None

    # Filter by prefix if the user has typed something
    if prefix:
        matches = [v for v in all_values if v.lower().startswith(prefix)]
        # Also include partial matches (contains) if few startswith matches
        if len(matches) < 3:
            contains = [
                v for v in all_values if prefix in v.lower() and v not in matches
            ]
            matches.extend(contains)
    else:
        matches = all_values

    return Completion(
        values=matches[:20],
        total=len(matches),
        hasMore=len(matches) > 20,
    )


# ---------------------------------------------------------------------------
# Running the server
# ---------------------------------------------------------------------------


def _arguments(argv: Sequence[str] | None) -> _Settings:
    parser = argparse.ArgumentParser(
        prog="nokap-mcp",
        description=(
            "The nokap MCP server, which talks to an MCP client on stdin and "
            "stdout. Local files (pages to load and files to write) must be "
            "inside the client's roots, or the working directory if it "
            "declares none, and cloud metadata addresses are always blocked."
        ),
    )
    parser.add_argument(
        "--allow-files",
        action="append",
        metavar="PATH",
        help=(
            "A directory local files may be read from and written to, instead "
            "of the client's roots. Repeat for more."
        ),
    )
    parser.add_argument(
        "--allow-url",
        action="append",
        metavar="GLOB",
        help=(
            "Allow only what matches to load, besides the page asked for: a "
            "host such as '*.example.com', or a URL with '://'. Repeat for more."
        ),
    )
    parser.add_argument(
        "--block-network",
        action="store_true",
        help="Fail every request a page makes, except for data: and blob: URLs.",
    )
    given = parser.parse_args(argv)
    files = given.allow_files
    return _Settings(
        allow_files=None if files is None else tuple(Path(p) for p in files),
        allow_urls=None if given.allow_url is None else tuple(given.allow_url),
        block_network=given.block_network,
    )


def main(argv: Sequence[str] | None = None) -> None:
    """Run the server on stdin and stdout, as an MCP client starts it."""
    from mcp.server.stdio import stdio_server

    global _settings
    _settings = _arguments(argv)

    async def run() -> None:
        async with stdio_server() as (read, write):
            await server.run(read, write, server.create_initialization_options())

    anyio.run(run)


if __name__ == "__main__":
    main()
