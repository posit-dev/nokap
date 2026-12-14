"""block_network, allow_urls and the limits of the MCP server, in Chrome."""

from __future__ import annotations

import io
import time
from collections.abc import Generator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest

import nokap
from nokap._api import _capture
from nokap._policy import Policy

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
SVG = (
    b'<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100">'
    b'<rect width="100" height="100" fill="rgb(255,0,0)"/></svg>'
)
WHITE = 'style="margin:0;background:white"'

# path -> (status, content type, body); "{other}" is the server under
# another name, so another site
ROUTES: dict[str, tuple[int, str, str | bytes]] = {
    "/page.html": (200, "text/html", f'<body {WHITE}><img src="/red.svg"></body>'),
    "/red.svg": (200, "image/svg+xml", SVG),
    "/frame-page.html": (
        200,
        "text/html",
        f'<body {WHITE}><iframe src="{{other}}/frame.html" '
        'style="width:300px;height:200px;border:0"></iframe></body>',
    ),
    "/frame.html": (
        200,
        "text/html",
        '<body style="margin:0;background:rgb(255,0,0)">'
        '<img src="/frame-red.svg"></body>',
    ),
    "/frame-red.svg": (200, "image/svg+xml", SVG),
}

# The paths the server has been asked for
requested: list[str] = []


class Handler(BaseHTTPRequestHandler):
    other = ""

    def do_GET(self) -> None:
        # Full Chrome asks for the site's icon itself, not for the page
        if self.path != "/favicon.ico":
            requested.append(self.path)
        if self.path == "/redirect":
            self.send_response(302)
            self.send_header("Location", "http://169.254.169.254/latest/meta-data/")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        status, kind, body = ROUTES.get(self.path, (404, "text/plain", "not found"))
        if isinstance(body, str):
            body = body.replace("{other}", self.other).encode()
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_: object) -> None:
        pass


@pytest.fixture(scope="module")
def server() -> Generator[str]:
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as httpd:
        httpd.daemon_threads = True
        Handler.other = f"http://localhost:{httpd.server_port}"
        Thread(target=httpd.serve_forever, daemon=True).start()
        yield f"http://127.0.0.1:{httpd.server_port}"
        httpd.shutdown()


@pytest.fixture
def other(server: str) -> str:
    return Handler.other


@pytest.fixture(autouse=True)
def cleanup() -> Generator[None]:
    requested.clear()
    yield
    nokap.close()


def has_red(data: bytes) -> bool:
    from PIL import Image

    with Image.open(io.BytesIO(data)) as image:
        colors = image.convert("RGB").getcolors(maxcolors=1 << 24) or []
        return any(color == RED for _, color in colors)


def blocked(capture: nokap.Capture) -> list[str | None]:
    return [d.url for d in capture.diagnostics if d.kind == "blocked"]


class TestBlockNetwork:
    def test_blocks_what_the_page_loads(self, server: str) -> None:
        cap = nokap.capture(f"{server}/page.html", block_network=True)
        assert requested == ["/page.html"]
        assert not has_red(cap.data)
        (problem,) = cap.diagnostics
        assert problem == nokap.Diagnostic(
            "blocked",
            "warning",
            f"Blocked {server}/red.svg: the network is blocked.",
            url=f"{server}/red.svg",
        )

    def test_without_it_the_page_loads_everything(self, server: str) -> None:
        cap = nokap.capture(f"{server}/page.html")
        assert requested == ["/page.html", "/red.svg"]
        assert has_red(cap.data) and cap.diagnostics == ()

    def test_html(self, server: str) -> None:
        html = f'<body {WHITE}><img src="{server}/red.svg"></body>'
        cap = nokap.capture(html=html, block_network=True)
        assert requested == []
        assert blocked(cap) == [f"{server}/red.svg"]
        assert not has_red(cap.data)

    def test_data_urls_still_load(self) -> None:
        import base64

        data = "data:image/svg+xml;base64," + base64.b64encode(SVG).decode()
        cap = nokap.capture(html=f'<img src="{data}">', block_network=True)
        assert has_red(cap.data) and cap.diagnostics == ()

    def test_local_files(self, tmp_path: Path) -> None:
        (tmp_path / "red.svg").write_bytes(SVG)
        page = tmp_path / "page.html"
        page.write_text(f'<body {WHITE}><img src="red.svg"></body>')
        cap = nokap.capture(page, block_network=True)
        assert blocked(cap) == [(tmp_path / "red.svg").resolve().as_uri()]
        assert not has_red(cap.data)

    def test_a_frame_from_another_site(self, server: str, other: str) -> None:
        cap = nokap.capture(f"{server}/frame-page.html", block_network=True)
        assert requested == ["/frame-page.html"]
        assert blocked(cap) == [f"{other}/frame.html"]
        assert not has_red(cap.data)

    def test_a_redirect_from_the_page(self, server: str) -> None:
        with pytest.raises(nokap.BlockedError) as caught:
            nokap.capture(f"{server}/redirect", block_network=True)
        assert caught.value.target == f"{server}/redirect"
        assert caught.value.reason == (
            "it led to http://169.254.169.254/latest/meta-data/, and the network "
            "is blocked"
        )

    def test_webshot(self, server: str, tmp_path: Path) -> None:
        out = tmp_path / "page.png"
        nokap.webshot(f"{server}/page.html", out, block_network=True)
        assert requested == ["/page.html"]
        assert not has_red(out.read_bytes())


