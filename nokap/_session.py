from __future__ import annotations

import asyncio
import base64
import codecs
import json
import re
import threading
import time
from collections.abc import Callable
from concurrent.futures import TimeoutError as FutureTimeoutError
from typing import Any
from urllib.parse import urlsplit

from ._cdp import SyncCDP
from ._diagnostics import Diagnostic, PageMonitor
from ._errors import BlockedError, NavigationError, PageLoadTimeout, SelectorError
from ._pipe import SyncPipeCDP
from ._policy import Policy
from ._types import ClipRect, WaitUntil

# What a CDP command can raise when the reply doesn't come in time
COMMAND_TIMEOUTS = (TimeoutError, FutureTimeoutError, asyncio.TimeoutError)


class Session:
    """
    A CDP session representing a single browser tab.

    Provides methods for navigation, viewport control, JavaScript evaluation,
    and DOM queries needed for screenshot capture.

    Parameters
    ----------
    cdp
        The SyncCDP connection to use.
    width
        Initial viewport width in pixels.
    height
        Initial viewport height in pixels.
    isolated
        Create the tab inside a temporary browser context that is disposed when
        the session closes or the CDP client disconnects.
    """

    def __init__(
        self,
        cdp: SyncCDP | SyncPipeCDP,
        width: int = 992,
        height: int = 744,
        *,
        isolated: bool = False,
    ) -> None:
        self._cdp = cdp
        self._session_id: str | None = None
        self._target_id: str | None = None
        self._context_id: str | None = None
        self._width = width
        self._height = height
        self._device_scale_factor = 1.0
        self._closed = False
        self._monitor: PageMonitor | None = None
        # The listeners to remove on closing: (event, listener, session ID)
        self._listeners: list[tuple[str, Callable[[dict[str, Any]], None], str]] = []
        self._served: _Served | None = None
        self._policy: Policy | None = None
        self._document: str | None = None
        self._media_features: list[dict[str, str]] = []

        try:
            if isolated:
                result = self._cdp.send(
                    "Target.createBrowserContext", {"disposeOnDetach": True}
                )
                self._context_id = result["browserContextId"]
            self._create()
        except BaseException:
            # Don't leave a half-made tab or context behind
            self.close()
            raise

    def _create(self) -> None:
        """Create a new target (tab) and attach to it."""
        # Create a new blank tab
        params = {"url": "about:blank"}
        if self._context_id is not None:
            params["browserContextId"] = self._context_id
        result = self._cdp.send("Target.createTarget", params)
        target_id: str = result["targetId"]
        self._target_id = target_id

        # Attach to the target with flatten mode (session messages on same WS)
        result = self._cdp.send(
            "Target.attachToTarget",
            {"targetId": target_id, "flatten": True},
        )
        session_id: str = result["sessionId"]
        self._session_id = session_id

        # Listen before enabling the domains, so no event is missed
        self._monitor = PageMonitor(self._cdp, session_id, target_id)

        # Enable required domains
        self._send("Page.enable")
        self._send("Page.setLifecycleEventsEnabled", {"enabled": True})
        self._send("DOM.enable")
        self._send("Runtime.enable")
        self._send("Network.enable")

        # A tab that isn't the browser's frontmost gets no animation frames
        # (in full Chrome), and its timers are throttled. Emulating focus keeps
        # every tab drawing, so concurrent captures each make progress.
        self._send("Emulation.setFocusEmulationEnabled", {"enabled": True})

        # Set viewport
        self.set_viewport(self._width, self._height)

    @property
    def monitor(self) -> PageMonitor:
        """What this tab has done so far: its loading, requests and problems."""
        assert self._monitor is not None
        return self._monitor

    def _send(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        """Send a command scoped to this session."""
        return self._cdp.send(
            method, params, session_id=self._session_id, timeout=timeout
        )

    def navigate(
        self, url: str, timeout: float = 30.0, wait_until: WaitUntil = "load"
    ) -> None:
        """
        Navigate to a URL and wait for the page to load.

        Parameters
        ----------
        url
            The URL to navigate to.
        timeout
            Maximum seconds to wait for the page to load.
        wait_until
            `"load"` waits for the load event, `"domcontentloaded"` for the
            DOMContentLoaded event, and `"networkidle"` for the load event and
            then half a second without network requests.

        Raises
        ------
        PageLoadTimeout
            If the page doesn't get there in time.
        """
        display_url = "data:<inline HTML>" if url.startswith("data:") else url
        deadline = time.monotonic() + timeout
        self.monitor.navigating(url)
        try:
            # Chrome replies once the response has arrived, which can be slow
            result = self._send("Page.navigate", {"url": url}, timeout=timeout)
        except COMMAND_TIMEOUTS:
            raise PageLoadTimeout(display_url, timeout) from None
        if "errorText" in result:
            blocked = self.monitor.block_reason(url)
            if blocked is not None and "BLOCKED_BY_CLIENT" in result["errorText"]:
                target, reason = blocked
                if target != url:
                    reason = f"it led to {target}, and {reason}"
                raise BlockedError(display_url, reason)
            raise NavigationError(display_url, result["errorText"])
        loader_id = result.get("loaderId", "")

        if wait_until == "domcontentloaded":
            if not self.monitor.wait_lifecycle(loader_id, "DOMContentLoaded", deadline):
                raise PageLoadTimeout(
                    display_url, timeout, "the DOMContentLoaded event"
                )
            return
        if not self.monitor.wait_lifecycle(loader_id, "load", deadline):
            raise PageLoadTimeout(display_url, timeout)
        if wait_until == "networkidle" and not self.monitor.wait_network_idle(deadline):
            raise PageLoadTimeout(
                display_url, timeout, _idle_condition(self.monitor.open_requests())
            )

    def serve_html(
        self,
        url: str,
        html: str,
        *,
        encoding: str = "utf-8",
        whole_origin: bool = False,
    ) -> None:
        """
        Answer this tab's requests for `url` with `html`, and with
        `whole_origin`, any others on its origin with a 404.

        This is how the tab loads HTML that has no file, at any URL, including
        a `file:` one. Relative paths in it resolve against `url`, and the rest
        of its requests go out as usual. Unlike a `data:` URL, it isn't limited
        to 2 MB, and the page has a real origin, so storage and cookies work.
        Call it before navigating to `url`.
        """
        # Python's name for it, as a label browsers know (euc_jp is euc-jp)
        charset = codecs.lookup(encoding).name.replace("_", "-")
        body = base64.b64encode(html.encode(encoding)).decode("ascii")
        self._served = _Served(url, body, charset, whole_origin)
        self._intercept()

    def restrict(self, policy: Policy, document: str | None = None) -> None:
        """
        Fail the requests that `policy` doesn't allow, from this tab and from
        its frames and workers, and note each in `diagnostics`. `document` is
        the page asked for, if it's loaded rather than served. Call it before
        navigating.

        With nothing but the page allowed, the tab is also taken offline when
        the page doesn't come from the network, which stops the WebSocket
        connections that requests can't be checked for.
        """
        self._policy = policy
        self._document = document
        # Frames from other sites, and workers, have targets of their own,
        # which wait for their requests to be checked before they start
        self._listen("Target.attachedToTarget", self._on_attached, self._session())
        self._send("Target.setAutoAttach", _AUTO_ATTACH)
        page = document or ""
        if policy.offline and not page.startswith(("http:", "https:")):
            self._send("Network.emulateNetworkConditions", _OFFLINE)
        self._intercept()

    def _session(self) -> str:
        assert self._session_id is not None
        return self._session_id

    def _listen(
        self, event: str, listener: Callable[[dict[str, Any]], None], session_id: str
    ) -> None:
        if self._closed:
            return
        self._listeners.append((event, listener, session_id))
        self._cdp.on(event, listener, session_id=session_id)

    def _intercept(self, session_id: str | None = None) -> None:
        """Pause the requests to serve or check, in this tab or a target of it."""
        session_id = session_id or self._session()
        if not any(
            event == "Fetch.requestPaused" and listening == session_id
            for event, _, listening in self._listeners
        ):
            self._listen("Fetch.requestPaused", self._on_paused(session_id), session_id)
        if self._policy is not None:
            pattern = "*"
        else:
            assert self._served is not None
            pattern = self._served.pattern
        self._cdp.send(
            "Fetch.enable",
            {"patterns": [{"urlPattern": pattern}]},
            session_id=session_id,
        )

    def _on_paused(self, session_id: str) -> Callable[[dict[str, Any]], None]:
        def on_paused(params: dict[str, Any]) -> None:
            # Listeners can't wait for a reply, so answer from another thread
            threading.Thread(
                target=self._answer, args=(session_id, params), daemon=True
            ).start()

        return on_paused

    def _answer(self, session_id: str, params: dict[str, Any]) -> None:
        """Serve, block or continue a paused request."""
        request_id = params["requestId"]
        url = params["request"]["url"]
        method, reply = "Fetch.continueRequest", {"requestId": request_id}
        served = self._served
        if served is not None and served.covers(url):
            method, reply = "Fetch.fulfillRequest", served.reply(request_id, url)
        elif self._policy is not None:
            try:
                reason = self._policy.check(url, self._document)
            except Exception:
                reason = "it couldn't be checked"
            if reason is not None:
                self.monitor.blocked(url, reason)
                method = "Fetch.failRequest"
                reply = {"requestId": request_id, "errorReason": "BlockedByClient"}
        try:
            self._cdp.send(method, reply, session_id=session_id)
        except Exception:
            pass  # The tab has closed

    def _on_attached(self, params: dict[str, Any]) -> None:
        session_id = params.get("sessionId")
        if not session_id:
            return
        kind = params.get("targetInfo", {}).get("type", "")
        threading.Thread(
            target=self._adopt, args=(session_id, kind), daemon=True
        ).start()

    def _adopt(self, session_id: str, kind: str) -> None:
        """
        Check the requests of a frame or service worker in another process,
        then let it start. A dedicated worker's go through its page.
        """
        try:
            if kind == "iframe":
                # Its own frames from other sites are its targets
                self._listen("Target.attachedToTarget", self._on_attached, session_id)
                self._cdp.send(
                    "Target.setAutoAttach", _AUTO_ATTACH, session_id=session_id
                )
            if kind in ("iframe", "service_worker"):
                self._intercept(session_id)
        except Exception:
            pass  # It has gone, or the tab has
        finally:
            try:
                self._cdp.send("Runtime.runIfWaitingForDebugger", session_id=session_id)
            except Exception:
                pass

    def emulate_media(
        self, media: str = "", features: dict[str, str] | None = None
    ) -> None:
        """
        Emulate a CSS media type (`""` for the usual one) and media features,
        such as `{"prefers-color-scheme": "dark"}`.

        Without `features`, those of the last call are kept, as Chrome would
        otherwise drop them.
        """
        if features is not None:
            self._media_features = [
                {"name": name, "value": value} for name, value in features.items()
            ]
        self._send(
            "Emulation.setEmulatedMedia",
            {"media": media, "features": self._media_features},
        )

    def parse_color(self, color: str) -> tuple[int, int, int, int] | None:
        """
        A CSS color as red, green, blue and alpha, from 0 to 255, as Chrome
        reads it, or None if it isn't one. Call it before navigating.
        """
        return self.evaluate(
            f"""
            ((color) => {{
                if (!CSS.supports('color', color)) return null;
                const context = document.createElement('canvas').getContext('2d');
                context.fillStyle = color;
                context.fillRect(0, 0, 1, 1);
                return Array.from(context.getImageData(0, 0, 1, 1).data);
            }})({_js_string(color)})
            """
        )

    def set_background(self, rgba: tuple[int, int, int, int]) -> None:
        """
        Draw this color where the page has no background of its own, instead
        of white. An alpha of 0 leaves the image transparent there.
        """
        r, g, b, a = rgba
        self._send(
            "Emulation.setDefaultBackgroundColorOverride",
            {"color": {"r": r, "g": g, "b": b, "a": a / 255}},
        )

    def set_viewport(
        self,
        width: int,
        height: int,
        device_scale_factor: float = 1.0,
        mobile: bool = False,
    ) -> None:
        """
        Set the viewport dimensions.

        Parameters
        ----------
        width
            Viewport width in pixels.
        height
            Viewport height in pixels.
        device_scale_factor
            Device scale factor (e.g., 2 for retina).
        mobile
            Whether to emulate a mobile device.
        """
        self._width = width
        self._height = height
        self._device_scale_factor = device_scale_factor
        self._send(
            "Emulation.setDeviceMetricsOverride",
            {
                "width": width,
                "height": height,
                "deviceScaleFactor": device_scale_factor,
                "mobile": mobile,
            },
        )

    def evaluate(
        self,
        expression: str,
        *,
        await_promise: bool = False,
        timeout: float | None = None,
        context_id: int | None = None,
    ) -> Any:
        """
        Evaluate a JavaScript expression and return the result.

        Parameters
        ----------
        expression
            JavaScript expression to evaluate.
        await_promise
            If the result is a Promise, wait for it and return its value.
        timeout
            Seconds to wait for the result, if not the connection's default.
        context_id
            The execution context to run in, if not the page's own.

        Returns
        -------
        Any
            The result value from the JavaScript evaluation.

        Raises
        ------
        RuntimeError
            If the expression throws.
        """
        params: dict[str, Any] = {
            "expression": expression,
            "returnByValue": True,
            "awaitPromise": await_promise,
        }
        if context_id is not None:
            params["contextId"] = context_id
        result = self._send("Runtime.evaluate", params, timeout=timeout)
        if "exceptionDetails" in result:
            raise RuntimeError(f"JS error: {_exception_text(result)}")
        remote_obj = result.get("result", {})
        return remote_obj.get("value")

    @property
    def diagnostics(self) -> list[Diagnostic]:
        """The problems noticed in this tab so far, in the order they happened."""
        return self.monitor.diagnostics()

    def report(self, diagnostic: Diagnostic) -> None:
        """Add a problem to `diagnostics`."""
        self.monitor.add(diagnostic)

    def get_element_bounds(self, selector: str) -> ClipRect:
        """
        Get the bounding box of an element matched by a CSS selector.

        Parameters
        ----------
        selector
            CSS selector to match.

        Returns
        -------
        ClipRect
            The bounding rectangle of the element.

        Raises
        ------
        ValueError
            If the selector matches no elements.
        """
        # Use JavaScript to get the bounding rect (more reliable than DOM.getBoxModel
        # for elements with transforms, scroll, etc.)
        js = f"""
        (() => {{
            const el = document.querySelector({_js_string(selector)});
            if (!el) return null;
            const rect = el.getBoundingClientRect();
            return {{
                x: rect.x,
                y: rect.y,
                width: rect.width,
                height: rect.height
            }};
        }})()
        """
        result = self.evaluate(js)
        if result is None:
            raise SelectorError(selector)
        return ClipRect(
            x=result["x"],
            y=result["y"],
            width=result["width"],
            height=result["height"],
        )

    def get_elements_union_bounds(self, selectors: list[str]) -> ClipRect:
        """
        Get the union bounding box of all elements matched by the given selectors.

        Parameters
        ----------
        selectors
            List of CSS selectors to match.

        Returns
        -------
        ClipRect
            The union bounding rectangle encompassing all matched elements.
        """
        selector_array = json.dumps(selectors) if selectors else "[]"
        js = f"""
        (() => {{
            const selectors = {selector_array};
            let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
            let found = false;
            for (const sel of selectors) {{
                const els = document.querySelectorAll(sel);
                for (const el of els) {{
                    const rect = el.getBoundingClientRect();
                    if (rect.width === 0 && rect.height === 0) continue;
                    found = true;
                    minX = Math.min(minX, rect.x);
                    minY = Math.min(minY, rect.y);
                    maxX = Math.max(maxX, rect.x + rect.width);
                    maxY = Math.max(maxY, rect.y + rect.height);
                }}
            }}
            if (!found) return null;
            return {{ x: minX, y: minY, width: maxX - minX, height: maxY - minY }};
        }})()
        """
        result = self.evaluate(js)
        if result is None:
            raise SelectorError(", ".join(selectors))
        return ClipRect(
            x=result["x"],
            y=result["y"],
            width=result["width"],
            height=result["height"],
        )

    def set_user_agent(self, user_agent: str) -> None:
        """Set a custom User-Agent string."""
        self._send("Network.setUserAgentOverride", {"userAgent": user_agent})

    def close(self) -> None:
        """Close this session (tab)."""
        if self._closed:
            return
        self._closed = True
        if self._monitor is not None:
            self._monitor.close()
        for event, listener, session_id in list(self._listeners):
            self._cdp.off(event, listener, session_id=session_id)
        try:
            # Disposing a context closes its tabs too
            if self._context_id is not None:
                self._cdp.send(
                    "Target.disposeBrowserContext",
                    {"browserContextId": self._context_id},
                )
            elif self._target_id:
                self._cdp.send("Target.closeTarget", {"targetId": self._target_id})
        except Exception:
            pass

    def __enter__(self) -> Session:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


# Attach to a tab's frames from other sites, and its workers, as they start,
# and hold them until they're let go
_AUTO_ATTACH = {"autoAttach": True, "waitForDebuggerOnStart": True, "flatten": True}

_OFFLINE = {
    "offline": True,
    "latency": 0,
    "downloadThroughput": -1,
    "uploadThroughput": -1,
}


class _Served:
    """HTML that a tab gets from `url`, rather than fetching it."""

    def __init__(self, url: str, body: str, charset: str, whole_origin: bool) -> None:
        self.url = url
        self.body = body
        self.charset = charset
        parts = urlsplit(url)
        # With `whole_origin`, the rest of the origin gets a 404
        self.origin = f"{parts.scheme}://{parts.netloc}/" if whole_origin else None

    @property
    def pattern(self) -> str:
        """The `Fetch.enable` pattern for the requests this answers."""
        if self.origin is not None:
            return self.origin + "*"
        # Only `url` itself: the pattern's wildcards are `*` and `?`
        return re.sub(r"([\\*?])", r"\\\1", self.url)

    def covers(self, url: str) -> bool:
        return url == self.url or (
            self.origin is not None and url.startswith(self.origin)
        )

    def reply(self, request_id: str, url: str) -> dict[str, Any]:
        """The `Fetch.fulfillRequest` parameters for a request for `url`."""
        found = url == self.url
        return {
            "requestId": request_id,
            "responseCode": 200 if found else 404,
            "responseHeaders": [
                {"name": "Content-Type", "value": f"text/html; charset={self.charset}"}
            ],
            "body": self.body if found else "",
        }


def _js_string(s: str) -> str:
    """Escape a Python string for safe use in JavaScript."""
    return json.dumps(s)


def _exception_text(result: dict[str, Any]) -> str:
    """The error in a `Runtime.evaluate` result, such as "TypeError: x is null"."""
    details = result["exceptionDetails"]
    description = details.get("exception", {}).get("description")
    if description:
        # The first line is the error; the rest is the stack
        return description.split("\n", 1)[0]
    return details.get("text", "JavaScript evaluation failed")


def _idle_condition(still_open: list[str]) -> str:
    """Describe the network-idle wait, with the requests that kept it busy."""
    condition = "the network to be idle"
    if still_open:
        count = len(still_open)
        shown = ", ".join(still_open[:3]) + (", …" if count > 3 else "")
        plural = "request" if count == 1 else "requests"
        condition += f" ({count} {plural} still open: {shown})"
    return condition
