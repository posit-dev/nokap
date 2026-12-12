from __future__ import annotations

import atexit
import base64
import inspect
import logging
import tempfile
import time
from collections.abc import Generator
from concurrent.futures import TimeoutError as FutureTimeoutError
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from ._browser import Chrome
from ._capture import Capture, measure, resolve_format
from ._cdp import SyncCDP
from ._errors import ChromeStartError, ConnectionError_
from ._pdf import capture_element_pdf, capture_pdf
from ._pipe import SyncPipeCDP
from ._screenshot import capture_screenshot
from ._session import Session
from ._types import CaptureFormat, PaperSize
from ._utils import file_url, is_url

__all__ = [
    "Renderer",
    "capture",
    "webshot",
    "from_html",
    "close",
]


class Renderer:
    """
    Launch or connect to Chrome for repeated captures.

    Construction launches Chrome immediately. Options match `Chrome`: `path`
    selects the executable, `headless` controls headless mode, `extra_args` are
    appended after NOKAP_CHROME_ARGS, `timeout` bounds browser startup, and
    `transport` overrides NOKAP_TRANSPORT. Environment settings are read at
    construction. Pipes are the default on macOS/Linux; Windows uses WebSockets.

    Set `cdp_url` to a browser-level `ws://` or `wss://` endpoint to borrow an
    existing Chromium browser. Launch options do not apply. Each capture uses a
    temporary browser context. Closing disconnects without shutting down Chrome.

    Use as a context manager or call `close()` to release the connection and any
    locally owned browser and profile. Closing is terminal. If the connection is
    lost, create a new renderer. Use separate instances for independent tasks.

    Pass this object to `capture()`, `webshot()` or `from_html()` with
    `renderer=`, or call its methods. Captures borrow the renderer and close only
    their own browser tab.
    """

    def __init__(
        self,
        path: str | None = None,
        *,
        headless: bool = True,
        extra_args: list[str] | None = None,
        timeout: float = 20.0,
        transport: str | None = None,
        cdp_url: str | None = None,
    ) -> None:
        self._resources = ExitStack()
        self._closed = False
        self._browser: Chrome | None = None
        self._cdp: SyncCDP | SyncPipeCDP
        try:
            if cdp_url is not None:
                if path is not None or not headless or extra_args or transport:
                    raise ValueError("Chrome launch options conflict with cdp_url")
                self._connect_remote(cdp_url, timeout)
            else:
                self._browser = Chrome(
                    path,
                    headless=headless,
                    extra_args=extra_args,
                    timeout=timeout,
                    transport=transport,
                )
                self._resources.callback(self._browser.close)
                if self._browser.transport == "pipe":
                    self._cdp = SyncPipeCDP(*self._browser.pipes)
                else:
                    self._cdp = SyncCDP(self._browser.ws_url)
                self._resources.callback(self._cdp.close)
                try:
                    self._cdp.connect()
                except (ConnectionError_, FutureTimeoutError) as error:
                    if self._browser.transport == "pipe":
                        raise ChromeStartError(
                            "Chrome DevTools pipe failed to start",
                            stderr=self._browser.stderr,
                        ) from error
                    raise
        except BaseException:
            self.close()
            raise
        atexit.register(self.close)

    def _connect_remote(self, cdp_url: str, timeout: float) -> None:
        """Open a borrowed socket without logging its potentially signed URI."""
        try:
            parsed = urlsplit(cdp_url)
            valid = parsed.scheme in ("ws", "wss") and parsed.hostname
        except ValueError:
            valid = False
        if not valid:
            raise ValueError("cdp_url must be a browser-level ws:// or wss:// URL")

        # WebSocket debug logs include the HTTP upgrade path and query string.
        logger = logging.Logger("nokap.remote_cdp", logging.CRITICAL + 1)
        self._cdp = SyncCDP(cdp_url, connect_timeout=timeout, logger=logger)
        self._resources.callback(self._cdp.close)
        try:
            self._cdp.connect()
        except Exception:
            raise ConnectionError_("Could not connect to the remote browser") from None

    @property
    def _remote(self) -> bool:
        return self._browser is None

    @property
    def browser(self) -> Chrome:
        """The owned Chrome process. Raises for a remote renderer."""
        if self._browser is None:
            raise RuntimeError("A remote renderer does not own a Chrome process")
        return self._browser

    def _get_cdp(self) -> SyncCDP | SyncPipeCDP:
        if self._closed:
            raise RuntimeError("Renderer is closed; create a new Renderer.")
        if self._browser is not None and not self._browser.is_alive():
            raise ConnectionError_(
                "Renderer browser is not running; create a new Renderer."
            )
        return self._cdp

    def capture(self, url: str | Path | None = None, **kwargs: Any) -> Capture:
        """Capture with this renderer. Options match `nokap.capture()`."""
        return capture(url, renderer=self, **kwargs)

    def webshot(
        self, url: str | Path, file: str | Path = "webshot.png", **kwargs: Any
    ) -> Path:
        """Capture a page with this renderer. Options match `nokap.webshot()`."""
        return webshot(url, file, renderer=self, **kwargs)

    def from_html(
        self, html: str, file: str | Path = "webshot.png", **kwargs: Any
    ) -> Path:
        """Capture HTML with this renderer. Options match `nokap.from_html()`."""
        return from_html(html, file, renderer=self, **kwargs)

    def close(self) -> None:
        """Close this renderer permanently. Other renderer instances are unaffected."""
        if self._closed:
            return
        self._closed = True
        atexit.unregister(self.close)
        self._resources.close()

    def __enter__(self) -> Renderer:
        self._get_cdp()
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


