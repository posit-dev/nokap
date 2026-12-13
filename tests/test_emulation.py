"""Emulated media features, media types and the default background."""

from __future__ import annotations

import io
from collections.abc import Generator

import pytest

import nokap
from nokap._api import _capture

try:
    nokap.find_chrome()
    HAS_CHROME = True
except RuntimeError:
    HAS_CHROME = False

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not HAS_CHROME, reason="Chrome not installed"),
]

RED = (255, 0, 0)
BLUE = (0, 0, 255)

# Red, unless a media query (`when`) makes it blue
WHEN = (
    "<style>body {{ margin: 0; background: rgb(255, 0, 0) }} "
    "@media {when} {{ body {{ background: rgb(0, 0, 255) }} }}</style>"
    '<div style="width:100px;height:50px;border:1px solid black"></div>'
)
DARK = WHEN.format(when="(prefers-color-scheme: dark)")
LIGHT = WHEN.format(when="(prefers-color-scheme: light)")
REDUCED = WHEN.format(when="(prefers-reduced-motion: reduce)")
PRINT = WHEN.format(when="print")

# A red box, and no background of its own around it
BOX = '<div style="width:100px;height:50px;margin:20px;background:red"></div>'


@pytest.fixture(autouse=True)
def cleanup() -> Generator[None]:
    yield
    nokap.close()


def pixel(data: bytes, xy: tuple[int, int] = (-5, -5)) -> tuple[int, ...]:
    """The color at `xy`, counting from the far edges when negative."""
    from PIL import Image

    with Image.open(io.BytesIO(data)) as image:
        x, y = xy
        rgba = image.convert("RGBA")
        return rgba.getpixel((x % image.width, y % image.height))  # type: ignore[return-value]


def rgb(data: bytes) -> tuple[int, ...]:
    return pixel(data)[:3]


class TestColorScheme:
    def test_dark(self) -> None:
        assert rgb(nokap.capture(html=DARK, color_scheme="dark").data) == BLUE

    def test_light(self) -> None:
        assert rgb(nokap.capture(html=DARK, color_scheme="light").data) == RED
        assert rgb(nokap.capture(html=LIGHT, color_scheme="light").data) == BLUE

    def test_light_by_default(self) -> None:
        # Whatever the system's is (full Chrome follows it)
        assert rgb(nokap.capture(html=DARK).data) == RED
        assert rgb(nokap.capture(html=LIGHT).data) == BLUE

    def test_a_tab_doesnt_keep_it(self) -> None:
        nokap.capture(html=DARK, color_scheme="dark")
        assert rgb(nokap.capture(html=DARK).data) == RED

    def test_webshot(self, tmp_path) -> None:
        page = tmp_path / "page.html"
        page.write_text(DARK)
        out = nokap.webshot(page, tmp_path / "out.png", color_scheme="dark")
        assert rgb(out.read_bytes()) == BLUE

    @pytest.mark.parametrize("scheme", ["dim", None])
    def test_invalid(self, scheme) -> None:
        with pytest.raises(ValueError, match="'color_scheme' must be"):
            nokap.capture(html=DARK, color_scheme=scheme)


class TestReducedMotion:
    def test_on(self) -> None:
        assert rgb(nokap.capture(html=REDUCED, reduced_motion=True).data) == BLUE

    def test_off_by_default(self) -> None:
        # Whatever the system's is (CI runners often reduce motion)
        no_preference = WHEN.format(when="(prefers-reduced-motion: no-preference)")
        assert rgb(nokap.capture(html=REDUCED).data) == RED
        assert rgb(nokap.capture(html=no_preference).data) == BLUE

    def test_a_tab_doesnt_keep_it(self) -> None:
        nokap.capture(html=REDUCED, reduced_motion=True)
        assert rgb(nokap.capture(html=REDUCED).data) == RED

    def test_with_dark(self) -> None:
        both = (
            "<style>body { margin: 0 } "
            "@media (prefers-color-scheme: dark) and (prefers-reduced-motion: "
            "reduce) { body { background: rgb(0, 0, 255) } }</style><p>Hi</p>"
        )
        cap = nokap.capture(html=both, color_scheme="dark", reduced_motion=True)
        assert rgb(cap.data) == BLUE


