import os
import shlex
import sys
from pathlib import Path

import pytest

import nokap

# Skip all tests if Chrome is not available
try:
    nokap.find_chrome()
    HAS_CHROME = True
except RuntimeError:
    HAS_CHROME = False

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not HAS_CHROME, reason="Chrome not installed"),
]


@pytest.fixture(autouse=True)
def cleanup():
    """Ensure browser is closed after each test."""
    yield
    nokap.close()


@pytest.mark.parametrize(
    ("environment", "explicit", "expected"),
    [
        (None, None, "websocket" if sys.platform == "win32" else "pipe"),
        ("websocket", None, "websocket"),
        ("pipe", "websocket", "websocket"),
        pytest.param(
            "pipe",
            None,
            "pipe",
            marks=pytest.mark.skipif(sys.platform == "win32", reason="POSIX pipes"),
        ),
        pytest.param(
            "websocket",
            "pipe",
            "pipe",
            marks=pytest.mark.skipif(sys.platform == "win32", reason="POSIX pipes"),
        ),
    ],
)
def test_chrome_transport(monkeypatch, environment, explicit, expected):
    if environment is None:
        monkeypatch.delenv("NOKAP_TRANSPORT", raising=False)
    else:
        monkeypatch.setenv("NOKAP_TRANSPORT", environment)
    with nokap.Chrome(transport=explicit) as chrome:
        assert chrome.transport == expected
        if expected == "websocket":
            assert chrome.ws_url.startswith(f"ws://127.0.0.1:{chrome.port}/")
        else:
            with pytest.raises(RuntimeError, match="no WebSocket URL"):
                _ = chrome.ws_url
            with pytest.raises(RuntimeError, match="no debugging port"):
                _ = chrome.port


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX executable fixture")
@pytest.mark.parametrize("transport", ["websocket", "pipe"])
def test_chrome_executable_name_on_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, transport: str
) -> None:
    browser_path = nokap.find_chrome()
    bin_dir = tmp_path / "browser bin"
    bin_dir.mkdir()
    executable = bin_dir / "browser-on-path"
    executable.write_text(f'#!/bin/sh\nexec {shlex.quote(browser_path)} "$@"\n')
    executable.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir), prepend=os.pathsep)

    with nokap.Chrome(path=executable.name, transport=transport) as browser:
        assert browser.is_alive()
        assert browser.transport == transport


class TestWebshot:
    def test_screenshot_url(self, tmp_path):
        out = tmp_path / "example.png"
        result = nokap.webshot("https://www.google.com", out)
        assert result == out
        assert out.exists()
        assert out.stat().st_size > 0

    def test_screenshot_local_html(self, tmp_path):
        html_file = tmp_path / "test.html"
        html_file.write_text("<html><body><h1>Hello</h1></body></html>")
        out = tmp_path / "test.png"
        result = nokap.webshot(html_file, out)
        assert result == out
        assert out.exists()

    def test_screenshot_with_selector(self, tmp_path):
        html_file = tmp_path / "test.html"
        html_file.write_text(
            "<html><body><div id='target' style='width:100px;height:100px;"
            "background:red;'>Box</div></body></html>"
        )
        out = tmp_path / "test.png"
        result = nokap.webshot(html_file, out, selector="#target")
        assert result == out
        assert out.exists()

    def test_screenshot_jpeg(self, tmp_path):
        out = tmp_path / "example.jpg"
        result = nokap.webshot("https://www.google.com", out)
        assert result == out
        assert out.exists()

    def test_pdf(self, tmp_path):
        out = tmp_path / "example.pdf"
        result = nokap.webshot("https://www.google.com", out)
        assert result == out
        assert out.exists()
        # PDF files start with %PDF
        assert out.read_bytes()[:4] == b"%PDF"


