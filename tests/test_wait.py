import logging
import time
from collections.abc import Generator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.parse import quote

import pytest

import nokap
from nokap._session import Session
from nokap._wait import wait_for_conditions

try:
    nokap.find_chrome()
    HAS_CHROME = True
except RuntimeError:
    HAS_CHROME = False

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not HAS_CHROME, reason="Chrome not installed"),
]

BOX = '<div id="box" style="width:120px;height:30px;background:teal"></div>'

# Adds the box after `ms` milliseconds and then sets `window.ready`
LATE_BOX = """
<body style="margin:0"><script>
setTimeout(() => {
    document.body.insertAdjacentHTML("beforeend", %r);
    window.ready = true;
}, %d);
</script></body>
"""


def late_box(ms: int = 500) -> str:
    return LATE_BOX % (BOX, ms)


def fetch_page(path: str) -> tuple[int, str, bytes, float]:
    """A page that fetches `path` after it loads, and then adds the box."""
    body = (
        f'<body style="margin:0"><script>setTimeout(() => fetch("{path}")'
        ".then(r => r.text()).then(t => document.body.insertAdjacentHTML("
        f"\"beforeend\", '{BOX}')), 200);</script></body>"
    )
    return (200, "text/html", body.encode(), 0)


# path -> (status, content type, body, seconds to wait before answering)
ROUTES: dict[str, tuple[int, str, bytes, float]] = {
    "/fetch.html": fetch_page("/slow-text"),
    "/slow-text": (200, "text/plain", b"done", 0.8),
    "/slower-fetch.html": fetch_page("/slower-text"),
    "/slower-text": (200, "text/plain", b"done", 2),
    "/hang.html": fetch_page("/hang-text"),
    "/hang-text": (200, "text/plain", b"done", 10),
    "/slow-image.html": (200, "text/html", b'<img src="/slow.png">' + BOX.encode(), 0),
    "/slow.png": (204, "image/png", b"", 10),
    "/missing.html": (
        200,
        "text/html",
        b'<img src="/nothing.png"><img src="http://localhost:1/x.png">' + BOX.encode(),
        0,
    ),
    "/gone.html": (404, "text/html", b"<h1>Not here</h1>", 0),
    "/slow-page.html": (200, "text/html", BOX.encode(), 3),
}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        status, kind, body, wait = ROUTES.get(
            self.path, (404, "text/plain", b"not found", 0)
        )
        time.sleep(wait)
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
        Thread(target=httpd.serve_forever, daemon=True).start()
        yield f"http://127.0.0.1:{httpd.server_port}"
        httpd.shutdown()


@pytest.fixture(autouse=True)
def cleanup():
    yield
    nokap.close()


@pytest.fixture
def renderer() -> Generator[nokap.Renderer]:
    """A browser already running, so a test's timing leaves out its start."""
    with nokap.Renderer() as renderer:
        yield renderer


def kinds(capture: nokap.Capture) -> list[tuple[str, str]]:
    return [(d.kind, d.severity) for d in capture.diagnostics]


def wait_after_load(
    renderer: nokap.Renderer,
    html: str,
    *,
    wait_for: str | None = None,
    wait_js: str | None = None,
    timeout: float,
) -> nokap.PageLoadTimeout:
    """
    Load `html` with time to spare, then give the waits `timeout` seconds, as
    a capture does once its page has loaded, and return the timeout.

    A capture's budget includes the load, which on the Windows runner
    sometimes takes the whole of a short one, and the timeout then names the
    load instead of the wait being tested.
    """
    with Session(renderer._get_cdp(), isolated=renderer._isolated) as session:
        session.navigate(f"data:text/html;charset=utf-8,{quote(html)}", timeout=30)
        start = time.monotonic()
        with pytest.raises(nokap.PageLoadTimeout) as caught:
            wait_for_conditions(
                session,
                wait_for=wait_for,
                wait_js=wait_js,
                deadline=start + timeout,
                timeout=timeout,
                url=None,
            )
        assert time.monotonic() - start < timeout + 3
    return caught.value


# ---------------------------------------------------------------------------
# Waiting
# ---------------------------------------------------------------------------


