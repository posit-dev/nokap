from __future__ import annotations

import asyncio
import time
from concurrent.futures import TimeoutError as FutureTimeoutError
from typing import Any, cast

from ._diagnostics import Diagnostic
from ._errors import CDPError, PageLoadTimeout
from ._session import Session, _exception_text, _js_string

# Polls `check` (wait_js) and `selector` (wait_for) once a frame until both
# hold or the time is up. `check` is made outside the loop, so the expression
# sees the page's globals and none of the loop's names.
_WAIT_JS = """
((check, selector, ms) => (async () => {
    const deadline = Date.now() + ms;
    const frame = () => new Promise(resolve => {
        requestAnimationFrame(() => resolve());
        setTimeout(resolve, 100);
    });
    const visible = el => {
        const rect = el.getBoundingClientRect();
        if (rect.width === 0 || rect.height === 0) return false;
        if (!el.checkVisibility) return true;
        return el.checkVisibility({visibilityProperty: true});
    };
    const late = {};
    for (;;) {
        const state = {};
        if (selector !== null) {
            const matches = Array.from(document.querySelectorAll(selector));
            state.matches = matches.length;
            state.visible = matches.some(visible);
        }
        if (check !== null && (selector === null || state.visible)) {
            try {
                const left = Math.max(0, deadline - Date.now());
                const result = await Promise.race([
                    check(),
                    new Promise(resolve => setTimeout(() => resolve(late), left)),
                ]);
                state.truthy = result !== late && Boolean(result);
                state.pending = result === late;
            } catch (error) {
                state.truthy = false;
                state.error = String(error);
            }
        }
        if ((selector === null || state.visible) && (check === null || state.truthy)) {
            return {done: true};
        }
        if (Date.now() >= deadline) return state;
        await frame();
    }
})())(%(check)s, %(selector)s, %(ms)d)
"""

# Waits for web fonts (up to `ms`), then two animation frames, so the final
# layout and text are drawn; reports the fonts that failed to load
_SETTLE_JS = """
(async (ms) => {
    const frame = () => new Promise(resolve => {
        requestAnimationFrame(() => resolve());
        setTimeout(resolve, 100);
    });
    let fontsReady = true;
    if (document.fonts) {
        fontsReady = await Promise.race([
            document.fonts.ready.then(() => true),
            new Promise(resolve => setTimeout(() => resolve(false), ms)),
        ]);
    }
    await frame();
    await frame();
    const failed = document.fonts
        ? Array.from(document.fonts)
            .filter(font => font.status === "error")
            .map(font => font.family.replace(/^["']|["']$/g, ""))
        : [];
    return {fontsReady, failed: [...new Set(failed)]};
})(%d)
"""

# What a CDP command can raise when the reply doesn't come in time
_TIMEOUTS = (TimeoutError, FutureTimeoutError, asyncio.TimeoutError)


def check_wait_options(
    session: Session, wait_for: str | None, wait_js: str | None
) -> None:
    """
    Check that `wait_for` is a selector and `wait_js` an expression, before
    any time is spent loading the page.

    Raises
    ------
    ValueError
        If either is malformed.
    """
    if wait_for is not None:
        try:
            session.evaluate(f"document.querySelector({_js_string(wait_for)}), null")
        except RuntimeError:
            raise ValueError(
                f"wait_for={wait_for!r} isn't a valid CSS selector."
            ) from None
    if wait_js is not None:
        result = session._send(
            "Runtime.compileScript",
            {
                "expression": f"async () => ({wait_js})",
                "sourceURL": "",
                "persistScript": False,
            },
        )
        if "exceptionDetails" in result:
            raise ValueError(
                f"wait_js={wait_js!r} isn't a JavaScript expression: "
                f"{_exception_text(result)}"
            )


def wait_for_conditions(
    session: Session,
    *,
    wait_for: str | None,
    wait_js: str | None,
    deadline: float,
    timeout: float,
    url: str | None,
) -> None:
    """
    Wait until `wait_for` matches a visible element and `wait_js` is truthy.

    Raises
    ------
    PageLoadTimeout
        If they don't both hold by `deadline`, naming the one that didn't.
    """
    if wait_for is None and wait_js is None:
        return
    check = "null" if wait_js is None else f"async () => ({wait_js})"
    selector = "null" if wait_for is None else _js_string(wait_for)
    while True:
        remaining = max(0.0, deadline - time.monotonic())
        expression = _WAIT_JS % {
            "check": check,
            "selector": selector,
            "ms": remaining * 1000,
        }
        try:
            state: dict[str, Any] = session.evaluate(
                expression, await_promise=True, timeout=remaining + 5
            )
            break
        except CDPError as error:
            # The page navigated while we waited; wait again in the new one
            navigated = any(
                word in str(error).lower() for word in ("context", "navigated")
            )
            if not navigated or time.monotonic() >= deadline:
                raise
            time.sleep(0.05)
    if not state.get("done"):
        raise PageLoadTimeout(url, timeout, _condition(wait_for, wait_js, state))


def _condition(wait_for: str | None, wait_js: str | None, state: dict[str, Any]) -> str:
    """Describe the wait condition that didn't hold, and how it stood."""
    if wait_for is not None and not state.get("visible"):
        matches = state.get("matches", 0)
        if matches == 0:
            detail = "nothing matches it"
        elif matches == 1:
            detail = "it matches 1 element, which isn't visible"
        else:
            detail = f"it matches {matches} elements, none of them visible"
        return f"wait_for={wait_for!r} to match a visible element ({detail})"
    condition = f"wait_js={wait_js!r} to be truthy"
    if state.get("error"):
        condition += f" (it last threw {state['error']})"
    elif state.get("pending"):
        condition += " (its promise hadn't settled)"
    return condition


def settle(session: Session, deadline: float) -> None:
    """
    Wait for web fonts and two animation frames, so the page is fully drawn.

    This always runs, so a problem here is reported rather than raised: fonts
    still loading at `deadline`, or fonts that failed to load.
    """
    remaining = max(0.0, deadline - time.monotonic())
    try:
        state = session.evaluate(
            _SETTLE_JS % (remaining * 1000), await_promise=True, timeout=remaining + 5
        )
    except (CDPError, RuntimeError, *_TIMEOUTS):
        # The page went away or never answered; capture what's there
        return
    if not isinstance(state, dict):
        return
    state = cast(dict[str, Any], state)
    if not state.get("fontsReady", True):
        session.report(
            Diagnostic(
                "font",
                "warning",
                "Web fonts were still loading when the time ran out, so some "
                "text may be drawn in a fallback font.",
                hint="Raise timeout= if the fonts are slow to load.",
            )
        )
    failed: list[str] = state.get("failed", [])
    for family in failed:
        session.report(
            Diagnostic(
                "font",
                "warning",
                f"The font {family!r} didn't load, so its text is drawn in a "
                "fallback font.",
            )
        )
