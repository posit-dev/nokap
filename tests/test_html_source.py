"""HTML from a string: where its relative paths resolve, and how it gets in."""

from __future__ import annotations

import io
import os
import subprocess
import sys
import tempfile
from collections.abc import Generator
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest

import nokap
from nokap._utils import file_url

try:
    nokap.find_chrome()
    HAS_CHROME = True
except RuntimeError:
    HAS_CHROME = False

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not HAS_CHROME, reason="Chrome not installed"),
]

# An image and a stylesheet, both by relative paths. The stylesheet makes the
# page green, and the image is a blue square at the top left.
PAGE = (
    '<link rel="stylesheet" href="style.css">'
    '<img src="images/logo.png" style="display:block;width:40px;height:40px">'
    '<div style="width:200px;height:100px"></div>'
)
GREEN = (0, 128, 0)
BLUE = (0, 0, 255)


@pytest.fixture(autouse=True)
def cleanup() -> Generator[None]:
    yield
    nokap.close()


@pytest.fixture()
def site(tmp_path: Path) -> Path:
    """A directory with the page's stylesheet and image (with a space in it)."""
    from PIL import Image

    root = tmp_path / "my site"
    (root / "images").mkdir(parents=True)
    (root / "style.css").write_text("body { margin: 0; background: rgb(0, 128, 0) }")
    Image.new("RGB", (40, 40), BLUE).save(root / "images" / "logo.png")
    return root


def colors(data: bytes) -> tuple[tuple[int, ...], tuple[int, ...]]:
    """The colors of the image (top left) and of the page (bottom right)."""
    from PIL import Image

    with Image.open(io.BytesIO(data)) as image:
        rgb = image.convert("RGB")
        return rgb.getpixel((10, 10)), rgb.getpixel((rgb.width - 5, rgb.height - 5))  # type: ignore[return-value]


def loaded(cap: nokap.Capture) -> bool:
    return cap.diagnostics == () and colors(cap.data) == (BLUE, GREEN)


@pytest.fixture()
def server(site: Path) -> Generator[str]:
    """`site`, served over HTTP."""
    handler = partial(SimpleHTTPRequestHandler, directory=str(site))
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    handler.log_message = lambda *args: None  # type: ignore[attr-defined]
    Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()