# The convenience functions share one renderer. Explicit instances own theirs.
_renderer: Renderer | None = None
_MAX_RETRIES = 2


def _get_renderer() -> Renderer:
    global _renderer
    if _renderer is not None and not _renderer.browser.is_alive():
        close()
    if _renderer is None:
        _renderer = Renderer()
    return _renderer


def close() -> None:
    """
    Close the shared default renderer. Explicit Renderer instances are unaffected.

    A later capture without `renderer=` creates a new default renderer. Cleanup
    also happens automatically at interpreter exit.
    """
    global _renderer
    renderer, _renderer = _renderer, None
    if renderer is not None:
        renderer.close()


atexit.register(close)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def capture(
    url: str | Path | None = None,
    *,
    html: str | None = None,
    file: str | Path | None = None,
    format: str | None = None,
    renderer: Renderer | None = None,
    vwidth: int = 992,
    vheight: int = 744,
    selector: str | list[str] | None = None,
    cliprect: tuple[float, float, float, float] | None = None,
    expand: int | tuple[int, int, int, int] = 0,
    delay: float = 0.2,
    zoom: float = 1,
    quality: int | None = None,
    useragent: str | None = None,
    # PDF-specific options
    page_size: PaperSize = "letter",
    margins: float | tuple[float, float, float, float] = 0.5,
    landscape: bool = False,
    print_background: bool = False,
    encoding: str = "utf-8",
) -> Capture:
    """
    Capture a web page or HTML as an image or PDF, and describe the result.

    Unlike `webshot()` and `from_html()`, which return the path they wrote, this
    returns a `Capture` with the encoded bytes, the format, the size and the
    time spent in each step. Without `file=`, nothing is written to disk, so the
    result can go straight into an LLM message with `Capture.data_url()`.

    Parameters
    ----------
    url
        URL to capture: an http/https URL, a `file://` URL, or a local file
        path. A remote renderer accepts HTTP, HTTPS, and data URLs.
        Give exactly one of `url` and `html`.
    html
        HTML to render instead of a URL.
    file
        Also write the output to this path. The format comes from its
        extension, unless `format` is given.
    format
        `"png"`, `"jpeg"` (or `"jpg"`), `"webp"` or `"pdf"`. Defaults to the
        extension of `file`, or PNG without one. Must agree with the extension
        of `file` when both are given.
    renderer
        Renderer to borrow for this capture. If None, use the shared default.
    quality
        JPEG or WebP quality, from 0 to 100. Ignored for PNG and PDF.
    encoding
        Character encoding of `html` for local rendering. A remote renderer uses
        a UTF-8 data URL and requires self-contained HTML.

    The other options are as for `webshot()`.

    Returns
    -------
    Capture
        The output and its description.

    Examples
    --------
    ```python
    import nokap

    cap = nokap.capture(html="<h1>Hello</h1>", selector="h1", zoom=2)
    cap.width, cap.height  # the image size in pixels
    cap.data_url()  # "data:image/png;base64,..."
    ```
    """
    if (url is None) == (html is None):
        raise ValueError("Give exactly one of 'url' and 'html'.")
    if quality is not None and not 0 <= quality <= 100:
        raise ValueError(f"'quality' must be from 0 to 100, not {quality}.")
    out_file = None if file is None else Path(file).resolve()
    fmt = resolve_format(out_file, format)

    options: dict[str, Any] = {
        "renderer": renderer,
        "vwidth": vwidth,
        "vheight": vheight,
        "selector": selector,
        "cliprect": cliprect,
        "expand": expand,
        "delay": delay,
        "zoom": zoom,
        "quality": quality,
        "useragent": useragent,
        "page_size": page_size,
        "margins": margins,
        "landscape": landscape,
        "print_background": print_background,
    }
    remote = renderer is not None and renderer._remote
    if html is not None:
        page_url = None
        if remote:
            content = base64.b64encode(html.encode("utf-8")).decode("ascii")
            data, timing = _render(
                f"data:text/html;charset=utf-8;base64,{content}", fmt, **options
            )
        else:
            with _html_file(html, encoding) as source:
                data, timing = _render(file_url(source), fmt, **options)
    else:
        assert url is not None
        if remote:
            if isinstance(url, Path) or not url.startswith(
                ("http://", "https://", "data:")
            ):
                raise ValueError("Remote capture requires an HTTP, HTTPS, or data URL")
            page_url = url
        elif isinstance(url, Path) or not is_url(str(url)):
            page_url = file_url(url)
        else:
            page_url = str(url)
        data, timing = _render(page_url, fmt, **options)

    width, height = measure(data, fmt)
    result = Capture(
        data=data, format=fmt, width=width, height=height, url=page_url, timing=timing
    )
    if out_file is not None:
        result = replace(result, path=result.save(out_file))
    return result


