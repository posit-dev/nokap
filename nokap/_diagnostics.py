from __future__ import annotations

import dataclasses
import json
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal
from urllib.parse import urlsplit

from ._errors import SelectorError

if TYPE_CHECKING:
    from ._cdp import Listener, SyncCDP
    from ._pipe import SyncPipeCDP
    from ._session import Session
    from ._types import ClipRect

Severity = Literal["error", "warning"]

# At most this many problems are kept for one capture; the rest are counted
_LIMIT = 50

# Console message types worth reporting, and how they're named
_CONSOLE_TYPES = {
    "warning": "console.warn",
    "error": "console.error",
    "assert": "console.assert",
}

# Seconds without requests that count as an idle network
NETWORK_QUIET = 0.5


@dataclass(frozen=True)
class Diagnostic:
    """
    A problem noticed while capturing a page.

    Attributes
    ----------
    kind
        What it's about: `"exception"` (an uncaught JavaScript error),
        `"console"` (a console warning or error), `"request"` (a request that
        failed or got a 4xx or 5xx response), `"font"` (a web font that didn't
        load), `"blocked"` (a request that `block_network`, `allow_urls` or
        the MCP server's limits stopped), `"selector"` (the selected element
        has no size), `"blank"` (the image is a single color) or `"limit"`
        (more problems than were kept).
    severity
        `"error"` when the capture is probably wrong, or `"warning"` when it
        may well be fine. Only errors make `strict=True` raise.
    message
        What happened.
    hint
        What might fix it, when nokap has a suggestion.
    url
        The script or resource involved, if any. None for the HTML of an
        `html=` capture.
    line
        The line in `url` (or in the HTML), counting from 1, if known.
    """

    kind: str
    severity: Severity
    message: str
    hint: str | None = None
    url: str | None = None
    line: int | None = None

    def __str__(self) -> str:
        return self.message if self.hint is None else f"{self.message} {self.hint}"

    def to_dict(self) -> dict[str, Any]:
        """A JSON-ready form of the diagnostic."""
        return dataclasses.asdict(self)


