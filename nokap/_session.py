from __future__ import annotations

import json
import time
from typing import Any

from ._cdp import SyncCDP
from ._errors import NavigationError, PageLoadTimeout, SelectorError
from ._pipe import SyncPipeCDP
from ._types import ClipRect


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

        try:
            if isolated:
                result = self._cdp.send(
                    "Target.createBrowserContext", {"disposeOnDetach": True}
                )
                self._context_id = result["browserContextId"]
            self._create()
        except BaseException:
            self.close()
            raise

    def _create(self) -> None:
        """Create a new target (tab) and attach to it."""
        # Create a new blank tab
        params = {"url": "about:blank"}
        if self._context_id is not None:
            params["browserContextId"] = self._context_id
        result = self._cdp.send("Target.createTarget", params)
        self._target_id = result["targetId"]

        # Attach to the target with flatten mode (session messages on same WS)
        result = self._cdp.send(
            "Target.attachToTarget",
            {"targetId": self._target_id, "flatten": True},
        )
        self._session_id = result["sessionId"]

        # Enable required domains
        self._send("Page.enable")
        self._send("DOM.enable")
        self._send("Runtime.enable")

        # Set viewport
        self.set_viewport(self._width, self._height)

    def _send(
        self, method: str, params: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Send a command scoped to this session."""
        return self._cdp.send(method, params, session_id=self._session_id)

    def navigate(self, url: str, timeout: float = 30.0) -> None:
        """
        Navigate to a URL and wait for the page to load.

        Parameters
        ----------
        url
            The URL to navigate to.
        timeout
            Maximum seconds to wait for the page to load.
        """
        # Set up a load event waiter
        load_fired = {"done": False}

        def on_load(params: dict[str, Any]) -> None:
            load_fired["done"] = True

        display_url = "data:<inline HTML>" if url.startswith("data:") else url
        # Only this page's load counts; others may share the connection
        self._cdp.on("Page.loadEventFired", on_load, session_id=self._session_id)

        try:
            result = self._send("Page.navigate", {"url": url})
            if "errorText" in result:
                raise NavigationError(display_url, result["errorText"])

            # Wait for load event
            deadline = time.monotonic() + timeout
            while not load_fired["done"] and time.monotonic() < deadline:
                time.sleep(0.05)

            if not load_fired["done"]:
                raise PageLoadTimeout(display_url, timeout)
        finally:
            self._cdp.off("Page.loadEventFired", on_load, session_id=self._session_id)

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

    def evaluate(self, expression: str) -> Any:
        """
        Evaluate a JavaScript expression and return the result.

        Parameters
        ----------
        expression
            JavaScript expression to evaluate.

        Returns
        -------
        Any
            The result value from the JavaScript evaluation.
        """
        result = self._send(
            "Runtime.evaluate",
            {"expression": expression, "returnByValue": True},
        )
        if "exceptionDetails" in result:
            exc = result["exceptionDetails"]
            text = exc.get("text", "JavaScript evaluation failed")
            raise RuntimeError(f"JS error: {text}")
        remote_obj = result.get("result", {})
        return remote_obj.get("value")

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
        self._send("Network.enable")
        self._send("Network.setUserAgentOverride", {"userAgent": user_agent})

    def close(self) -> None:
        """Close this session (tab)."""
        if self._closed:
            return
        self._closed = True
        try:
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


def _js_string(s: str) -> str:
    """Escape a Python string for safe use in JavaScript."""
    return json.dumps(s)
