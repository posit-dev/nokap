from __future__ import annotations

import base64
import json
from typing import Any

from ._diagnostics import check_element_size
from ._screenshot import inline_image, screenshot_clip
from ._session import Session
from ._types import ClipRect, Expand, ImageFormat, Media, PaperSize, PDFOptions

# CSS pixels per inch (the CSS standard)
_CSS_PX_PER_INCH = 96.0


def _apply_expand(clip: ClipRect, expand: Expand) -> ClipRect:
    """Apply expand padding to a clip rect."""
    return ClipRect(
        x=max(0, clip.x - expand.left),
        y=max(0, clip.y - expand.top),
        width=clip.width + expand.left + expand.right,
        height=clip.height + expand.top + expand.bottom,
        scale=clip.scale,
    )


def capture_pdf(
    session: Session,
    page_size: PaperSize = "letter",
    margins: float | tuple[float, float, float, float] = 0.5,
    landscape: bool = False,
    scale: float = 1.0,
    print_background: bool = False,
    display_header_footer: bool = False,
    header_template: str = "",
    footer_template: str = "",
) -> bytes:
    """
    Generate a PDF from the current page.

    Parameters
    ----------
    session
        The active CDP session to print from.
    page_size
        Named paper size (e.g., "letter", "a4").
    margins
        Margins in inches. Single float for all sides, or
        (top, right, bottom, left) tuple.
    landscape
        Whether to use landscape orientation.
    scale
        Scale of the page rendering (0.1 to 2.0).
    print_background
        Whether to print background graphics.
    display_header_footer
        Whether to display header and footer.
    header_template
        HTML template for the header.
    footer_template
        HTML template for the footer.

    Returns
    -------
    bytes
        The PDF.
    """
    opts = PDFOptions.from_page_size(
        page_size=page_size,
        margins=margins,
        landscape=landscape,
        scale=scale,
        print_background=print_background,
    )
    opts.display_header_footer = display_header_footer
    opts.header_template = header_template
    opts.footer_template = footer_template

    params: dict[str, Any] = opts.to_cdp()

    result = session._send("Page.printToPDF", params)
    return base64.b64decode(result["data"])