class TestWaitFor:
    def test_waits_for_a_late_element(self) -> None:
        cap = nokap.capture(html=late_box(), selector="#box", wait_for="#box")
        assert (cap.width, cap.height) == (120, 30)
        assert cap.diagnostics == ()
        assert cap.timing["wait"] >= 0.4

    def test_without_it_the_element_is_missing(self) -> None:
        with pytest.raises(nokap.SelectorError):
            nokap.capture(html=late_box(), selector="#box")

    def test_timeout_names_the_selector(self, renderer: nokap.Renderer) -> None:
        error = wait_after_load(renderer, late_box(), wait_for="#nope", timeout=2)
        assert error.condition == (
            "wait_for='#nope' to match a visible element (nothing matches it)"
        )
        assert "Timed out after 2s waiting for wait_for='#nope'" in str(error)

    def test_a_hidden_match_isnt_enough(self, renderer: nokap.Renderer) -> None:
        html = '<div class="x" style="display:none">a</div>'
        error = wait_after_load(renderer, html, wait_for=".x", timeout=2)
        assert "1 element, which isn't" in error.condition

    def test_invalid_selector(self) -> None:
        with pytest.raises(ValueError, match="isn't a valid CSS selector"):
            nokap.capture(html="<p>x</p>", wait_for="#[")

    @pytest.mark.parametrize(
        "go",
        [
            'setTimeout(() => location = "{}/fetch.html", 100)',
            # Before it has loaded, so its own load event never comes
            'location = "{}/fetch.html"',
        ],
    )
    @pytest.mark.parametrize("wait_until", ["load", "domcontentloaded"])
    def test_follows_a_navigation(self, server: str, go: str, wait_until: str) -> None:
        # The page goes to another, which has the element
        html = f"<script>{go.format(server)}</script>"
        cap = nokap.capture(
            html=html,
            wait_for="#box",
            wait_until=wait_until,  # type: ignore[arg-type]
            timeout=10,
        )
        assert cap.width > 0


class TestWaitJs:
    def test_waits_until_truthy(self) -> None:
        cap = nokap.capture(html=late_box(), selector="#box", wait_js="window.ready")
        assert (cap.width, cap.height) == (120, 30)

    def test_awaits_a_promise(self) -> None:
        expression = "new Promise(r => setTimeout(() => r(!!window.ready), 900))"
        cap = nokap.capture(html=late_box(), selector="#box", wait_js=expression)
        assert cap.height == 30

    def test_sees_the_page_globals(self) -> None:
        html = "<script>var deadline = 1;</script>" + BOX
        nokap.capture(
            html=html,
            wait_js="deadline === 1 && typeof selector === 'undefined'",
            timeout=5,
        )

    def test_timeout_reports_the_last_error(self, renderer: nokap.Renderer) -> None:
        error = wait_after_load(renderer, "<p>x</p>", wait_js="window.a.b", timeout=2)
        assert error.condition.startswith(
            "wait_js='window.a.b' to be truthy (it last threw TypeError:"
        )

    def test_timeout_with_a_pending_promise(self, renderer: nokap.Renderer) -> None:
        error = wait_after_load(
            renderer, "<p>x</p>", wait_js="new Promise(() => {})", timeout=2
        )
        assert "promise hadn't settled" in error.condition

    def test_invalid_expression(self) -> None:
        with pytest.raises(ValueError, match="isn't a JavaScript expression"):
            nokap.capture(html="<p>x</p>", wait_js="a b c")

    def test_with_wait_for(self) -> None:
        cap = nokap.capture(
            html=late_box(), selector="#box", wait_for="#box", wait_js="window.ready"
        )
        assert cap.height == 30