class PageMonitor:
    """
    Follow one tab's events: how far it has loaded, its network activity and
    anything that went wrong.

    The listeners run on the connection's receiving thread, and the waits on the
    caller's, so the state is guarded by a condition variable.

    Parameters
    ----------
    cdp
        The connection the tab's session is on.
    session_id
        The tab's session; events from other tabs are ignored.
    target_id
        The tab's target, whose ID is also that of its main frame.
    """

    def __init__(
        self, cdp: SyncCDP | SyncPipeCDP, session_id: str, target_id: str
    ) -> None:
        self._cdp = cdp
        self._session_id = session_id
        self._frame_id = target_id
        self._changed = threading.Condition()
        self._lifecycle: set[tuple[str, str]] = set()  # (loaderId, event name)
        # The load of the main frame's document, once it has one
        self._loader: str | None = None
        self._open: dict[str, str] = {}  # in-flight requestId -> URL
        self._frames: dict[str, str] = {}  # in-flight requestId -> frameId
        self._requests: dict[str, tuple[str, str]] = {}  # requestId -> (URL, type)
        self._last_request = time.monotonic()
        self._problems: list[Diagnostic] = []
        self._seen: set[Diagnostic] = set()
        self._dropped = 0
        self._blocked: dict[str, str] = {}  # URL -> why it was blocked
        # The page's URL, after any redirects, for telling its own resources apart
        self.document_url: str | None = None
        # Where the HTML of an `html=` capture is loaded from (its base URL, or
        # nokap's own URL), named "the HTML" in messages
        self.html_url: str | None = None
        # What to say about a resource next to it that doesn't load
        self.html_hint: str | None = None
        listeners = {
            "Page.lifecycleEvent": self._on_lifecycle,
            "Page.frameNavigated": self._on_frame_navigated,
            "Page.frameDetached": self._on_frame_detached,
            "Network.requestWillBeSent": self._on_request,
            "Network.responseReceived": self._on_response,
            "Network.loadingFinished": self._on_finished,
            "Network.loadingFailed": self._on_failed,
            "Runtime.consoleAPICalled": self._on_console,
            "Runtime.exceptionThrown": self._on_exception,
        }
        self._listeners = {
            event: _guarded(listener) for event, listener in listeners.items()
        }
        for event, listener in self._listeners.items():
            cdp.on(event, listener, session_id=session_id)

    def close(self) -> None:
        """Stop listening."""
        for event, listener in self._listeners.items():
            self._cdp.off(event, listener, session_id=self._session_id)

    # -- Loading ------------------------------------------------------------

    def navigating(self, url: str) -> None:
        """Note the document about to be loaded into the main frame."""
        with self._changed:
            self.document_url = url
            self._loader = None

    def wait_lifecycle(self, loader_id: str, name: str, deadline: float) -> bool:
        """
        Wait for a lifecycle event (`"load"`, `"DOMContentLoaded"`) of a load,
        or of the one that replaced it: a page that goes to another before
        it has loaded never fires its own.
        """

        def happened() -> bool:
            loaders = {loader_id, self._loader or loader_id}
            return any((loader, name) in self._lifecycle for loader in loaders)

        with self._changed:
            return self._changed.wait_for(
                happened, timeout=max(0, deadline - time.monotonic())
            )

    def wait_network_idle(self, deadline: float) -> bool:
        """Wait until no request has been open for `NETWORK_QUIET` seconds."""
        with self._changed:
            while True:
                now = time.monotonic()
                quiet_at = self._last_request + NETWORK_QUIET
                if not self._open and now >= quiet_at:
                    return True
                if now >= deadline:
                    return False
                wake = deadline if self._open else min(quiet_at, deadline)
                self._changed.wait(timeout=wake - now)

    def open_requests(self) -> list[str]:
        """The URLs of the requests still open."""
        with self._changed:
            return list(self._open.values())

    # -- Problems -----------------------------------------------------------

    def add(self, diagnostic: Diagnostic) -> None:
        """Record a problem, unless it's a repeat."""
        with self._changed:
            if diagnostic in self._seen:
                return
            if len(self._problems) >= _LIMIT:
                self._dropped += 1
                return
            self._seen.add(diagnostic)
            self._problems.append(diagnostic)

    def diagnostics(self) -> list[Diagnostic]:
        """The problems so far, in the order they happened."""
        with self._changed:
            problems = list(self._problems)
            if self._dropped:
                problems.append(
                    Diagnostic(
                        "limit",
                        "warning",
                        f"{self._dropped} more problems weren't recorded.",
                    )
                )
            return problems

    def blocked(self, url: str, reason: str) -> None:
        """Note a request that a safety setting stopped, and why."""
        with self._changed:
            self._blocked[url] = reason
        # Chrome asks for the favicon itself
        if urlsplit(url).path != "/favicon.ico":
            message = f"Blocked {url}: {reason}."
            self.add(Diagnostic("blocked", "warning", message, url=url))

    def block_reason(self, url: str) -> tuple[str, str] | None:
        """
        The URL that was blocked and why: `url` itself, if it was, or else the
        last one (where `url` redirected to, for the page), or None.
        """
        with self._changed:
            if url in self._blocked:
                return url, self._blocked[url]
            if self._blocked:
                return next(reversed(self._blocked.items()))
            return None

    def where(self, url: str | None, line: int | None) -> str:
        """Describe a place in a script, such as "the HTML, line 6"."""
        name = "the HTML" if url is not None and url == self.html_url else url
        if not name:
            return ""
        return name if line is None else f"{name}, line {line}"

    def _url(self, url: str | None) -> str | None:
        """`url`, or None for the HTML of an `html=` capture."""
        return None if not url or url == self.html_url else url

    # -- Listeners ----------------------------------------------------------

    def _on_lifecycle(self, params: dict[str, Any]) -> None:
        with self._changed:
            self._lifecycle.add((params.get("loaderId", ""), params.get("name", "")))
            self._changed.notify_all()

    def _on_request(self, params: dict[str, Any]) -> None:
        request_id = params.get("requestId", "")
        url = params.get("request", {}).get("url", "")
        with self._changed:
            self._requests[request_id] = (url, params.get("type", "Other"))
            # A redirect reuses the ID, so the request stays open
            self._open[request_id] = url
            self._frames[request_id] = params.get("frameId", "")
            self._last_request = time.monotonic()
            self._changed.notify_all()

    def _on_frame_navigated(self, params: dict[str, Any]) -> None:
        frame = params.get("frame", {})
        if frame.get("id") == self._frame_id and frame.get("loaderId"):
            with self._changed:
                self._loader = frame["loaderId"]
                self._changed.notify_all()

    def _on_frame_detached(self, params: dict[str, Any]) -> None:
        # A frame that moves to a process of its own (a frame from another
        # site) finishes loading there, so its requests never finish here
        frame_id = params.get("frameId")
        with self._changed:
            gone = [rid for rid in self._open if self._frames.get(rid) == frame_id]
        for request_id in gone:
            self._done(request_id)

    def _done(self, request_id: str) -> None:
        with self._changed:
            self._frames.pop(request_id, None)
            if self._open.pop(request_id, None) is not None:
                self._last_request = time.monotonic()
                self._changed.notify_all()

    def _on_finished(self, params: dict[str, Any]) -> None:
        self._done(params.get("requestId", ""))

    def _on_response(self, params: dict[str, Any]) -> None:
        response = params.get("response", {})
        status = response.get("status", 0)
        url = response.get("url", "")
        if params.get("type") == "Document" and params.get("frameId") == self._frame_id:
            # The page itself, after any redirects
            with self._changed:
                self.document_url = url
            if status >= 400:
                text = response.get("statusText") or ""
                self.add(
                    Diagnostic(
                        "request",
                        "error",
                        f"The page returned HTTP {status} {text}".rstrip() + ".",
                        url=self._url(url),
                    )
                )
            return
        if status >= 400:
            self._request_problem(url, f"HTTP {status}")

    def _on_failed(self, params: dict[str, Any]) -> None:
        request_id = params.get("requestId", "")
        self._done(request_id)
        if params.get("canceled"):
            return
        with self._changed:
            url = self._requests.get(request_id, ("", ""))[0]
            if url in self._blocked:
                # Reported when it was blocked
                return
        reason = params.get("errorText") or "failed"
        if params.get("blockedReason"):
            reason += f", blocked: {params['blockedReason']}"
        self._request_problem(url, reason)

    def _request_problem(self, url: str, reason: str) -> None:
        if not url or url.startswith(("data:", "blob:", "about:")):
            return
        # Chrome asks for the favicon itself, and it isn't drawn on the page
        if urlsplit(url).path == "/favicon.ico":
            return
        hint = None
        if self.html_url is not None and url.startswith(
            self.html_url.rsplit("/", 1)[0] + "/"
        ):
            hint = self.html_hint
        # The page's own resources matter; third-party ones may well not
        severity: Severity = "error" if self._same_origin(url) else "warning"
        self.add(
            Diagnostic(
                "request",
                severity,
                f"Couldn't load {url} ({reason}).",
                hint=hint,
                url=url,
            )
        )

    def _same_origin(self, url: str) -> bool:
        if self.document_url is None:
            return False
        page, other = urlsplit(self.document_url), urlsplit(url)
        return (page.scheme, page.netloc) == (other.scheme, other.netloc)

    def _on_console(self, params: dict[str, Any]) -> None:
        name = _CONSOLE_TYPES.get(params.get("type", ""))
        if name is None:
            return
        text = " ".join(_console_value(arg) for arg in params.get("args", []))
        if len(text) > 500:
            text = text[:500] + "…"
        frames = params.get("stackTrace", {}).get("callFrames", [])
        url = frames[0].get("url") if frames else None
        line = frames[0].get("lineNumber", -1) + 1 if frames else None
        place = self.where(url, line)
        message = f"{name}: {text}" + (f" ({place})" if place else "")
        self.add(
            Diagnostic("console", "warning", message, url=self._url(url), line=line)
        )

    def _on_exception(self, params: dict[str, Any]) -> None:
        details = params.get("exceptionDetails", {})
        exception = details.get("exception", {})
        description = exception.get("description")
        if description is None and "value" in exception:
            description = _console_value(exception)
        text = details.get("text") or "Uncaught"
        # The description starts with the error and its message, then the stack
        first = (description or "").split("\n", 1)[0]
        message = f"{text} {first}" if first and first not in text else text
        url = details.get("url")
        line = details.get("lineNumber")
        if not url:
            frames = details.get("stackTrace", {}).get("callFrames", [])
            if frames:
                url, line = frames[0].get("url"), frames[0].get("lineNumber")
        line = None if line is None else line + 1
        place = self.where(url, line)
        if place:
            message += f" ({place})"
        self.add(
            Diagnostic("exception", "error", message, url=self._url(url), line=line)
        )