class TestBaseUrl:
    def test_defaults_to_the_current_directory(
        self, site: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(site)
        assert loaded(nokap.capture(html=PAGE, selector="html"))

    @pytest.mark.parametrize("form", ["path", "str", "slash", "file url", "file"])
    def test_a_directory(self, site: Path, form: str) -> None:
        base = {
            "path": site,
            "str": str(site),
            "slash": f"{site}{os.sep}",
            "file url": file_url(site) + "/",
            # A file's directory, as for a page there
            "file": site / "page.html",
        }[form]
        assert loaded(nokap.capture(html=PAGE, selector="html", base_url=base))

    def test_a_relative_directory(
        self, site: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(site.parent)
        assert loaded(nokap.capture(html=PAGE, selector="html", base_url="my site"))

    def test_a_site(self, server: str) -> None:
        cap = nokap.capture(html=PAGE, selector="html", base_url=f"{server}/")
        assert loaded(cap)

    def test_a_page_on_a_site(self, server: str) -> None:
        cap = nokap.capture(
            html=PAGE.replace('href="', 'href="../').replace('src="', 'src="../'),
            selector="html",
            base_url=f"{server}/docs/page.html",
        )
        assert loaded(cap)

    def test_none_turns_it_off(
        self, site: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(site)
        cap = nokap.capture(html=PAGE, selector="html", base_url=None)
        assert colors(cap.data)[1] == (255, 255, 255)
        assert [d.kind for d in cap.diagnostics] == ["request", "request"]
        assert all(d.severity == "error" for d in cap.diagnostics)
        for problem in cap.diagnostics:
            assert problem.hint is not None and "base_url=None" in problem.hint

    def test_a_missing_file_says_where_it_looked(self, site: Path) -> None:
        cap = nokap.capture(html='<img src="gone.png">' + PAGE, base_url=site)
        (problem,) = cap.diagnostics
        assert problem.kind == "request"
        assert problem.hint is not None and file_url(site) in problem.hint

    def test_from_html(self, site: Path, tmp_path: Path) -> None:
        out = nokap.from_html(PAGE, tmp_path / "out.png", base_url=site)
        assert colors(out.read_bytes()) == (BLUE, GREEN)

    def test_the_page_has_the_base_url(self, site: Path) -> None:
        # Scripts see the page at the base URL, as for a file there
        nokap.capture(
            html="<p>Hi</p>",
            base_url=site,
            wait_js=f"location.href === {file_url(site) + '/'!r}",
            timeout=5,
        )

    def test_other_schemes_are_an_error(self) -> None:
        with pytest.raises(ValueError, match="'base_url' must be a path"):
            nokap.capture(html="<p>Hi</p>", base_url="ftp://example.com/")

    def test_no_temporary_file(
        self, site: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        nokap.capture(html="<p>Start Chrome first</p>")

        def refuse(*args: object, **kwargs: object) -> None:
            raise AssertionError("A temporary file was made")

        for name in ("NamedTemporaryFile", "mkstemp", "mkdtemp", "TemporaryDirectory"):
            monkeypatch.setattr(tempfile, name, refuse)
        before = set(os.listdir(site))
        nokap.from_html(PAGE, tmp_path / "out.png", base_url=site)
        assert set(os.listdir(site)) == before

    def test_large_html(self, site: Path) -> None:
        # Bigger than a data: URL can be
        comment = f"<!-- {'x' * 2_500_000} -->"
        cap = nokap.capture(html=PAGE + comment, base_url=site)
        assert colors(cap.data)[0] == BLUE


class TestEncoding:
    @pytest.mark.parametrize(
        ("encoding", "charset"),
        [
            ("utf-8", "UTF-8"),
            ("latin-1", "windows-1252"),
            ("shift_jis", "Shift_JIS"),
            ("euc_jp", "EUC-JP"),
        ],
    )
    def test_the_page_is_read_with_it(self, encoding: str, charset: str) -> None:
        text = "é" if encoding in ("utf-8", "latin-1") else "日本語"
        nokap.capture(
            html=f"<p>{text}</p>",
            encoding=encoding,
            wait_js=(
                f"document.characterSet === {charset!r} && "
                f"document.body.textContent === {text!r}"
            ),
            timeout=5,
        )


def run_cli(*args: str, input: bytes, cwd: Path) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        [sys.executable, "-c", "from nokap._cli import cli; cli()", *args],
        input=input,
        capture_output=True,
        cwd=cwd,
        timeout=60,
    )


class TestPipes:
    def test_html_in_and_image_out(self, site: Path) -> None:
        result = run_cli(
            "from-html", "-", "-", "-d", "0", input=PAGE.encode(), cwd=site
        )
        assert result.returncode == 0, result.stderr
        assert result.stdout.startswith(b"\x89PNG")
        assert colors(result.stdout) == (BLUE, GREEN)
        assert result.stderr == b""

    def test_html_in_with_a_base_url(self, site: Path, tmp_path: Path) -> None:
        out = tmp_path / "out.webp"
        result = run_cli(
            "from-html", "-", str(out), "--base-url", str(site), "-d", "0",
            input=PAGE.encode(),
            cwd=tmp_path,
        )  # fmt: skip
        assert result.returncode == 0, result.stderr
        # WebP is lossy, so the colors are near the CSS ones
        image, page = colors(out.read_bytes())
        assert all(
            abs(a - b) <= 3 for a, b in zip(image + page, BLUE + GREEN, strict=True)
        )

    def test_a_file_resolves_against_its_directory(
        self, site: Path, tmp_path: Path
    ) -> None:
        page = site / "page.html"
        page.write_text(PAGE)
        result = run_cli(
            "--json", "from-html", str(page), "-", "--format", "jpeg", "-d", "0",
            input=b"",
            cwd=tmp_path,
        )  # fmt: skip
        assert result.returncode == 0, result.stderr
        assert result.stdout.startswith(b"\xff\xd8")
        assert b'"status": "success"' in result.stderr
        assert b'"diagnostics": []' in result.stderr