def capture_element_pdf(
    session: Session,
    selector: str | list[str] | None = None,
    cliprect: tuple[float, float, float, float] | None = None,
    expand: int | tuple[int, int, int, int] = 0,
    print_background: bool = True,
) -> bytes:
    """
    Generate a tightly-bounded PDF of a specific element.

    Unlike `capture_pdf` which produces a standard-page PDF, this captures only
    the region around a specific element (similar to how screenshots work) but
    outputs as a vector PDF with selectable text.

    The approach:
    1. Measure the element's bounding box
    2. Inject @media print CSS to isolate the element at (0, 0) and hide
       everything else
    3. Set paper dimensions to match the element size (+ expand)
    4. Call Page.printToPDF with zero margins

    Parameters
    ----------
    session
        The active CDP session to print from.
    selector
        CSS selector(s) to capture. The PDF is sized to fit the element's
        bounding box. Mutually exclusive with `cliprect`.
    cliprect
        Explicit clip rectangle as (x, y, width, height) in CSS pixels.
        Mutually exclusive with `selector`.
    expand
        Pixels to expand around the element bounding box. Single int for all
        sides, or (top, right, bottom, left) tuple.
    print_background
        Whether to print background graphics. Defaults to True since element
        captures typically need backgrounds (e.g., styled tables).

    Returns
    -------
    bytes
        The PDF.
    """
    if selector is not None and cliprect is not None:
        raise ValueError("Cannot specify both 'selector' and 'cliprect'.")

    if selector is None and cliprect is None:
        raise ValueError("Either 'selector' or 'cliprect' must be provided.")

    # For selector-based captures, detect if the element has a natural/intrinsic
    # width that's being constrained by the viewport (e.g., wide tables). We use
    # a two-pass approach: widen the viewport, re-measure, and check if the
    # element shrank (has intrinsic width) or stayed wide (fluid layout).
    if selector is not None:
        sel_for_measure = selector if isinstance(selector, str) else selector[0]
        original_width = session._width
        current_bounds = session.get_element_bounds(sel_for_measure)

        if current_bounds.width >= original_width - 1:
            _WIDE_VIEWPORT = 16384
            session.set_viewport(_WIDE_VIEWPORT, session._height)
            session.evaluate("document.body.offsetHeight")

            # Re-measure: if element is still very wide (>= 2x original viewport),
            # it's a fluid element that grows with the viewport (revert)
            wide_bounds = session.get_element_bounds(sel_for_measure)
            if wide_bounds.width >= original_width * 2:
                session.set_viewport(original_width, session._height)
                session.evaluate("document.body.offsetHeight")

    # Determine the target clip region
    if selector is not None:
        if isinstance(selector, str):
            bounds = session.get_element_bounds(selector)
            selectors = [selector]
        else:
            bounds = session.get_elements_union_bounds(selector)
            selectors = selector
    else:
        assert cliprect is not None
        bounds = ClipRect(
            x=cliprect[0], y=cliprect[1], width=cliprect[2], height=cliprect[3]
        )
        selectors = None

    clip = _apply_expand(bounds, Expand.from_value(expand)) if expand else bounds
    if selector is not None:
        check_element_size(session, selector, bounds, clip)

    # Calculate paper dimensions in inches
    paper_width = clip.width / _CSS_PX_PER_INCH
    paper_height = clip.height / _CSS_PX_PER_INCH

    # Enforce minimum dimensions (Chrome requires > 0)
    paper_width = max(paper_width, 0.1)
    paper_height = max(paper_height, 0.1)

    # Inject print-isolation CSS via JavaScript
    # Strategy: hide everything, then show only the target elements, each pinned
    # to its on-screen box relative to the clip. Pinning the size as well as the
    # position stops a fixed element from shrinking to fit its content.
    if selectors is not None:
        # A string selector means its first match (as for screenshots); a list
        # means every visible match of every selector (as for the union bounds)
        first_only = "true" if isinstance(selector, str) else "false"
        inject_js = f"""
        (() => {{
            const selectors = {json.dumps(selectors)};
            const targets = [];
            for (const sel of selectors) {{
                if ({first_only}) {{
                    const el = document.querySelector(sel);
                    if (el) targets.push(el);
                    continue;
                }}
                for (const el of document.querySelectorAll(sel)) {{
                    const rect = el.getBoundingClientRect();
                    if (rect.width === 0 && rect.height === 0) continue;
                    if (!targets.includes(el)) targets.push(el);
                }}
            }}
            const rules = targets.map((el, i) => {{
                const rect = el.getBoundingClientRect();
                el.setAttribute('data-nokap-pdf', String(i));
                return `[data-nokap-pdf="${{i}}"] {{
                    position: fixed !important;
                    left: ${{rect.x - {clip.x}}}px !important;
                    top: ${{rect.y - {clip.y}}}px !important;
                    width: ${{rect.width}}px !important;
                    height: ${{rect.height}}px !important;
                    box-sizing: border-box !important;
                    margin: 0 !important;
                }}`;
            }});
            const style = document.createElement('style');
            style.id = '__nokap_element_pdf_style';
            style.textContent = `
                @media print {{
                    html, body {{
                        overflow: hidden !important;
                    }}
                    body * {{
                        visibility: hidden !important;
                    }}
                    [data-nokap-pdf],
                    [data-nokap-pdf] * {{
                        visibility: visible !important;
                    }}
                    ${{rules.join('\\n')}}
                    @page {{
                        margin: 0;
                    }}
                }}
            `;
            document.head.appendChild(style);
            return true;
        }})()
        """
    else:
        # For cliprect-based capture, pin the body at its on-screen width (not
        # the paper's) and shift it so the region is at the origin. Fixing it
        # keeps its overflow from counting, or Chrome would shrink the page.
        inject_js = f"""
        (() => {{
            const width = document.body.getBoundingClientRect().width;
            const style = document.createElement('style');
            style.id = '__nokap_element_pdf_style';
            style.textContent = `
                @media print {{
                    html {{
                        overflow: hidden !important;
                    }}
                    body {{
                        position: fixed !important;
                        left: {-clip.x}px !important;
                        top: {-clip.y}px !important;
                        width: ${{width}}px !important;
                        box-sizing: border-box !important;
                    }}
                    @page {{
                        margin: 0;
                    }}
                }}
            `;
            document.head.appendChild(style);
            return true;
        }})()
        """

    session.evaluate(inject_js)

    try:
        # Build PDF params with element-fitted paper size and zero margins
        params: dict[str, Any] = {
            "paperWidth": paper_width,
            "paperHeight": paper_height,
            "marginTop": 0,
            "marginBottom": 0,
            "marginLeft": 0,
            "marginRight": 0,
            "scale": 1.0,
            "printBackground": print_background,
            "displayHeaderFooter": False,
            "headerTemplate": "",
            "footerTemplate": "",
            "transferMode": "ReturnAsBase64",
            # The hidden content still takes up room, so a page taller than the
            # element would print as several pages, and Chrome repeats a fixed
            # element on each one. The element is all on the first.
            "pageRanges": "1",
        }

        result = session._send("Page.printToPDF", params)
        return base64.b64decode(result["data"])

    finally:
        # Remove the injected style
        cleanup_js = """
        (() => {
            const el = document.getElementById('__nokap_element_pdf_style');
            if (el) el.remove();
            for (const t of document.querySelectorAll('[data-nokap-pdf]')) {
                t.removeAttribute('data-nokap-pdf');
            }
        })()
        """
        try:
            session.evaluate(cleanup_js)
        except Exception:
            pass


def pdf_preview(
    session: Session,
    *,
    element: bool,
    selector: str | list[str] | None = None,
    cliprect: tuple[float, float, float, float] | None = None,
    expand: int | tuple[int, int, int, int] = 0,
    page_size: PaperSize = "letter",
    margins: float | tuple[float, float, float, float] = 0.5,
    landscape: bool = False,
    max_size: int | None = None,
    media: Media = "print",
) -> tuple[bytes, ImageFormat]:
    """
    An image of the PDF just printed, to show a model: a screenshot with the
    styles of `media` (those the PDF used), of the element for an `element`
    PDF, or else of the first page's printable area. No bigger than `max_size`
    on its long edge.
    """
    session.emulate_media(media)
    if element:
        clip = screenshot_clip(session, selector, cliprect, expand, check=False)
    else:
        opts = PDFOptions.from_page_size(page_size, margins, landscape)
        width, height = opts.paper_width, opts.paper_height
        if landscape:
            width, height = height, width
        width = (width - opts.margin_left - opts.margin_right) * _CSS_PX_PER_INCH
        height = (height - opts.margin_top - opts.margin_bottom) * _CSS_PX_PER_INCH
        session.set_viewport(round(width), round(height))
        clip = ClipRect(x=0, y=0, width=width, height=height)
    return inline_image(session, clip, "png", max_size=max_size)
