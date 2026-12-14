import base64
import inspect
import io
import json
import os
from pathlib import Path

import pytest

import nokap
from nokap import Capture
from nokap._capture import measure, resolve_format

Image = pytest.importorskip("PIL.Image")


def encode(
    fmt: str, size: tuple[int, int], mode: str = "RGB", **options: object
) -> bytes:
    buffer = io.BytesIO()
    Image.new(mode, size).save(buffer, fmt, **options)
    return buffer.getvalue()


class TestResolveFormat:
    @pytest.mark.parametrize(
        ("file", "expected"),
        [
            ("a.png", "png"),
            ("a.JPG", "jpeg"),
            ("a.jpeg", "jpeg"),
            ("a.webp", "webp"),
            ("a.pdf", "pdf"),
            ("a.gif", "png"),
            ("a", "png"),
        ],
    )
    def test_from_the_extension(self, file: str, expected: str) -> None:
        assert resolve_format(Path(file), None) == expected

    def test_png_without_file_or_format(self) -> None:
        assert resolve_format(None, None) == "png"

    @pytest.mark.parametrize(("name", "expected"), [("JPG", "jpeg"), ("pdf", "pdf")])
    def test_format_without_file(self, name: str, expected: str) -> None:
        assert resolve_format(None, name) == expected

    def test_format_names_an_unknown_extension(self) -> None:
        assert resolve_format(Path("out.img"), "webp") == "webp"

    def test_format_that_agrees_with_the_extension(self) -> None:
        assert resolve_format(Path("out.jpg"), "jpeg") == "jpeg"

    def test_format_that_contradicts_the_extension(self) -> None:
        with pytest.raises(ValueError, match="doesn't match"):
            resolve_format(Path("out.png"), "pdf")

    def test_unknown_format(self) -> None:
        with pytest.raises(ValueError, match="Unknown format 'gif'"):
            resolve_format(None, "gif")


class TestMeasure:
    @pytest.mark.parametrize(
        ("fmt", "options"),
        [
            ("png", {}),
            ("jpeg", {}),
            ("jpeg", {"progressive": True}),
            ("webp", {}),
            ("webp", {"lossless": True}),
        ],
    )
    def test_images(self, fmt: str, options: dict[str, object]) -> None:
        assert measure(encode(fmt, (321, 123), **options), fmt) == (321, 123)  # type: ignore[arg-type]

    def test_webp_extended(self) -> None:
        # VP8X: written when the image has an alpha channel
        data = encode("webp", (40, 30), mode="RGBA")
        assert data[12:16] == b"VP8X"
        assert measure(data, "webp") == (40, 30)

    def test_pdf(self) -> None:
        data = b"%PDF-1.4\n1 0 obj << /Type /Page /MediaBox [0 0 612.5 791.6] >>"
        assert measure(data, "pdf") == (612, 792)

    @pytest.mark.parametrize("fmt", ["jpeg", "webp", "pdf"])
    def test_unreadable(self, fmt: str) -> None:
        with pytest.raises(ValueError):
            measure(b"\xff\xd8" + b"\0" * 40, fmt)  # type: ignore[arg-type]


class TestCapture:
    DATA = b"\x89PNG\r\n\x1a\n"

    def make(self, **fields: object) -> Capture:
        return Capture(data=self.DATA, format="png", width=4, height=3, **fields)  # type: ignore[arg-type]

    def test_encodings(self) -> None:
        cap = self.make()
        assert cap.mime_type == "image/png"
        assert base64.b64decode(cap.base64()) == self.DATA
        assert cap.data_url() == "data:image/png;base64," + cap.base64()

    def test_repr_leaves_out_the_data(self) -> None:
        assert "data=" not in repr(self.make())

    def test_save(self, tmp_path: Path) -> None:
        out = self.make().save(tmp_path / "new" / "shot.png")
        assert out == (tmp_path / "new" / "shot.png").resolve()
        assert out.read_bytes() == self.DATA

    def test_to_dict(self, tmp_path: Path) -> None:
        problem = nokap.Diagnostic("console", "warning", "console.warn: x", line=3)
        cap = self.make(
            url="https://example.com/",
            path=tmp_path,
            timing={"wait": 1},
            diagnostics=(problem,),
        )
        result = cap.to_dict()
        assert result == {
            "format": "png",
            "mime_type": "image/png",
            "width": 4,
            "height": 3,
            "bytes": len(self.DATA),
            "url": "https://example.com/",
            "path": str(tmp_path),
            "timing": {"wait": 1},
            "diagnostics": [
                {
                    "kind": "console",
                    "severity": "warning",
                    "message": "console.warn: x",
                    "hint": None,
                    "url": None,
                    "line": 3,
                }
            ],
        }
        json.dumps(result)
        assert cap.to_dict(data=True)["data"] == cap.base64()