class TestAllowUrls:
    def test_allows_what_matches(self, server: str) -> None:
        cap = nokap.capture(f"{server}/page.html", allow_urls=["127.0.0.1:*"])
        assert requested == ["/page.html", "/red.svg"]
        assert has_red(cap.data) and cap.diagnostics == ()

    def test_blocks_what_doesnt(self, server: str, other: str) -> None:
        cap = nokap.capture(f"{server}/frame-page.html", allow_urls="127.0.0.1:*")
        assert requested == ["/frame-page.html"]
        assert blocked(cap) == [f"{other}/frame.html"]
        assert not has_red(cap.data)

    def test_inside_a_frame_from_another_site(self, server: str, other: str) -> None:
        # Chrome loads the frame in a process of its own
        cap = nokap.capture(
            f"{server}/frame-page.html", allow_urls=[f"{other}/frame.html"]
        )
        assert requested == ["/frame-page.html", "/frame.html"]
        assert blocked(cap) == [f"{other}/frame-red.svg"]

    def test_the_page_asked_for_needn_t_match(self, server: str) -> None:
        cap = nokap.capture(f"{server}/page.html", allow_urls=["example.com"])
        assert requested == ["/page.html"]
        assert blocked(cap) == [f"{server}/red.svg"]


class TestLimits:
    """The limits the MCP server sets, which the library doesn't by default."""

    def test_metadata_address(self) -> None:
        url = "http://169.254.169.254/latest/meta-data/"
        start = time.monotonic()
        with pytest.raises(nokap.BlockedError) as caught:
            _capture(url, policy=Policy(block_metadata=True))
        assert time.monotonic() - start < 5
        assert str(caught.value) == (
            f"Can't load {url!r}: it's a cloud metadata or link-local address."
        )

    def test_a_redirect_to_one(self, server: str) -> None:
        with pytest.raises(nokap.BlockedError, match="metadata or link-local"):
            _capture(f"{server}/redirect", policy=Policy(block_metadata=True))

    def test_a_subresource_on_one(self) -> None:
        html = '<img src="http://[::ffff:169.254.169.254]/latest/x.png"><p>x</p>'
        cap, _ = _capture(html=html, policy=Policy(block_metadata=True))
        (url,) = blocked(cap)
        assert url is not None and "[::ffff:a9fe:a9fe]" in url

    @pytest.fixture
    def root(self, tmp_path: Path) -> Path:
        root, outside = tmp_path / "root", tmp_path / "outside"
        root.mkdir()
        outside.mkdir()
        (outside / "secret.html").write_text(
            '<body style="margin:0;background:rgb(255,0,0)">secret</body>'
        )
        (outside / "red.svg").write_bytes(SVG)
        return root

    def test_files_outside_the_directories(self, root: Path) -> None:
        outside = root.parent / "outside"
        page = root / "page.html"
        page.write_text(
            f'<body {WHITE}><img src="../outside/red.svg">'
            f'<iframe src="{(outside / "secret.html").as_uri()}"></iframe></body>'
        )
        cap, _ = _capture(page, policy=Policy.of(allow_files=[root]))
        assert sorted(map(str, blocked(cap))) == [
            (outside / "red.svg").resolve().as_uri(),
            (outside / "secret.html").resolve().as_uri(),
        ]
        assert not has_red(cap.data)

    def test_a_page_outside_them(self, root: Path) -> None:
        secret = root.parent / "outside" / "secret.html"
        out = root / "secret.png"
        with pytest.raises(nokap.BlockedError, match="outside the directories"):
            _capture(secret, file=out, policy=Policy.of(allow_files=[root]))
        assert not out.exists()

    def test_html_based_outside_them(self, root: Path) -> None:
        html = f'<body {WHITE}><img src="red.svg"></body>'
        cap, _ = _capture(
            html=html,
            base_url=root.parent / "outside",
            policy=Policy.of(allow_files=[root]),
        )
        assert len(blocked(cap)) == 1
        assert not has_red(cap.data)


def test_websockets_from_html_are_stopped_offline() -> None:
    import socket

    # A connection is enough: Chrome opens one before the WebSocket handshake
    with socket.create_server(("127.0.0.1", 0)) as listener:
        listener.settimeout(0.2)
        port = listener.getsockname()[1]
        html = f'<p>x</p><script>new WebSocket("ws://127.0.0.1:{port}/")</script>'

        def connected(**options: object) -> bool:
            nokap.capture(html=html, delay=1, **options)  # type: ignore[arg-type]
            try:
                listener.accept()[0].close()
            except TimeoutError:
                return False
            return True

        assert connected()
        assert not connected(block_network=True)


def test_the_command_line(server: str, tmp_path: Path) -> None:
    from click.testing import CliRunner

    from nokap._cli import cli

    page = tmp_path / "page.html"
    page.write_text(f'<body {WHITE}><img src="{server}/red.svg"></body>')
    out = tmp_path / "page.png"
    result = CliRunner().invoke(
        cli, ["from-html", str(page), str(out), "--block-network"]
    )
    assert result.exit_code == 0, result.output
    assert requested == []
    assert f"Blocked {server}/red.svg" in result.output
    assert not has_red(out.read_bytes())

    result = CliRunner().invoke(
        cli, ["webshot", f"{server}/page.html", str(out), "--allow-url", "127.0.0.1:*"]
    )
    assert result.exit_code == 0, result.output
    assert requested == ["/page.html", "/red.svg"]
    assert has_red(out.read_bytes())


def test_networkidle_with_a_frame_from_another_site(server: str) -> None:
    # Chrome moves the frame to another process, and its requests with it
    start = time.monotonic()
    cap = nokap.capture(
        f"{server}/frame-page.html", wait_until="networkidle", timeout=10
    )
    assert time.monotonic() - start < 5
    assert "/frame.html" in requested
    assert has_red(cap.data)
