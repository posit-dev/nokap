from __future__ import annotations

import base64
import json
import math
from dataclasses import replace
from typing import Any

from ._capture import measure
from ._diagnostics import LATE_CONTENT_HINT, Diagnostic, check_element_size
from ._errors import CDPError
from ._session import Session
from ._types import ClipRect, Expand, ImageFormat


def _apply_expand(clip: ClipRect, expand: Expand) -> ClipRect:
    """Apply expand padding to a clip rect."""
    return ClipRect(
        x=max(0, clip.x - expand.left),
        y=max(0, clip.y - expand.top),
        width=clip.width + expand.left + expand.right,
        height=clip.height + expand.top + expand.bottom,
        scale=clip.scale,
    )


def screenshot_clip(
    session: Session,
    selector: str | list[str] | None = None,
    cliprect: tuple[float, float, float, float] | None = None,
    expand: int | tuple[int, int, int, int] = 0,
    zoom: float = 1,
    *,
    check: bool = True,
) -> ClipRect | None:
    """
    Size the viewport for a screenshot and return the region to capture.

    Parameters
    ----------
    session
        The active CDP session to capture from.
    selector
        CSS selector(s) to capture. If provided, the screenshot is cropped to
        the element's bounding box. Mutually exclusive with `cliprect`.
    cliprect
        Explicit clip rectangle as (x, y, width, height). Mutually exclusive
        with `selector`.
    expand
        Pixels to expand around the selector bounding box. Single int for all
        sides, or (top, right, bottom, left) tuple.
    zoom
        Zoom/scale factor. Values > 1 produce higher resolution images.
    check
        Report a zero-size element in the diagnostics.

    Returns
    -------
    ClipRect | None
        The region in CSS pixels, or None for the whole page.
    """
    if selector is not None and cliprect is not None:
        raise ValueError("Cannot specify both 'selector' and 'cliprect'.")

    # For selector-based captures, detect if the element has a natural/intrinsic
    # width that's being constrained by the viewport (e.g., wide tables). We use
    # a two-pass approach: widen the viewport, re-measure, and check if the
    # element shrank (has intrinsic width) or stayed wide (fluid layout).
    # Skip this for "html" and "body" selectors which are always fluid.
    _FLUID_SELECTORS = {"html", "body"}
    _skip_width_detect = isinstance(selector, str) and selector in _FLUID_SELECTORS
    if selector is not None and not _skip_width_detect:
        # Apply zoom first so measurements account for scale
        if zoom != 1:
            session.set_viewport(
                session._width, session._height, device_scale_factor=zoom
            )

        sel_for_measure = selector if isinstance(selector, str) else selector[0]
        original_width = session._width
        current_bounds = session.get_element_bounds(sel_for_measure)

        # Only attempt widening if element fills the viewport (potentially constrained)
        if current_bounds.width >= original_width - 1:
            _WIDE_VIEWPORT = 16384
            session.set_viewport(
                _WIDE_VIEWPORT,
                session._height,
                device_scale_factor=zoom if zoom != 1 else 1.0,
            )
            session.evaluate("document.body.offsetHeight")

            # Re-measure: if element is still very wide (>= 2x original viewport),
            # it's a fluid element that grows with the viewport (revert)
            wide_bounds = session.get_element_bounds(sel_for_measure)
            if wide_bounds.width >= original_width * 2:
                # Fluid layout element (revert to original viewport)
                session.set_viewport(
                    original_width,
                    session._height,
                    device_scale_factor=zoom if zoom != 1 else 1.0,
                )
                session.evaluate("document.body.offsetHeight")
    elif zoom != 1:
        # Apply zoom via device scale factor (no selector, or skipped width detection)
        session.set_viewport(session._width, session._height, device_scale_factor=zoom)

    # If width detection was skipped but zoom is needed, apply it
    if selector is not None and _skip_width_detect and zoom != 1:
        session.set_viewport(session._width, session._height, device_scale_factor=zoom)

    # Determine clip region
    clip: ClipRect | None = None

    if selector is not None:
        if isinstance(selector, str):
            bounds = session.get_element_bounds(selector)
        else:
            bounds = session.get_elements_union_bounds(selector)

        # Apply expand
        clip = _apply_expand(bounds, Expand.from_value(expand)) if expand else bounds
        if check:
            check_element_size(session, selector, bounds, clip)

    elif cliprect is not None:
        clip = ClipRect(
            x=cliprect[0], y=cliprect[1], width=cliprect[2], height=cliprect[3]
        )

    return clip


def shoot(
    session: Session,
    clip: ClipRect | None,
    fmt: ImageFormat,
    quality: int | None = None,
    max_size: int | None = None,
    max_pixels: int | None = None,
) -> bytes:
    """
    Capture `clip` (or the whole page, if None) as an image. If it would be
    bigger than `max_size` on its long edge or `max_pixels` in area, Chrome
    draws it smaller, keeping its proportions.
    """
    if max_size is not None or max_pixels is not None:
        # The whole page, as Chrome captures it without a clip
        region = clip or _page_region(session)
        scale = _fit_scale(
            region.width * session._device_scale_factor,
            region.height * session._device_scale_factor,
            max_size,
            max_pixels,
        )
        if scale < 1:
            clip = replace(region, scale=scale)

    params: dict[str, Any] = {
        "format": fmt,
        "captureBeyondViewport": True,
    }
    if quality is not None and fmt in ("jpeg", "webp"):
        params["quality"] = quality
    if clip is not None:
        params["clip"] = clip.to_cdp()

    result = session._send("Page.captureScreenshot", params)
    return base64.b64decode(result["data"])