class TestArguments:
    @pytest.mark.parametrize(
        "sources", [{}, {"url": "https://example.com", "html": "<p>x</p>"}]
    )
    def test_exactly_one_source(self, sources: dict[str, str]) -> None:
        with pytest.raises(ValueError, match="exactly one"):
            nokap.capture(**sources)

    @pytest.mark.parametrize("quality", [-1, 101])
    def test_quality_range(self, quality: int) -> None:
        with pytest.raises(ValueError, match="quality"):
            nokap.capture(html="<p>x</p>", format="jpeg", quality=quality)

    def test_wait_until_values(self) -> None:
        with pytest.raises(ValueError, match="'wait_until' must be"):
            nokap.capture(html="<p>x</p>", wait_until="idle")  # type: ignore[arg-type]

    @pytest.mark.parametrize("timeout", [0, -1])
    def test_timeout_is_positive(self, timeout: float) -> None:
        with pytest.raises(ValueError, match="'timeout' must be a positive"):
            nokap.capture(html="<p>x</p>", timeout=timeout)

    @pytest.mark.parametrize("option", ["max_size", "max_pixels"])
    @pytest.mark.parametrize("limit", [0, -1])
    def test_size_limits_are_positive(self, option: str, limit: int) -> None:
        with pytest.raises(ValueError, match=f"'{option}' must be a positive"):
            nokap.capture(html="<p>x</p>", **{option: limit})

    def test_capture_takes_the_same_options_as_the_mcp_capture(self) -> None:
        from nokap._api import _capture

        options = dict(inspect.signature(_capture).parameters)
        # Besides those only the MCP server sets
        del options["inline"], options["policy"]
        assert options == dict(inspect.signature(nokap.capture).parameters)

    def test_from_html_rejects_capture_only_options(self) -> None:
        with pytest.raises(TypeError, match="format"):
            nokap.from_html("<p>x</p>", format="png")


try:
    nokap.find_chrome()
    HAS_CHROME = True
except RuntimeError:
    HAS_CHROME = False