class TestWaitUntil:
    def test_networkidle_waits_for_requests(self, server: str) -> None:
        url = f"{server}/fetch.html"
        with pytest.raises(nokap.SelectorError):
            nokap.capture(url, selector="#box")
        cap = nokap.capture(url, selector="#box", wait_until="networkidle")
        assert (cap.width, cap.height) == (120, 30)
        assert cap.timing["navigate"] >= 1

    def test_networkidle_timeout_names_the_open_request(self, server: str) -> None:
        # The budget includes the load, so it has room for a slow one
        with pytest.raises(nokap.PageLoadTimeout) as caught:
            nokap.capture(f"{server}/hang.html", wait_until="networkidle", timeout=6)
        assert caught.value.condition == (
            f"the network to be idle (1 request still open: {server}/hang-text)"
        )

    def test_load_waits_for_images(self, server: str) -> None:
        with pytest.raises(nokap.PageLoadTimeout) as caught:
            nokap.capture(f"{server}/slow-image.html", timeout=1)
        assert caught.value.condition == "the page to load"
        assert caught.value.url == f"{server}/slow-image.html"

    def test_a_slow_response(self, server: str, renderer: nokap.Renderer) -> None:
        # Chrome doesn't answer Page.navigate until the response arrives
        start = time.monotonic()
        with pytest.raises(nokap.PageLoadTimeout) as caught:
            renderer.capture(f"{server}/slow-page.html", timeout=1)
        assert time.monotonic() - start < 2.5
        assert caught.value.condition == "the page to load"

    def test_domcontentloaded_doesnt(self, server: str) -> None:
        cap = nokap.capture(
            f"{server}/slow-image.html",
            selector="#box",
            wait_until="domcontentloaded",
            # Less than the image takes, but room for a slow load
            timeout=8,
        )
        assert cap.height == 30

    def test_one_budget_for_load_and_waits(
        self, server: str, renderer: nokap.Renderer
    ) -> None:
        # The page can't be idle until 2.2 seconds in, so separate budgets
        # would take 12.2 seconds or more. The 10 leave room for a slow load.
        start = time.monotonic()
        with pytest.raises(nokap.PageLoadTimeout, match="wait_for='#nope'"):
            renderer.capture(
                f"{server}/slower-fetch.html",
                wait_until="networkidle",
                wait_for="#nope",
                timeout=10,
            )
        assert time.monotonic() - start < 11.5


# ---------------------------------------------------------------------------
# Diagnostics
# ---------------------------------------------------------------------------