class TestFromHtml:
    def test_basic_html(self, tmp_path):
        out = tmp_path / "test.png"
        result = nokap.from_html("<h1>Hello World</h1>", out)
        assert result == out
        assert out.exists()

    def test_html_with_selector(self, tmp_path):
        html = """
        <html><body>
            <div>Outside</div>
            <table><tr><td>Cell</td></tr></table>
        </body></html>
        """
        out = tmp_path / "table.png"
        result = nokap.from_html(html, out, selector="table")
        assert result == out
        assert out.exists()

    def test_html_with_zoom(self, tmp_path):
        out = tmp_path / "zoomed.png"
        result = nokap.from_html("<h1>Big</h1>", out, zoom=2)
        assert result == out
        assert out.exists()

    def test_html_to_pdf(self, tmp_path):
        out = tmp_path / "test.pdf"
        result = nokap.from_html("<h1>PDF Test</h1>", out)
        assert result == out
        assert out.read_bytes()[:4] == b"%PDF"

    def test_html_to_element_pdf(self, tmp_path):
        """Element-bounded PDF: sized to fit the selector element."""
        html = """
        <html><body>
            <div>Header content</div>
            <table id="target" style="border-collapse:collapse;">
                <tr><td style="border:1px solid #000;padding:8px;">Cell A</td>
                    <td style="border:1px solid #000;padding:8px;">Cell B</td></tr>
                <tr><td style="border:1px solid #000;padding:8px;">Cell C</td>
                    <td style="border:1px solid #000;padding:8px;">Cell D</td></tr>
            </table>
            <div>Footer content</div>
        </body></html>
        """
        out = tmp_path / "element.pdf"
        result = nokap.from_html(html, out, selector="#target", expand=10)
        assert result == out
        assert out.exists()
        assert out.read_bytes()[:4] == b"%PDF"
        # Element PDF should be smaller than a full-page PDF
        full_out = tmp_path / "full.pdf"
        nokap.from_html(html, full_out)
        assert out.stat().st_size < full_out.stat().st_size

    @pytest.mark.parametrize("selector", ["#target", None])
    def test_element_pdf_on_a_tall_page_is_one_page(self, tmp_path, selector):
        """A short element on a long page gives one page, not one per page height."""
        html = """
        <html><body style="margin:0">
            <div style="height:1500px">Above</div>
            <div id="target" style="width:300px;height:100px;background:red">X</div>
            <div style="height:1500px">Below</div>
        </body></html>
        """
        out = tmp_path / "element.pdf"
        if selector:
            nokap.from_html(html, out, selector=selector)
        else:
            nokap.from_html(html, out, selector=None, cliprect=(0, 1500, 300, 100))
        data = out.read_bytes()
        assert b"/Count 1" in data
        assert data.count(b"/MediaBox") == 1

    # A wide element elsewhere on the page used to make Chrome shrink the
    # print to fit, and a fixed element shrank to its content's width.
    WIDE = '<div style="width:3000px;height:10px"></div>'

    @pytest.mark.parametrize(("expand", "pad"), [(None, 0), (10, 10)])
    def test_element_pdf_keeps_the_element_size_and_layout(self, tmp_path, expand, pad):
        html = f"""
        <html><body style="margin:0">
            <div style="height:50px"></div>
            <div style="width:600px;padding:0 40px">
                <div id="t" style="display:flex;justify-content:center;
                    background:#0000ff">
                    <div style="width:100px;height:60px;background:#ff0000"></div>
                </div>
            </div>
            {self.WIDE}
        </body></html>
        """
        out = tmp_path / "element.pdf"
        nokap.from_html(html, out, selector="#t", expand=expand, print_background=True)
        size, rects = _pdf_fills(out)
        assert size == _near((600 + 2 * pad, 60 + 2 * pad))
        assert rects["blue"] == _near([(pad, pad, 600 + pad, 60 + pad)])
        assert rects["red"] == _near([(250 + pad, pad, 350 + pad, 60 + pad)])

    def test_element_pdf_places_each_listed_element(self, tmp_path):
        html = f"""
        <html><body style="margin:0">
            <div id="a" style="position:absolute;left:0;top:50px;
                width:100px;height:40px;background:#ff0000"></div>
            <div id="b" style="position:absolute;left:300px;top:150px;
                width:50px;height:50px;background:#0000ff"></div>
            {self.WIDE}
        </body></html>
        """
        out = tmp_path / "element.pdf"
        nokap.from_html(html, out, selector=["#a", "#b"], print_background=True)
        size, rects = _pdf_fills(out)
        assert size == _near((350, 150))
        assert rects["red"] == _near([(0, 0, 100, 40)])
        assert rects["blue"] == _near([(300, 100, 350, 150)])

    def test_element_pdf_shows_only_the_first_match(self, tmp_path):
        html = """
        <html><body style="margin:0">
            <div class="box" style="width:100px;height:40px;background:#ff0000">
            </div>
            <div class="box" style="width:200px;height:40px;background:#0000ff">
            </div>
        </body></html>
        """
        out = tmp_path / "element.pdf"
        nokap.from_html(html, out, selector=".box", print_background=True)
        size, rects = _pdf_fills(out)
        assert size == _near((100, 40))
        assert rects["red"] == _near([(0, 0, 100, 40)])
        assert "blue" not in rects

    def test_cliprect_pdf_keeps_the_page_layout(self, tmp_path):
        html = f"""
        <html><body style="margin:0">
            <div style="position:absolute;left:150px;top:100px;
                width:100px;height:50px;background:#ff0000"></div>
            {self.WIDE}
        </body></html>
        """
        out = tmp_path / "region.pdf"
        nokap.from_html(
            html,
            out,
            selector=None,
            cliprect=(100, 50, 400, 200),
            print_background=True,
        )
        size, rects = _pdf_fills(out)
        assert size == _near((400, 200))
        assert rects["red"] == _near([(50, 50, 150, 100)])