@pytest.mark.integration
@pytest.mark.skipif(not HAS_CHROME, reason="Chrome not installed")
class TestCaptureIntegration:
    # Stripes, so lower quality makes a smaller file
    HTML = (
        '<body style="margin:0"><div id="box" style="width:150px;height:40px;'
        'background:repeating-linear-gradient(45deg,#f00 0 3px,#00f 3px 7px)">'
        "</div></body>"
    )

    @pytest.fixture(autouse=True)
    def cleanup(self):
        yield
        nokap.close()

    def test_bytes_without_a_file(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(tmp_path)
        cap = nokap.capture(html=self.HTML, selector="#box", zoom=2, delay=0)
        assert cap.data.startswith(b"\x89PNG")
        assert (cap.format, cap.width, cap.height) == ("png", 300, 80)
        assert cap.path is None and cap.url is None
        assert set(cap.timing) == {"launch", "navigate", "wait", "capture"}
        assert os.listdir(tmp_path) == []
        with Image.open(io.BytesIO(cap.data)) as image:
            assert image.size == (300, 80)

    @pytest.mark.parametrize("fmt", ["jpeg", "webp"])
    def test_lossy_formats_and_quality(self, fmt: str) -> None:
        high = nokap.capture(
            html=self.HTML, selector="#box", format=fmt, quality=95, delay=0
        )
        low = nokap.capture(
            html=self.HTML, selector="#box", format=fmt, quality=5, delay=0
        )
        assert (high.width, high.height) == (low.width, low.height) == (150, 40)
        assert high.mime_type == f"image/{fmt}"
        assert len(low.data) < len(high.data)

    def test_writes_file_and_reports_url(self, tmp_path: Path) -> None:
        source = tmp_path / "page.html"
        source.write_text(self.HTML)
        out = tmp_path / "out" / "box.png"
        cap = nokap.capture(source, file=out, selector="#box", delay=0)
        assert cap.path == out.resolve()
        assert out.read_bytes() == cap.data
        assert cap.url == source.resolve().as_uri()

    @pytest.mark.parametrize(
        ("options", "size"),
        [
            ({}, (612, 792)),
            ({"landscape": True}, (792, 612)),
            # Chrome rounds the paper size: 595.4 x 842.4 and 112.5 x 30 pt
            ({"page_size": "a4"}, (595, 842)),
            ({"selector": "#box"}, (112, 30)),
        ],
    )
    def test_pdf_size(self, options: dict[str, object], size: tuple[int, int]) -> None:
        cap = nokap.capture(html=self.HTML, format="pdf", delay=0, **options)  # type: ignore[arg-type]
        assert cap.data.startswith(b"%PDF")
        assert (cap.width, cap.height) == pytest.approx(size, abs=1)

    def test_renderer_capture(self) -> None:
        with nokap.Renderer() as renderer:
            cap = renderer.capture(html=self.HTML, selector="#box", delay=0)
        assert (cap.width, cap.height) == (150, 40)

    def test_webshot_still_returns_the_path(self, tmp_path: Path) -> None:
        out = tmp_path / "shot.jpg"
        assert nokap.from_html(self.HTML, out, quality=50) == out.resolve()
        with Image.open(out) as image:
            assert image.format == "JPEG"


@pytest.mark.integration
@pytest.mark.skipif(not HAS_CHROME, reason="Chrome not installed")
class TestMaxSize:
    WIDE = (
        '<body style="margin:0"><div id="wide" style="width:3000px;height:1000px;'
        'background:linear-gradient(90deg,#f00,#00f)"></div></body>'
    )

    @pytest.fixture(autouse=True)
    def cleanup(self):
        yield
        nokap.close()

    def shot(self, **options: object) -> tuple[int, int]:
        cap = nokap.capture(html=self.WIDE, delay=0, **options)  # type: ignore[arg-type]
        assert measure(cap.data, cap.format) == (cap.width, cap.height)
        return cap.width, cap.height

    @pytest.mark.parametrize("zoom", [1, 2])
    def test_long_edge_is_capped(self, zoom: int) -> None:
        assert self.shot(selector="#wide", zoom=zoom, max_size=1568) == (1568, 523)

    def test_area_is_capped(self) -> None:
        width, height = self.shot(selector="#wide", max_pixels=1_000_000)
        assert width * height <= 1_000_000
        assert width * height > 990_000
        assert width / height == pytest.approx(3, abs=0.01)

    def test_whole_page_is_capped(self) -> None:
        assert self.shot(selector=None, max_size=800) == (800, 267)

    def test_smaller_image_is_unchanged(self) -> None:
        assert self.shot(selector="#wide", max_size=5000) == (3000, 1000)
        assert self.shot(selector=None) == (3000, 1000)

    def test_pdf_ignores_the_limits(self) -> None:
        cap = nokap.capture(html=self.WIDE, format="pdf", max_size=10, delay=0)
        assert (cap.width, cap.height) == pytest.approx((612, 792), abs=1)


@pytest.mark.integration
@pytest.mark.skipif(not HAS_CHROME, reason="Chrome not installed")
class TestInlineImage:
    """The smaller image the MCP server shows the model, beside the capture."""

    @pytest.fixture(autouse=True)
    def cleanup(self):
        yield
        nokap.close()

    def test_scaled_copy_beside_the_full_capture(self) -> None:
        from nokap._api import _capture

        cap, image = _capture(
            html=TestMaxSize.WIDE, selector="#wide", zoom=2, inline=1568, delay=0
        )
        assert (cap.width, cap.height) == (6000, 2000)
        assert image is not None
        assert (image.format, image.width, image.height) == ("png", 1568, 523)
        assert measure(image.data, "png") == (1568, 523)
        assert "inline" in cap.timing

    def test_small_capture_is_shown_as_is(self) -> None:
        from nokap._api import _capture

        cap, image = _capture(
            html=TestMaxSize.WIDE, selector="#wide", inline=0, delay=0
        )
        assert image is not None and image.data == cap.data

    def test_big_png_is_shown_as_webp(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from nokap._api import _capture

        monkeypatch.setattr("nokap._screenshot.INLINE_PNG_LIMIT", 100)
        cap, image = _capture(
            html=TestMaxSize.WIDE, selector="#wide", inline=0, delay=0
        )
        assert cap.format == "png"
        assert image is not None and image.format == "webp"
        assert (image.width, image.height) == (3000, 1000)

    @pytest.mark.parametrize(
        ("options", "size"),
        [
            # The printable area, less the half-inch margins, at 96 px an inch
            ({}, (720, 960)),
            ({"page_size": "a4", "landscape": True}, (1027, 698)),
            ({"selector": "#wide"}, (1568, 523)),
        ],
    )
    def test_pdf_preview(
        self, options: dict[str, object], size: tuple[int, int]
    ) -> None:
        from nokap._api import _capture

        cap, image = _capture(
            html=TestMaxSize.WIDE,
            format="pdf",
            inline=1568,
            delay=0,
            **options,  # type: ignore[arg-type]
        )
        assert cap.data.startswith(b"%PDF")
        assert image is not None and image.format == "png"
        assert measure(image.data, "png") == size
