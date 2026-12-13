from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ._capture import Capture
    from ._diagnostics import Diagnostic


class NokapError(Exception):
    """Base exception for all nokap errors."""


class ChromeNotFoundError(NokapError):
    """Raised when Chrome/Chromium cannot be found on the system."""

    def __init__(self, message: str | None = None) -> None:
        super().__init__(
            message
            or (
                "Chrome/Chromium not found. Install Chrome, run `nokap install-chrome` "
                "to download chrome-headless-shell, or set the CHROME_PATH environment "
                "variable to the Chrome executable path."
            )
        )


class ChromeStartError(NokapError):
    """Raised when Chrome fails to start or report its DevTools URL."""

    def __init__(self, message: str, stderr: str = "") -> None:
        detail = f"\nChrome stderr: {stderr[:500]}" if stderr else ""
        super().__init__(f"{message}{detail}")
        self.stderr = stderr


class ConnectionError_(NokapError):
    """Raised when the CDP WebSocket connection fails or drops."""

    def __init__(self, message: str = "CDP WebSocket connection failed") -> None:
        super().__init__(message)


class NavigationError(NokapError):
    """Raised when page navigation fails."""

    def __init__(self, url: str, reason: str = "") -> None:
        msg = f"Navigation failed for {url!r}"
        if reason:
            msg += f": {reason}"
        super().__init__(msg)
        self.url = url
        self.reason = reason


class BlockedError(NokapError):
    """
    Raised when a safety setting stops a capture: `block_network` or
    `allow_urls` in nokap, or the limits of the MCP server.

    `target` is the URL (or the file to write) that isn't allowed, and
    `reason` says why, such as "the network is blocked".
    """

    def __init__(self, target: str, reason: str, action: str = "load") -> None:
        super().__init__(f"Can't {action} {target!r}: {reason}.")
        self.target = target
        self.reason = reason


class PageLoadTimeout(NokapError):
    """
    Raised when a page doesn't load, or a wait condition doesn't hold, in time.

    `condition` says what was being waited for, such as "the page to load" or
    "wait_for='#chart' to match a visible element". `url` is None for HTML.
    """

    def __init__(
        self, url: str | None, timeout: float, condition: str = "the page to load"
    ) -> None:
        message = f"Timed out after {timeout:g}s waiting for {condition}"
        if url is not None:
            message += f": {url!r}"
        super().__init__(message)
        self.url = url
        self.timeout = timeout
        self.condition = condition


class SelectorError(NokapError):
    """
    Raised when a CSS selector matches no elements, or only one with no size.
    """

    def __init__(self, selector: str, message: str | None = None) -> None:
        super().__init__(message or f"No element matches selector: {selector!r}")
        self.selector = selector


class CaptureProblemError(NokapError):
    """
    Raised with `strict=True` when a capture has a problem of severity "error".

    `diagnostics` has every problem found, warnings included, and `capture` is
    the result, so the image is still there to look at. No file is written.
    """

    def __init__(self, diagnostics: tuple[Diagnostic, ...], capture: Capture) -> None:
        errors = [d for d in diagnostics if d.severity == "error"]
        count = "1 problem" if len(errors) == 1 else f"{len(errors)} problems"
        lines = "".join(f"\n  - {d}" for d in errors)
        super().__init__(f"The capture has {count}:{lines}")
        self.diagnostics = diagnostics
        self.capture = capture


class CDPError(NokapError):
    """Error returned by the Chrome DevTools Protocol."""

    def __init__(self, message: str, error_data: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.error_data = error_data or {}