def _near(expected, tol: float = 1):
    """`pytest.approx` for nested tuples and lists of PDF coordinates in px."""
    if isinstance(expected, (list, tuple)):
        return type(expected)(_near(v, tol) for v in expected)
    return pytest.approx(expected, abs=tol)


_COLORS = {(1.0, 0.0, 0.0): "red", (0.0, 0.0, 1.0): "blue"}


def _pdf_fills(path: Path):
    """
    Page size and filled rectangles of a one-page Chrome PDF, in CSS px from
    the top left, keyed by fill colour (only the colours in `_COLORS`).
    """
    import re
    import zlib

    data = path.read_bytes()
    box = re.search(rb"/MediaBox\s*\[([^\]]*)\]", data)
    assert box is not None
    _, _, width, height = (float(v) for v in box.group(1).split())

    def px(v: float) -> float:
        return round(v / 0.75, 1)

    rects: dict[str, list[tuple[float, ...]]] = {}
    for m in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", data, re.S):
        try:
            text = zlib.decompress(m.group(1)).decode("ascii")
        except (zlib.error, UnicodeDecodeError):
            continue
        ctm = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
        stack: list[tuple[float, ...]] = []
        args: list[float] = []
        fill = None
        pending: list[tuple[float, ...]] = []
        for tok in re.findall(r"[-+]?(?:\d+\.?\d*|\.\d+)|[A-Za-z*']+|/\S+", text):
            if tok[0].isdigit() or tok[0] in "+-.":
                args.append(float(tok))
                continue
            if tok == "q":
                stack.append(ctm)
            elif tok == "Q":
                ctm = stack.pop()
            elif tok == "cm":
                a, b, c, d, e, f = args[-6:]
                A, B, C, D, E, F = ctm
                ctm = (
                    a * A + b * C,
                    a * B + b * D,
                    c * A + d * C,
                    c * B + d * D,
                    e * A + f * C + E,
                    e * B + f * D + F,
                )
            elif tok == "rg":
                fill = _COLORS.get(tuple(args[-3:]))
            elif tok == "re":
                x, y, w, h = args[-4:]
                a, b, c, d, e, f = ctm
                xs = [a * px_ + c * py + e for px_ in (x, x + w) for py in (y, y + h)]
                ys = [b * px_ + d * py + f for px_ in (x, x + w) for py in (y, y + h)]
                pending.append((min(xs), height - max(ys), max(xs), height - min(ys)))
            elif tok in ("f", "f*") and fill is not None:
                for r in pending:
                    rects.setdefault(fill, []).append(tuple(px(v) for v in r))
            if tok in ("f", "f*", "n", "S", "B", "B*"):
                pending = []
            if not tok.startswith("/"):
                args = []
    return (px(width), px(height)), rects


class TestGreatTables:
    """Test integration with great_tables."""

    gt = pytest.importorskip("great_tables")

    def test_gt_table_snapshot(self, tmp_path):
        """Capture a GT table as a PNG, matching the nokap-test.qmd workflow."""
        pytest.importorskip("pandas")
        from great_tables import GT, exibble

        html = GT(exibble).as_raw_html(make_page=True, all_important=True)
        out = tmp_path / "gt_table.png"
        result = nokap.from_html(html, out, selector="table", zoom=2, expand=5)
        assert result == out
        assert out.exists()
        # A rendered GT table should produce a substantial image
        assert out.stat().st_size > 5000