LATE_CONTENT_HINT = (
    "If it's drawn after the page loads, wait for it with wait_for=, wait_js= "
    "or wait_until='networkidle'."
)


def check_element_size(
    session: Session, selector: str | list[str], bounds: ClipRect, clip: ClipRect
) -> None:
    """
    Check that the selected element has a size.

    `bounds` is the element's box and `clip` the region to capture, which
    `expand` may have made bigger.

    Raises
    ------
    SelectorError
        If there's nothing to capture at all.
    """
    name = selector if isinstance(selector, str) else ", ".join(selector)
    if bounds.width > 0 and bounds.height > 0:
        return
    size = f"{bounds.width:g} × {bounds.height:g} px"
    if clip.width <= 0 or clip.height <= 0:
        raise SelectorError(
            name,
            f"The element matching {name!r} has no size ({size}), so there's "
            f"nothing to capture. {LATE_CONTENT_HINT}",
        )
    session.report(
        Diagnostic(
            "selector",
            "error",
            f"The element matching {name!r} has no size ({size}); only the "
            "padding from expand= was captured.",
            hint=LATE_CONTENT_HINT,
        )
    )


def _console_value(arg: dict[str, Any]) -> str:
    """A console argument (a CDP RemoteObject) as text."""
    if "value" in arg:
        value = arg["value"]
        return value if isinstance(value, str) else json.dumps(value)
    if "unserializableValue" in arg:
        return str(arg["unserializableValue"])
    return str(arg.get("description", arg.get("type", "")))


def _guarded(listener: Callable[[dict[str, Any]], None]) -> Listener:
    """
    `listener`, made safe to run on the receiving thread.

    An exception there would stop the connection reading, so a malformed event
    is dropped instead.
    """

    def guarded(params: dict[str, Any]) -> None:
        try:
            listener(params)
        except Exception:
            pass

    return guarded