def _page_region(session: Session) -> ClipRect:
    """The whole page, in CSS pixels."""
    size = session._send("Page.getLayoutMetrics")["cssContentSize"]
    return ClipRect(x=0, y=0, width=size["width"], height=size["height"])


def _fit_scale(
    width: float, height: float, max_size: int | None, max_pixels: int | None
) -> float:
    """
    The scale (at most 1) that brings an image of `width` by `height` pixels
    within `max_size` on its long edge and `max_pixels` in area.
    """
    scale = 1.0
    if max_size is not None and max(width, height) > max_size:
        scale = max_size / max(width, height)
    if max_pixels is not None and width * height * scale * scale > max_pixels:
        scale = math.sqrt(max_pixels / (width * height))
        # Chrome rounds each edge to the nearest pixel, which can go over
        while round(width * scale) * round(height * scale) > max_pixels:
            scale *= 0.999
    return scale


# An inline PNG bigger than this is sent as WebP instead
INLINE_PNG_LIMIT = 1_000_000


def inline_image(
    session: Session,
    clip: ClipRect | None,
    fmt: ImageFormat,
    data: bytes | None = None,
    quality: int | None = None,
    max_size: int | None = None,
) -> tuple[bytes, ImageFormat]:
    """
    A copy of a screenshot to show a model: no bigger than `max_size` on its
    long edge, and a WebP if it would be a PNG over `INLINE_PNG_LIMIT` bytes.

    `data` is the screenshot of `clip` already taken, if any; it's reused when
    it will do.
    """
    if data is not None and max_size is not None:
        width, height = measure(data, fmt)
        if max(width, height) > max_size:
            data = None
    if data is None:
        data = shoot(session, clip, fmt, quality, max_size)
    if fmt == "png" and len(data) > INLINE_PNG_LIMIT:
        webp_size = min(max_size or _WEBP_MAX_SIZE, _WEBP_MAX_SIZE)
        return shoot(session, clip, "webp", max_size=webp_size), "webp"
    return data, fmt


# The longest edge a WebP image can have
_WEBP_MAX_SIZE = 16383


# Decodes the image in the browser and returns its color if every pixel is
# (nearly) the same and that's the page's background (or transparent), or null.
# A solid element on a different background, such as a colored box, is fine.
_SOLID_COLOR_JS = """
(async (data, type, tolerance) => {
    const bytes = Uint8Array.from(atob(data), c => c.charCodeAt(0));
    const bitmap = await createImageBitmap(new Blob([bytes], {type}));
    const canvas = new OffscreenCanvas(bitmap.width, bitmap.height);
    const context = canvas.getContext("2d", {willReadFrequently: true});
    context.drawImage(bitmap, 0, 0);
    const pixels = context.getImageData(0, 0, bitmap.width, bitmap.height).data;
    const near = (p, q, offset = 0) => [0, 1, 2, 3].every(
        k => Math.abs(p[offset + k] - q[k]) <= tolerance
    );
    const first = pixels.slice(0, 4);
    for (let i = 4; i < pixels.length; i += 4) {
        if (!near(pixels, first, i)) return null;
    }
    if (first[3] === 0) return Array.from(first);
    // The page's background is the root's, else the body's, else white
    const paint = color => {
        const probe = new OffscreenCanvas(1, 1).getContext("2d");
        probe.fillStyle = color;
        probe.fillRect(0, 0, 1, 1);
        return probe.getImageData(0, 0, 1, 1).data;
    };
    const background = el => el && paint(getComputedStyle(el).backgroundColor);
    let page = background(document.documentElement);
    if (!page || page[3] === 0) page = background(document.body);
    if (!page || page[3] === 0) page = [255, 255, 255, 255];
    return near(first, page) ? Array.from(first) : null;
})(%s, %s, %d)
"""

# Images bigger than this many pixels aren't checked, to save time and memory
_MAX_CHECKED_PIXELS = 25_000_000


def check_blank(
    session: Session, data: bytes, fmt: ImageFormat, width: int, height: int
) -> None:
    """Report an image that is all one color, which usually means nothing drew."""
    if width * height > _MAX_CHECKED_PIXELS:
        return
    # Lossy formats aren't quite uniform even when the page is
    tolerance = 0 if fmt == "png" else 4
    expression = _SOLID_COLOR_JS % (
        json.dumps(base64.b64encode(data).decode("ascii")),
        json.dumps(f"image/{fmt}"),
        tolerance,
    )
    try:
        # A fresh world, so nothing the page has changed gets in the way
        world = session._send(
            "Page.createIsolatedWorld", {"frameId": session._target_id}
        )
        color = session.evaluate(
            expression, await_promise=True, context_id=world["executionContextId"]
        )
    except (CDPError, RuntimeError):
        return
    if color is None:
        return
    r, g, b, a = color
    name = "transparent" if a == 0 else f"#{r:02x}{g:02x}{b:02x}"
    session.report(
        Diagnostic(
            "blank",
            "error",
            f"The image is blank: every pixel is {name}.",
            hint=LATE_CONTENT_HINT,
        )
    )