@contextmanager
def _html_file(html: str, encoding: str) -> Generator[Path]:
    """Write `html` to a temporary file, removed afterwards."""
    with tempfile.NamedTemporaryFile(
        mode="w",
        suffix=".html",
        encoding=encoding,
        delete=False,
    ) as f:
        # Ensure charset meta tag is present for proper rendering
        if "<meta" not in html.lower() or "charset" not in html.lower():
            html = f'<meta charset="{encoding}">\n' + html
        f.write(html)
        tmp_path = Path(f.name)
    try:
        yield tmp_path
    finally:
        try:
            tmp_path.unlink()
        except OSError:
            pass


def _render(
    url: str,
    fmt: CaptureFormat,
    *,
    renderer: Renderer | None,
    vwidth: int,
    vheight: int,
    selector: str | list[str] | None,
    cliprect: tuple[float, float, float, float] | None,
    expand: int | tuple[int, int, int, int],
    delay: float,
    zoom: float,
    quality: int | None,
    useragent: str | None,
    page_size: PaperSize,
    margins: float | tuple[float, float, float, float],
    landscape: bool,
    print_background: bool,
) -> tuple[bytes, dict[str, float]]:
    """Load `url` in a new tab and capture it; return the output and timings."""
    timing: dict[str, float] = {}
    started = time.perf_counter()

    def lap(step: str) -> None:
        nonlocal started
        now = time.perf_counter()
        timing[step] = now - started
        started = now

    # Retry only the shared default; an explicit renderer owns one browser lifetime.
    attempt = 0
    while True:
        try:
            owner = renderer if renderer is not None else _get_renderer()
            cdp = owner._get_cdp()
            session = Session(cdp, width=vwidth, height=vheight, isolated=owner._remote)
            break
        except (ConnectionError_, ChromeStartError, OSError):
            if renderer is not None or attempt == _MAX_RETRIES:
                raise
            # Connection stale or Chrome slow to start (reset and retry)
            close()
            attempt += 1
    lap("launch")

    try:
        if useragent:
            session.set_user_agent(useragent)
        session.navigate(url)
        lap("navigate")

        if delay > 0:
            time.sleep(delay)
        lap("wait")

        if fmt != "pdf":
            data = capture_screenshot(
                session,
                fmt,
                selector=selector,
                cliprect=cliprect,
                expand=expand,
                zoom=zoom,
                quality=quality,
            )
        elif cliprect is not None or (selector is not None and selector != "html"):
            # Element-bounded PDF: a tight fit around the selector or cliprect.
            # Zoom is ignored, as vector output is resolution-independent.
            data = capture_element_pdf(
                session,
                selector=selector,
                cliprect=cliprect,
                expand=expand,
                print_background=print_background,
            )
        else:
            # Full-page PDF with standard paper dimensions
            data = capture_pdf(
                session,
                page_size=page_size,
                margins=margins,
                landscape=landscape,
                print_background=print_background,
            )
        lap("capture")
        return data, timing
    finally:
        session.close()


