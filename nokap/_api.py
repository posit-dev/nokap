from __future__ import annotations

import atexit
import inspect
import logging
import socket
import ssl
import time
from collections.abc import Sequence
from concurrent.futures import TimeoutError as FutureTimeoutError
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from websockets.exceptions import InvalidStatus

from ._browser import Chrome
from ._capture import Capture, measure, resolve_format
from ._cdp import SyncCDP
from ._diagnostics import Diagnostic
from ._errors import (
    BlockedError,
    CaptureProblemError,
    ChromeStartError,
    ConnectionError_,
    PageLoadTimeout,
)
from ._pdf import capture_element_pdf, capture_pdf, pdf_preview
from ._pipe import SyncPipeCDP
from ._policy import Policy
from ._screenshot import check_blank, inline_image, screenshot_clip, shoot
from ._session import Session
from ._types import (
    CaptureFormat,
    ColorScheme,
    ImageFormat,
    Media,
    PaperSize,
    WaitUntil,
)
from ._utils import file_url, is_url
from ._wait import check_wait_options, settle, wait_for_conditions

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

    Set `cdp_url` to a browser-level `ws://` or `wss://` endpoint (the
    `webSocketDebuggerUrl` from the browser's `/json/version`) to borrow an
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
        # Give each capture a temporary browser context, so none sees another's
        # cookies or storage: always for a borrowed browser, and for the MCP
        # server's renderer
        self._isolated = cdp_url is not None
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
        invalid = "cdp_url must be a browser-level ws:// or wss:// URL"
        try:
            parsed = urlsplit(cdp_url)
            port = parsed.port
        except ValueError:
            raise ValueError(invalid) from None
        if parsed.scheme not in ("ws", "wss") or not parsed.hostname:
            raise ValueError(invalid)
        # For messages: the path, query and user info may hold a secret
        location = parsed.hostname if port is None else f"{parsed.hostname}:{port}"
        if "/devtools/page/" in parsed.path:
            raise ValueError(
                "cdp_url is the endpoint of a page, not the browser. Use the "
                "browser's, the webSocketDebuggerUrl from /json/version."
            )

        # WebSocket debug logs include the HTTP upgrade path and query string.
        logger = logging.Logger("nokap.remote_cdp", logging.CRITICAL + 1)
        self._cdp = SyncCDP(cdp_url, connect_timeout=timeout, logger=logger)
        self._resources.callback(self._cdp.close)
        try:
            self._cdp.connect()
        except Exception as error:
            reason = _connection_problem(error, timeout)
            raise ConnectionError_(
                f"Could not connect to the remote browser at {location}: {reason}"
            ) from None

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


def _connection_problem(error: Exception, timeout: float) -> str:
    """Say why a connection failed, without the messages, which may have the URL."""
    if isinstance(error, InvalidStatus):
        return f"the server answered HTTP {error.response.status_code}"
    if isinstance(error, (TimeoutError, FutureTimeoutError)):
        return f"no answer within {timeout:g}s"
    if isinstance(error, ConnectionRefusedError):
        return "the connection was refused"
    if isinstance(error, socket.gaierror):
        return "the host wasn't found"
    if isinstance(error, ssl.SSLError):
        return "the TLS handshake failed"
    return type(error).__name__


logger = logging.getLogger("nokap")

_WAIT_UNTIL = ("load", "domcontentloaded", "networkidle")

# Where the HTML of an `html=` capture is loaded from when it has no base URL
# (or a local one, on a remote renderer). The `.invalid` domain is reserved,
# so it can't be anyone's real site.
REMOTE_HTML_URL = "https://nokap.invalid/"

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
    strict: bool = False,
    vwidth: int = 992,
    vheight: int = 744,
    selector: str | list[str] | None = None,
    cliprect: tuple[float, float, float, float] | None = None,
    expand: int | tuple[int, int, int, int] = 0,
    wait_for: str | None = None,
    wait_until: WaitUntil = "load",
    wait_js: str | None = None,
    timeout: float = 30,
    delay: float = 0.2,
    zoom: float = 1,
    max_size: int | None = None,
    max_pixels: int | None = None,
    quality: int | None = None,
    useragent: str | None = None,
    # PDF-specific options
    page_size: PaperSize = "letter",
    margins: float | tuple[float, float, float, float] = 0.5,
    landscape: bool = False,
    print_background: bool = False,
    color_scheme: ColorScheme = "light",
    reduced_motion: bool = False,
    media: Media | None = None,
    background: str | None = None,
    block_network: bool = False,
    allow_urls: str | Sequence[str] | None = None,
    encoding: str = "utf-8",
    base_url: str | Path | None = ".",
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
    strict
        Raise `CaptureProblemError` if the capture has a problem of severity
        `"error"`, such as an uncaught script error or a blank image. Without
        it, problems are only reported in `Capture.diagnostics` and logged.
    quality
        JPEG or WebP quality, from 0 to 100. Ignored for PNG and PDF.
    encoding
        Character encoding to send `html` to the browser in, which it reports
        as `document.characterSet`.
    base_url
        What relative paths in `html` (to images, stylesheets, scripts or
        links) resolve against: a directory or file, or an http, https or
        `file:` URL. The page is loaded from there, so it has that origin.
        Defaults to the current directory. None resolves them against
        nothing, so they don't load. A remote renderer can't see local files,
        so it only uses an http or https `base_url`.

    The other options are as for `webshot()`.

    Returns
    -------
    Capture
        The output and its description.

    Raises
    ------
    PageLoadTimeout
        If the page doesn't load, or a wait condition doesn't hold, within
        `timeout`. The message names the condition.
    CaptureProblemError
        With `strict=True`, if the capture has a problem of severity `"error"`.
        No file is written.

    Examples
    --------
    ```python
    import nokap

    cap = nokap.capture(html="<h1>Hello</h1>", selector="h1", zoom=2)
    cap.width, cap.height  # the image size in pixels
    cap.data_url()  # "data:image/png;base64,..."
    ```
    """
    return _capture(
        url,
        html=html,
        file=file,
        format=format,
        renderer=renderer,
        strict=strict,
        vwidth=vwidth,
        vheight=vheight,
        selector=selector,
        cliprect=cliprect,
        expand=expand,
        wait_for=wait_for,
        wait_until=wait_until,
        wait_js=wait_js,
        timeout=timeout,
        delay=delay,
        zoom=zoom,
        max_size=max_size,
        max_pixels=max_pixels,
        quality=quality,
        useragent=useragent,
        page_size=page_size,
        margins=margins,
        landscape=landscape,
        print_background=print_background,
        color_scheme=color_scheme,
        reduced_motion=reduced_motion,
        media=media,
        background=background,
        block_network=block_network,
        allow_urls=allow_urls,
        encoding=encoding,
        base_url=base_url,
    )[0]


def _capture(
    url: str | Path | None = None,
    *,
    html: str | None = None,
    file: str | Path | None = None,
    format: str | None = None,
    renderer: Renderer | None = None,
    strict: bool = False,
    vwidth: int = 992,
    vheight: int = 744,
    selector: str | list[str] | None = None,
    cliprect: tuple[float, float, float, float] | None = None,
    expand: int | tuple[int, int, int, int] = 0,
    wait_for: str | None = None,
    wait_until: WaitUntil = "load",
    wait_js: str | None = None,
    timeout: float = 30,
    delay: float = 0.2,
    zoom: float = 1,
    max_size: int | None = None,
    max_pixels: int | None = None,
    quality: int | None = None,
    useragent: str | None = None,
    page_size: PaperSize = "letter",
    margins: float | tuple[float, float, float, float] = 0.5,
    landscape: bool = False,
    print_background: bool = False,
    color_scheme: ColorScheme = "light",
    reduced_motion: bool = False,
    media: Media | None = None,
    background: str | None = None,
    block_network: bool = False,
    allow_urls: str | Sequence[str] | None = None,
    encoding: str = "utf-8",
    base_url: str | Path | None = ".",
    inline: int | None = None,
    policy: Policy | None = None,
) -> tuple[Capture, Capture | None]:
    """
    `capture()`, and with `inline`, an image of the output to show a model.

    The image is a screenshot from the same tab, no bigger than `inline` pixels
    on its long edge (0 for no limit), and a WebP if it would be a big PNG. For
    a PDF, it's a preview of the first page.

    `policy` has limits of the caller's own (the MCP server's), which
    `block_network` and `allow_urls` add to.
    """
    if (url is None) == (html is None):
        raise ValueError("Give exactly one of 'url' and 'html'.")
    if quality is not None and not 0 <= quality <= 100:
        raise ValueError(f"'quality' must be from 0 to 100, not {quality}.")
    for name, limit in (("max_size", max_size), ("max_pixels", max_pixels)):
        if limit is not None and not limit > 0:
            raise ValueError(f"'{name}' must be a positive number, not {limit}.")
    if wait_until not in _WAIT_UNTIL:
        raise ValueError(
            f"'wait_until' must be 'load', 'domcontentloaded' or 'networkidle', "
            f"not {wait_until!r}."
        )
    if not timeout > 0:
        raise ValueError(f"'timeout' must be a positive number, not {timeout}.")
    if color_scheme not in ("light", "dark"):
        raise ValueError(
            f"'color_scheme' must be 'light' or 'dark', not {color_scheme!r}."
        )
    if media not in (None, "screen", "print"):
        raise ValueError(f"'media' must be 'screen' or 'print', not {media!r}.")
    policy = _policy(policy, block_network, allow_urls)
    out_file = None if file is None else Path(file).resolve()
    fmt = resolve_format(out_file, format)
    if (
        fmt == "jpeg"
        and background is not None
        and background.strip().lower() == "transparent"
    ):
        raise ValueError(_NO_JPEG_ALPHA.format(background=background))

    options: dict[str, Any] = {
        "renderer": renderer,
        "vwidth": vwidth,
        "vheight": vheight,
        "selector": selector,
        "cliprect": cliprect,
        "expand": expand,
        "wait_for": wait_for,
        "wait_until": wait_until,
        "wait_js": wait_js,
        "timeout": timeout,
        "delay": delay,
        "zoom": zoom,
        "max_size": max_size,
        "max_pixels": max_pixels,
        "quality": quality,
        "useragent": useragent,
        "page_size": page_size,
        "margins": margins,
        "landscape": landscape,
        "print_background": print_background,
        "color_scheme": color_scheme,
        "reduced_motion": reduced_motion,
        "media": media,
        "background": background,
        "inline": inline,
        "policy": policy,
    }
    remote = renderer is not None and renderer._remote
    if html is not None:
        page_url = None
        base = None if base_url is None else _base_url(base_url)
        if base is None:
            source, hint = REMOTE_HTML_URL, _NO_BASE_HINT
        elif remote and not base.startswith(("http:", "https:")):
            # A browser elsewhere can't see local files
            source, hint = REMOTE_HTML_URL, _REMOTE_HINT
        else:
            source, hint = base, _BASE_HINT.format(base=base)
        data, timing, diagnostics, image = _render(
            source,
            None,
            fmt,
            document=(html, encoding, hint),
            **options,
        )
    else:
        assert url is not None
        if remote:
            scheme = "" if isinstance(url, Path) else urlsplit(url).scheme.lower()
            if scheme not in ("http", "https", "data"):
                raise ValueError("Remote capture requires an HTTP, HTTPS, or data URL")
            page_url = str(url)
        elif isinstance(url, Path) or not is_url(str(url)):
            page_url = file_url(url)
        else:
            page_url = str(url)
        reason = None if policy is None else policy.check(page_url, page_url)
        if reason is not None:
            raise BlockedError(page_url, reason)
        data, timing, diagnostics, image = _render(page_url, page_url, fmt, **options)

    width, height = measure(data, fmt)
    result = Capture(
        data=data,
        format=fmt,
        width=width,
        height=height,
        url=page_url,
        timing=timing,
        diagnostics=diagnostics,
    )
    for diagnostic in diagnostics:
        logger.warning("%s", diagnostic, extra={"diagnostic": diagnostic})
    if strict and any(d.severity == "error" for d in diagnostics):
        raise CaptureProblemError(diagnostics, result)
    if out_file is not None:
        result = replace(result, path=result.save(out_file))
    if image is None:
        return result, None
    image_data, image_format = image
    image_width, image_height = measure(image_data, image_format)
    return result, Capture(
        data=image_data, format=image_format, width=image_width, height=image_height
    )


_NO_JPEG_ALPHA = (
    "JPEG has no transparency, so 'background' can't be {background!r}. "
    "Use PNG or WebP, or an opaque color."
)
_BASE_HINT = (
    "Relative paths in the HTML resolve against {base}. Set base_url= to "
    "where they're relative to."
)
_NO_BASE_HINT = (
    "With base_url=None, relative paths in the HTML have nothing to load "
    "from. Set base_url= to the directory or site they're relative to."
)
_REMOTE_HINT = (
    "Relative paths in HTML from a string have nothing to load from on a "
    "remote browser. Use URLs the browser can reach, put the resource in the "
    "HTML, or set base_url= to an http or https URL."
)


def _policy(
    policy: Policy | None,
    block_network: bool,
    allow_urls: str | Sequence[str] | None,
) -> Policy | None:
    """The limits on what a capture loads, or None if there are none."""
    own = Policy.of(block_network=block_network, allow_urls=allow_urls)
    if policy is not None:
        allowed = policy.allow_urls
        own = replace(
            policy,
            block_network=policy.block_network or own.block_network,
            allow_urls=own.allow_urls if allowed is None else allowed,
        )
    return own if own.restricts else None


def _base_url(base_url: str | Path) -> str:
    """The URL that relative paths in HTML resolve against, for `base_url`."""
    if isinstance(base_url, str):
        parts = urlsplit(base_url)
        scheme = parts.scheme.lower()
        if scheme in ("http", "https", "file"):
            return urlunsplit(parts._replace(path=parts.path or "/", fragment=""))
        # One letter is a Windows drive
        if len(scheme) > 1:
            raise ValueError(
                "'base_url' must be a path, or an http, https or file URL, "
                f"not {base_url!r}."
            )
    path = Path(base_url).resolve()
    url = file_url(path)
    # A directory's URL ends with a slash, or its own name would be dropped
    directory = path.is_dir() or str(base_url).endswith(("/", "\\"))
    if directory and not url.endswith("/"):
        url += "/"
    return url


def _render(
    url: str,
    page_url: str | None,
    fmt: CaptureFormat,
    *,
    renderer: Renderer | None,
    vwidth: int,
    vheight: int,
    selector: str | list[str] | None,
    cliprect: tuple[float, float, float, float] | None,
    expand: int | tuple[int, int, int, int],
    wait_for: str | None,
    wait_until: WaitUntil,
    wait_js: str | None,
    timeout: float,
    delay: float,
    zoom: float,
    max_size: int | None,
    max_pixels: int | None,
    quality: int | None,
    useragent: str | None,
    page_size: PaperSize,
    margins: float | tuple[float, float, float, float],
    landscape: bool,
    print_background: bool,
    color_scheme: ColorScheme,
    reduced_motion: bool,
    media: Media | None,
    background: str | None,
    inline: int | None,
    policy: Policy | None = None,
    document: tuple[str, str, str] | None = None,
) -> tuple[
    bytes,
    dict[str, float],
    tuple[Diagnostic, ...],
    tuple[bytes, ImageFormat] | None,
]:
    """
    Load `url` in a new tab and capture it; return the output, the timings,
    the problems noticed, and the image for a model that `inline` asks for.

    `page_url` is what to call the page in messages: `url`, or None when it's
    the HTML of an `html=` capture. With `document`, the HTML, its encoding
    and a hint for its relative paths that don't load, the tab gets that HTML
    from `url` instead of fetching it. `policy` limits what the tab loads.
    """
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
            session = Session(
                cdp, width=vwidth, height=vheight, isolated=owner._isolated
            )
            break
        except (ConnectionError_, ChromeStartError, OSError):
            if renderer is not None or attempt == _MAX_RETRIES:
                raise
            # Connection stale or Chrome slow to start (reset and retry)
            close()
            attempt += 1
    lap("launch")

    try:
        check_wait_options(session, wait_for, wait_js)
        if useragent:
            session.set_user_agent(useragent)
        # Set both, so the page doesn't get the system's
        motion = "reduce" if reduced_motion else "no-preference"
        session.emulate_media(
            media or "",
            {"prefers-color-scheme": color_scheme, "prefers-reduced-motion": motion},
        )
        if background is not None:
            rgba = session.parse_color(background)
            if rgba is None:
                raise ValueError(
                    f"'background' must be a CSS color, not {background!r}."
                )
            if fmt == "jpeg" and rgba[3] < 255:
                raise ValueError(_NO_JPEG_ALPHA.format(background=background))
            session.set_background(rgba)
        if document is not None:
            html, encoding, hint = document
            session.monitor.html_url = url
            session.monitor.html_hint = hint
            # Only nokap's own URL has nothing else to load
            session.serve_html(
                url, html, encoding=encoding, whole_origin=url == REMOTE_HTML_URL
            )
        if policy is not None:
            session.restrict(policy, None if document is not None else url)

        # One budget for loading and every wait; `delay` comes on top
        deadline = time.monotonic() + timeout
        try:
            session.navigate(url, timeout=timeout, wait_until=wait_until)
        except PageLoadTimeout as error:
            if page_url == url:
                raise
            # Name the HTML, not its base URL
            raise PageLoadTimeout(page_url, timeout, error.condition) from None
        lap("navigate")

        wait_for_conditions(
            session,
            wait_for=wait_for,
            wait_js=wait_js,
            deadline=deadline,
            timeout=timeout,
            url=page_url,
        )
        settle(session, deadline)
        if delay > 0:
            time.sleep(delay)
        lap("wait")

        # 0 is no limit for the image shown inline
        inline_size = inline or None
        image: tuple[bytes, ImageFormat] | None = None
        element = cliprect is not None or (selector is not None and selector != "html")
        if fmt != "pdf":
            clip = screenshot_clip(session, selector, cliprect, expand, zoom)
            data = shoot(session, clip, fmt, quality, max_size, max_pixels)
            check_blank(session, data, fmt, *measure(data, fmt))
            lap("capture")
            if inline is not None:
                image = inline_image(session, clip, fmt, data, quality, inline_size)
                lap("inline")
            return data, timing, tuple(session.diagnostics), image

        if element:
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
        if inline is not None:
            image = pdf_preview(
                session,
                element=element,
                selector=selector,
                cliprect=cliprect,
                expand=expand,
                page_size=page_size,
                margins=margins,
                landscape=landscape,
                max_size=inline_size,
                media=media or "print",
            )
            lap("inline")
        return data, timing, tuple(session.diagnostics), image
    finally:
        session.close()


def webshot(
    url: str | Path,
    file: str | Path = "webshot.png",
    *,
    renderer: Renderer | None = None,
    strict: bool = False,
    vwidth: int = 992,
    vheight: int = 744,
    selector: str | list[str] | None = None,
    cliprect: tuple[float, float, float, float] | None = None,
    expand: int | tuple[int, int, int, int] = 0,
    wait_for: str | None = None,
    wait_until: WaitUntil = "load",
    wait_js: str | None = None,
    timeout: float = 30,
    delay: float = 0.2,
    zoom: float = 1,
    max_size: int | None = None,
    max_pixels: int | None = None,
    quality: int | None = None,
    useragent: str | None = None,
    # PDF-specific options (only used when file ends with .pdf)
    page_size: PaperSize = "letter",
    margins: float | tuple[float, float, float, float] = 0.5,
    landscape: bool = False,
    print_background: bool = False,
    color_scheme: ColorScheme = "light",
    reduced_motion: bool = False,
    media: Media | None = None,
    background: str | None = None,
    block_network: bool = False,
    allow_urls: str | Sequence[str] | None = None,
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
    strict
        Raise `CaptureProblemError`, and write no file, if the capture has a
        problem of severity `"error"` (an uncaught script error, a failed
        request for one of the page's own resources, a blank image, or an
        element with no size). Problems are always logged as warnings on the
        `nokap` logger.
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
    wait_for
        CSS selector to wait for, after the page loads, until it matches a
        visible element.
    wait_until
        What counts as loaded: `"load"` (the load event, the default),
        `"domcontentloaded"` (the HTML is parsed, before images and other
        resources finish) or `"networkidle"` (the load event, then 500 ms
        without network requests).
    wait_js
        JavaScript expression to wait for, after the page loads, until it is
        truthy. A Promise is awaited. An expression that throws counts as
        falsy, and is tried again.
    timeout
        Seconds allowed for loading and every wait together. When they run
        out, `PageLoadTimeout` says which condition didn't hold. `delay` is
        on top of this.
    delay
        Seconds to wait before capturing, after the page has loaded, the wait
        conditions hold, and the fonts and final frame are drawn.
    zoom
        Zoom/scale factor for raster images (PNG, JPEG, WebP). Values > 1
        produce higher resolution images. Ignored for PDF output since PDFs
        are vector format and always render at full resolution.
    max_size
        Largest width or height of the image, in pixels. Chrome draws a bigger
        image smaller, keeping its proportions, so text stays sharp. About
        1568 suits an image for a vision model. Ignored for PDF output.
    max_pixels
        Largest area of the image (width times height), in pixels, applied as
        for `max_size`. Ignored for PDF output.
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
    color_scheme
        `"light"` or `"dark"`: the color scheme the page's
        `prefers-color-scheme` media queries see. It's light unless set, rather
        than the system's, so captures look the same on every machine.
    reduced_motion
        Tell the page that the user prefers reduced motion (its
        `prefers-reduced-motion: reduce` media queries match), which turns
        off animations on many sites. Without it, they see no preference, rather
        than the system's.
    media
        `"screen"` or `"print"`: the CSS media type to draw with. None draws
        images with screen styles and PDFs with print styles.
    background
        A CSS color (such as `"#f4f4f4"` or `"rebeccapurple"`) to draw where
        the page has no background of its own, instead of white.
        `"transparent"` leaves those pixels transparent in a PNG or WebP;
        JPEG can't be transparent. Backgrounds the page sets still draw.
    block_network
        Fail every request the page makes, except for `data:` and `blob:`
        URLs: its images, stylesheets, scripts, fonts, frames and fetches,
        from the network and from local files alike. The page itself still
        loads. Each blocked request is noted in the diagnostics, as a
        `"blocked"` warning. Use it to render HTML you don't trust, or for
        captures that can't depend on the network.
    allow_urls
        Glob patterns for what may load besides the page, with everything else
        blocked as for `block_network`. A pattern with `://`, such as
        `"https://cdn.example.com/*"`, is matched against the whole URL, and
        any other, such as `"*.example.com"` or `"localhost:8000"`, against
        the host (or host and port). Frames, redirects and navigations are
        checked as well as resources. A page from a URL that doesn't match is
        still loaded, since it's the one asked for.

    WebSocket connections and the requests of shared workers aren't checked.
    With `block_network` (and no `allow_urls`), a page that isn't loaded from
    the network is also taken offline, which stops WebSockets too.

    Returns
    -------
    Path
        The absolute path to the output file.

    Raises
    ------
    PageLoadTimeout
        If the page doesn't load, or a wait condition doesn't hold, within
        `timeout`.
    CaptureProblemError
        With `strict=True`, if the capture has a problem of severity `"error"`.
    BlockedError
        If the page redirects to a URL that `block_network` or `allow_urls`
        doesn't allow.
    """
    return _written(
        capture(
            url,
            file=file,
            renderer=renderer,
            strict=strict,
            vwidth=vwidth,
            vheight=vheight,
            selector=selector,
            cliprect=cliprect,
            expand=expand,
            wait_for=wait_for,
            wait_until=wait_until,
            wait_js=wait_js,
            timeout=timeout,
            delay=delay,
            zoom=zoom,
            max_size=max_size,
            max_pixels=max_pixels,
            quality=quality,
            useragent=useragent,
            page_size=page_size,
            margins=margins,
            landscape=landscape,
            print_background=print_background,
            color_scheme=color_scheme,
            reduced_motion=reduced_motion,
            media=media,
            background=background,
            block_network=block_network,
            allow_urls=allow_urls,
        )
    )


def from_html(
    html: str,
    file: str | Path = "webshot.png",
    *,
    selector: str | list[str] | None = "html",
    encoding: str = "utf-8",
    base_url: str | Path | None = ".",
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
        Character encoding to send the HTML to the browser in.
    base_url
        What relative paths in the HTML resolve against: a directory or file,
        or an http, https or `file:` URL. Defaults to the current directory.
        None resolves them against nothing, so they don't load. A remote
        renderer only uses an http or https `base_url`.
    renderer
        Renderer to borrow for this capture. If None, use the shared default.
        This function does not close an explicit renderer.
    **kwargs
        Additional arguments passed to `webshot()` (e.g., zoom, expand,
        wait_for, delay, strict, vwidth, vheight, quality).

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
            base_url=base_url,
            renderer=renderer,
            **kwargs,
        )
    )


# The options `from_html()` passes on, which are those of `webshot()`
_WEBSHOT_OPTIONS = set(inspect.signature(webshot).parameters) - {"url", "file"}


def _written(result: Capture) -> Path:
    assert result.path is not None
    return result.path