class TestDiagnostics:
    def test_a_clean_page_has_none(self) -> None:
        assert nokap.capture(html=BOX, selector="#box").diagnostics == ()

    def test_uncaught_exceptions(self) -> None:
        html = (
            "<html>\n<body>\n<script>\nundefinedThing();\n</script>\n"
            "<script>Promise.reject(new Error('async boom'));</script>\n"
            f"{BOX}</body></html>"
        )
        cap = nokap.capture(html=html)
        sync, rejected = cap.diagnostics
        assert sync == nokap.Diagnostic(
            "exception",
            "error",
            "Uncaught ReferenceError: undefinedThing is not defined (the HTML, line 4)",
            line=4,
        )
        assert rejected.kind == "exception" and rejected.severity == "error"
        assert rejected.message.startswith("Uncaught (in promise) Error: async boom")

    def test_console_messages(self) -> None:
        html = (
            "<script>console.log('fine'); console.warn('careful', 3);"
            "console.error('bad'); console.assert(false, 'nope');</script>" + BOX
        )
        cap = nokap.capture(html=html)
        assert [d.message for d in cap.diagnostics] == [
            "console.warn: careful 3 (the HTML, line 1)",
            "console.error: bad (the HTML, line 1)",
            "console.assert: nope (the HTML, line 1)",
        ]
        assert {d.severity for d in cap.diagnostics} == {"warning"}

    def test_repeats_are_dropped(self) -> None:
        html = "<script>for (let i = 0; i < 5; i++) console.warn('again');</script>"
        assert len(nokap.capture(html=html + BOX).diagnostics) == 1

    def test_the_number_kept_is_limited(self) -> None:
        html = "<script>for (let i = 0; i < 60; i++) console.warn(i);</script>"
        cap = nokap.capture(html=html + BOX)
        assert len(cap.diagnostics) == 51
        assert cap.diagnostics[-1] == nokap.Diagnostic(
            "limit", "warning", "10 more problems weren't recorded."
        )

    def test_failed_requests(self, server: str) -> None:
        cap = nokap.capture(f"{server}/missing.html")
        problems = {d.url: d for d in cap.diagnostics}
        # The page's own image is an error; another site's is a warning
        own = problems[f"{server}/nothing.png"]
        assert (own.kind, own.severity) == ("request", "error")
        assert own.message == f"Couldn't load {server}/nothing.png (HTTP 404)."
        other = problems["http://localhost:1/x.png"]
        assert (other.kind, other.severity) == ("request", "warning")
        # Full Chrome's own favicon request isn't the page's problem
        assert not any("favicon" in str(url) for url in problems)

    def test_the_page_itself_is_missing(self, server: str) -> None:
        cap = nokap.capture(f"{server}/gone.html")
        assert cap.diagnostics[0] == nokap.Diagnostic(
            "request",
            "error",
            "The page returned HTTP 404 Not Found.",
            url=f"{server}/gone.html",
        )

    def test_relative_paths_in_html_get_a_hint(self) -> None:
        cap = nokap.capture(html='<img src="logo.png">' + BOX)
        (problem,) = cap.diagnostics
        assert problem.kind == "request" and problem.severity == "error"
        assert problem.hint is not None and "Relative paths" in problem.hint

    def test_missing_web_font(self, tmp_path: Path) -> None:
        page = tmp_path / "font.html"
        page.write_text(
            "<style>@font-face { font-family: Gone; src: url(gone.woff2); }"
            "p { font-family: Gone; }</style><p>Text</p>"
        )
        cap = nokap.capture(page)
        assert (
            "font",
            "warning",
        ) in kinds(cap)
        assert any("'Gone' didn't load" in d.message for d in cap.diagnostics)

    @pytest.mark.parametrize("fmt", ["png", "jpeg", "webp"])
    def test_blank_image(self, fmt: str) -> None:
        cap = nokap.capture(html="<p></p>", format=fmt)
        assert cap.diagnostics == (
            nokap.Diagnostic(
                "blank",
                "error",
                "The image is blank: every pixel is #ffffff.",
                hint=(
                    "If it's drawn after the page loads, wait for it with "
                    "wait_for=, wait_js= or wait_until='networkidle'."
                ),
            ),
        )

    def test_blank_on_a_dark_page(self) -> None:
        cap = nokap.capture(html='<body style="background:#222"></body>')
        assert cap.diagnostics[0].message == (
            "The image is blank: every pixel is #222222."
        )

    def test_a_solid_element_isnt_blank(self) -> None:
        assert nokap.capture(html=BOX, selector="#box").diagnostics == ()

    def test_pdfs_arent_checked_for_blankness(self) -> None:
        assert nokap.capture(html="<p></p>", format="pdf").diagnostics == ()

    @pytest.mark.parametrize("fmt", ["png", "pdf"])
    def test_zero_size_element(self, fmt: str) -> None:
        html = '<div id="empty"></div>' + BOX
        with pytest.raises(nokap.SelectorError, match="has no size"):
            nokap.capture(html=html, selector="#empty", format=fmt)

    def test_zero_size_element_with_expand(self) -> None:
        html = '<div id="empty"></div>' + BOX
        cap = nokap.capture(html=html, selector="#empty", expand=5)
        assert ("selector", "error") in kinds(cap)

    def test_logged_as_warnings(self, caplog: pytest.LogCaptureFixture) -> None:
        with caplog.at_level(logging.WARNING, logger="nokap"):
            cap = nokap.capture(html="<script>console.warn('hey')</script>" + BOX)
        (record,) = caplog.records
        assert record.name == "nokap" and record.levelno == logging.WARNING
        assert record.getMessage() == "console.warn: hey (the HTML, line 1)"
        assert record.diagnostic == cap.diagnostics[0]  # type: ignore[attr-defined]

    def test_webshot_logs_them_too(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.WARNING, logger="nokap"):
            nokap.from_html("<script>oops()</script>" + BOX, tmp_path / "a.png")
        assert "oops is not defined" in caplog.text


class TestStrict:
    def test_raises_on_an_error(self, tmp_path: Path) -> None:
        out = tmp_path / "out.png"
        html = "<script>console.warn('w'); nope();</script>" + BOX
        with pytest.raises(nokap.CaptureProblemError) as caught:
            nokap.capture(html=html, file=out, strict=True)
        error = caught.value
        assert str(error) == (
            "The capture has 1 problem:\n"
            "  - Uncaught ReferenceError: nope is not defined (the HTML, line 1)"
        )
        assert [d.kind for d in error.diagnostics] == ["console", "exception"]
        assert error.capture.data.startswith(b"\x89PNG")
        assert error.capture.diagnostics == error.diagnostics
        assert not out.exists()

    def test_warnings_dont_raise(self, tmp_path: Path) -> None:
        out = tmp_path / "out.png"
        html = "<script>console.error('just noise')</script>" + BOX
        nokap.from_html(html, out, strict=True)
        assert out.exists()

    def test_webshot(self, tmp_path: Path) -> None:
        with pytest.raises(nokap.CaptureProblemError, match="blank"):
            nokap.from_html("<p></p>", tmp_path / "a.png", selector=None, strict=True)
