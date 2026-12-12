from __future__ import annotations

import json
import time
from typing import Any

from ._cdp import SyncCDP
from ._diagnostics import Diagnostic, PageMonitor
from ._errors import NavigationError, PageLoadTimeout, SelectorError
from ._pipe import SyncPipeCDP
from ._types import ClipRect, WaitUntil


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
    """

    def __init__(
        self, cdp: SyncCDP | SyncPipeCDP, width: int = 992, height: int = 744
    ) -> None:
        self._cdp = cdp
        self._session_id: str | None = None
        self._target_id: str | None = None
        self._width = width
        self._height = height
        self._device_scale_factor = 1.0
        self._closed = False
        self._monitor: PageMonitor | None = None

        try:
            self._create()
        except BaseException:
            # Don't leave a half-made tab open
            self.close()
            raise

    def _create(self) -> None:
        """Create a new target (tab) and attach to it."""
        # Create a new blank tab
        result = self._cdp.send("Target.createTarget", {"url": "about:blank"})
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
        deadline = time.monotonic() + timeout
        self.monitor.navigating(url)
        result = self._send("Page.navigate", {"url": url}, timeout=timeout)
        if "errorText" in result:
            raise NavigationError(url, result["errorText"])
        loader_id = result.get("loaderId", "")

        if wait_until == "domcontentloaded":
            if not self.monitor.wait_lifecycle(loader_id, "DOMContentLoaded", deadline):
                raise PageLoadTimeout(url, timeout, "the DOMContentLoaded event")
            return
        if not self.monitor.wait_lifecycle(loader_id, "load", deadline):
            raise PageLoadTimeout(url, timeout)
        if wait_until == "networkidle" and not self.monitor.wait_network_idle(deadline):
            raise PageLoadTimeout(
                url, timeout, _idle_condition(self.monitor.open_requests())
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
        if self._target_id:
            try:
                self._cdp.send("Target.closeTarget", {"targetId": self._target_id})
            except Exception:
                pass

    def __enter__(self) -> Session:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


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