class TestMedia:
    def test_print_screenshot(self) -> None:
        assert rgb(nokap.capture(html=PRINT, media="print").data) == BLUE
        assert rgb(nokap.capture(html=PRINT).data) == RED

    @pytest.mark.parametrize(("media", "expected"), [(None, BLUE), ("screen", RED)])
    def test_pdf_preview(self, media, expected) -> None:
        # A PDF and its preview use print styles, unless `media` says otherwise
        _, preview = _capture(
            html=PRINT, format="pdf", print_background=True, media=media, inline=0
        )
        assert preview is not None
        assert rgb(preview.data) == expected

    def test_pdf_preview_keeps_the_color_scheme(self) -> None:
        dark_print = (
            "<style>body { margin: 0 } @media print and (prefers-color-scheme: "
            "dark) { body { background: rgb(0, 0, 255) } }</style><p>Hi</p>"
        )
        _, preview = _capture(
            html=dark_print, format="pdf", color_scheme="dark", inline=0
        )
        assert preview is not None
        assert rgb(preview.data) == BLUE

    def test_invalid(self) -> None:
        with pytest.raises(ValueError, match="'media' must be"):
            nokap.capture(html=PRINT, media="tv")  # type: ignore[arg-type]


class TestBackground:
    @pytest.mark.parametrize("fmt", ["png", "webp"])
    def test_transparent(self, fmt: str) -> None:
        cap = nokap.capture(html=BOX, format=fmt, background="transparent")
        assert pixel(cap.data, (0, 0))[3] == 0
        # The box is still drawn (near enough, as WebP is lossy)
        box = pixel(cap.data, (60, 40))
        assert all(abs(a - b) <= 3 for a, b in zip(box, (*RED, 255), strict=True))

    def test_transparent_element(self) -> None:
        cap = nokap.capture(
            html=BOX, selector="div", expand=10, background="transparent"
        )
        assert (cap.width, cap.height) == (120, 70)
        assert pixel(cap.data, (0, 0))[3] == 0
        assert pixel(cap.data, (60, 35)) == (*RED, 255)

    def test_a_color(self) -> None:
        cap = nokap.capture(html=BOX, format="jpeg", background="#0000ff")
        assert all(abs(a - b) <= 3 for a, b in zip(rgb(cap.data), BLUE, strict=True))

    def test_the_pages_own_background_wins(self) -> None:
        cap = nokap.capture(html=PRINT, background="transparent")
        assert pixel(cap.data) == (*RED, 255)

    def test_a_tab_doesnt_keep_it(self) -> None:
        nokap.capture(html=BOX, background="transparent")
        assert pixel(nokap.capture(html=BOX).data, (0, 0)) == (255, 255, 255, 255)

    @pytest.mark.parametrize("color", ["transparent", "Transparent", "#0000ff80"])
    def test_no_alpha_in_jpeg(self, color: str) -> None:
        with pytest.raises(ValueError, match="JPEG"):
            nokap.capture(html=BOX, format="jpeg", background=color)

    def test_invalid(self) -> None:
        with pytest.raises(ValueError, match="'background' must be a CSS color"):
            nokap.capture(html=BOX, background="not a color")

    def test_cli(self, tmp_path) -> None:
        from click.testing import CliRunner

        from nokap._cli import cli

        page = tmp_path / "page.html"
        page.write_text(BOX)
        result = CliRunner().invoke(
            cli, ["from-html", str(page), "-", "--background", "transparent"]
        )
        assert result.exit_code == 0, result.output
        assert pixel(result.stdout_bytes, (0, 0))[3] == 0