def webshot(
    url: str | Path,
    file: str | Path = "webshot.png",
    *,
    renderer: Renderer | None = None,
    vwidth: int = 992,
    vheight: int = 744,
    selector: str | list[str] | None = None,
    cliprect: tuple[float, float, float, float] | None = None,
    expand: int | tuple[int, int, int, int] = 0,
    delay: float = 0.2,
    zoom: float = 1,
    quality: int | None = None,
    useragent: str | None = None,
    # PDF-specific options (only used when file ends with .pdf)
    page_size: PaperSize = "letter",
    margins: float | tuple[float, float, float, float] = 0.5,
    landscape: bool = False,
    print_background: bool = False,
) -> Path:
    """
    Take a screenshot or PDF of a web page.

    Parameters
    ----------
    url
        URL to capture. Can be an http/https URL, a `file://` URL, or a local
        file path (automatically converted to a `file://` URL). Remote
        renderers require an http/https URL reachable from the browser or a
        data URL.
    file
        Output file path. The format is determined by extension:
        `.png`, `.jpg`/`.jpeg`, `.webp` for images; `.pdf` for PDF.
    renderer
        Renderer to borrow for this capture. If None, use the shared default.
        The caller owns an explicit renderer and is responsible for closing it.
    vwidth
        Viewport width in pixels.
    vheight
        Viewport height in pixels.
    selector
        CSS selector(s) to capture. For images, the screenshot is cropped to
        the element's bounding box. For PDFs, produces an element-bounded PDF
        sized to fit the element. Mutually exclusive with `cliprect=`.
    cliprect
        Explicit clip rectangle as (x, y, width, height) in CSS pixels.
        Mutually exclusive with `selector=`.
    expand
        Pixels to expand around the selector bounding box.
        Single int for all sides, or (top, right, bottom, left) tuple.
    delay
        Seconds to wait after page load before capturing.
    zoom
        Zoom/scale factor for raster images (PNG, JPEG, WebP). Values > 1
        produce higher resolution images. Ignored for PDF output since PDFs
        are vector format and always render at full resolution.
    quality
        JPEG or WebP quality, from 0 to 100. Ignored for PNG and PDF.
    useragent
        Custom User-Agent string.
    page_size
        Paper size for PDF output (e.g., `"letter"`, `"a4"`).
    margins
        Margins in inches for PDF output. Single float or 4-tuple.
    landscape
        Whether to use landscape orientation for PDF output.
    print_background
        Whether to print CSS backgrounds in PDF output.

    Returns
    -------
    Path
        The absolute path to the output file.
    """
    return _written(
        capture(
            url,
            file=file,
            renderer=renderer,
            vwidth=vwidth,
            vheight=vheight,
            selector=selector,
            cliprect=cliprect,
            expand=expand,
            delay=delay,
            zoom=zoom,
            quality=quality,
            useragent=useragent,
            page_size=page_size,
            margins=margins,
            landscape=landscape,
            print_background=print_background,
        )
    )


def from_html(
    html: str,
    file: str | Path = "webshot.png",
    *,
    selector: str | list[str] | None = "html",
    encoding: str = "utf-8",
    renderer: Renderer | None = None,
    **kwargs: Any,
) -> Path:
    """
    Take a screenshot or PDF from an HTML string.

    This is the primary integration point for packages like `great-tables`
    that generate HTML and need to convert it to an image or PDF.

    For PDF output with a selector (other than `"html"`), produces an
    element-bounded PDF sized to fit the selected element with selectable
    text preserved, and this is useful for embedding tables in presentations.

    Parameters
    ----------
    html
        The HTML content to render.
    file
        Output file path. Format determined by extension (`.png`, `.jpg`, `.webp`
        for images; `.pdf` for PDF).
    selector
        CSS selector to capture (default: `"html"` for full page). When a
        specific selector is used with PDF output, produces a tightly-bounded
        PDF. Wide elements (e.g., tables) are automatically detected and
        rendered at their natural width. The default doesn't apply when
        `cliprect=` is given.
    encoding
        Character encoding for a local HTML file. Remote renderers send the
        HTML string as UTF-8 in a data URL. Use inline styles and embedded
        images for self-contained documents; relative paths cannot resolve.
    renderer
        Renderer to borrow for this capture. If None, use the shared default.
        This function does not close an explicit renderer.
    **kwargs
        Additional arguments passed to `webshot()` (e.g., zoom, expand,
        delay, vwidth, vheight, quality).

    Returns
    -------
    Path
        The absolute path to the output file.
    """
    unknown = set(kwargs) - _WEBSHOT_OPTIONS
    if unknown:
        raise TypeError(
            f"from_html() got unexpected keyword arguments: {sorted(unknown)}"
        )
    if kwargs.get("cliprect") is not None and selector == "html":
        # The default selector gives way to an explicit region
        selector = None
    return _written(
        capture(
            html=html,
            file=file,
            selector=selector,
            encoding=encoding,
            renderer=renderer,
            **kwargs,
        )
    )


# The options `from_html()` passes on, which are those of `webshot()`
_WEBSHOT_OPTIONS = set(inspect.signature(webshot).parameters) - {"url", "file"}


def _written(result: Capture) -> Path:
    assert result.path is not None
    return result.path
