from __future__ import annotations

import logging

import pytest
from click.testing import CliRunner

import nokap
from nokap._capture import measure
from nokap._cli import cli
from nokap._errors import ChromeNotFoundError

# Skip all tests if Chrome is not available
try:
    nokap.find_chrome()
    HAS_CHROME = True
except (RuntimeError, ChromeNotFoundError):
    HAS_CHROME = False


@pytest.fixture()
def runner():
    return CliRunner()


@pytest.fixture(autouse=True)
def cleanup():
    """Ensure browser is closed after each test."""
    yield
    nokap.close()


# ---------------------------------------------------------------------------
# Top-level CLI group
# ---------------------------------------------------------------------------


class TestCLIGroup:
    def test_help(self, runner):
        result = runner.invoke(cli, ["--help"])
        assert result.exit_code == 0
        assert "Screenshots and PDFs from web pages" in result.output
        assert "webshot" in result.output
        assert "from-html" in result.output

    def test_version(self, runner):
        result = runner.invoke(cli, ["--version"])
        assert result.exit_code == 0
        assert "nokap" in result.output
        assert "version" in result.output

    def test_no_command(self, runner):
        result = runner.invoke(cli, [])
        assert result.exit_code == 0
        # Shows help when no command given
        assert "Commands:" in result.output

    def test_invalid_command(self, runner):
        result = runner.invoke(cli, ["nonexistent"])
        assert result.exit_code != 0
        assert "No such command" in result.output


# ---------------------------------------------------------------------------
# webshot command - argument/option parsing
# ---------------------------------------------------------------------------

# Shared by webshot, from-html and batch
CAPTURE_OPTIONS = [
    "--selector",
    "--cliprect",
    "--expand",
    "--vwidth",
    "--vheight",
    "--zoom",
    "--delay",
    "--wait-for",
    "--wait-until",
    "--wait-js",
    "--timeout",
    "--strict",
    "--quality",
    "--useragent",
    "--page-size",
    "--margins",
    "--landscape",
    "--print-background",
]


class TestWebshotHelp:
    def test_help(self, runner):
        result = runner.invoke(cli, ["webshot", "--help"])
        assert result.exit_code == 0
        assert "Take a screenshot or PDF" in result.output

    def test_shows_all_options(self, runner):
        result = runner.invoke(cli, ["webshot", "--help"])
        for option in CAPTURE_OPTIONS:
            assert option in result.output

    def test_short_options_shown(self, runner):
        result = runner.invoke(cli, ["webshot", "--help"])
        assert "-s" in result.output
        assert "-e" in result.output
        assert "-d" in result.output
        assert "-z" in result.output

    def test_missing_url_argument(self, runner):
        result = runner.invoke(cli, ["webshot"])
        assert result.exit_code != 0
        assert "Missing argument" in result.output


# ---------------------------------------------------------------------------
# from-html command - argument/option parsing
# ---------------------------------------------------------------------------


class TestFromHtmlHelp:
    def test_help(self, runner):
        result = runner.invoke(cli, ["from-html", "--help"])
        assert result.exit_code == 0
        assert "Render an HTML file" in result.output

    def test_shows_all_options(self, runner):
        result = runner.invoke(cli, ["from-html", "--help"])
        for option in CAPTURE_OPTIONS:
            assert option in result.output

    def test_missing_html_file_argument(self, runner):
        result = runner.invoke(cli, ["from-html"])
        assert result.exit_code != 0
        assert "Missing argument" in result.output

    def test_nonexistent_html_file(self, runner):
        result = runner.invoke(cli, ["from-html", "/nonexistent/file.html"])
        assert result.exit_code != 0


# ---------------------------------------------------------------------------
# Capture options reach the library (no Chrome needed)
# ---------------------------------------------------------------------------


@pytest.fixture()
def calls(monkeypatch):
    """Record the calls to `nokap.webshot()` and `nokap.from_html()`."""
    recorded: list[tuple[str, tuple, dict]] = []

    def record(name):
        def fake(*args, **kwargs):
            recorded.append((name, args, kwargs))
            return args[1]

        return fake

    monkeypatch.setattr(nokap, "webshot", record("webshot"))
    monkeypatch.setattr(nokap, "from_html", record("from_html"))
    return recorded


@pytest.fixture()
def page(tmp_path):
    html_file = tmp_path / "page.html"
    html_file.write_text("<p>Hi</p>")
    return str(html_file)


class TestCaptureOptions:
    def test_webshot_passes_every_option(self, runner, calls):
        result = runner.invoke(
            cli,
            [
                "webshot",
                "https://example.com",
                "out.jpg",
                "--cliprect",
                "0,10,300.5,200",
                "-e",
                "1,2,3,4",
                "--vwidth",
                "800",
                "--vheight",
                "600",
                "-z",
                "2",
                "--max-size",
                "1568",
                "--max-pixels",
                "1000000",
                "-d",
                "0",
                "--quality",
                "80",
                "--useragent",
                "bot",
                "--page-size",
                "A4",
                "--margins",
                "1,0.5,1,0.5",
                "--landscape",
                "--print-background",
                "--wait-for",
                "#chart svg",
                "--wait-until",
                "networkidle",
                "--wait-js",
                "window.ready",
                "--timeout",
                "12.5",
                "--strict",
            ],
        )
        assert result.exit_code == 0, result.output
        assert calls == [
            (
                "webshot",
                ("https://example.com", "out.jpg"),
                {
                    "selector": None,
                    "cliprect": (0.0, 10.0, 300.5, 200.0),
                    "expand": (1, 2, 3, 4),
                    "vwidth": 800,
                    "vheight": 600,
                    "zoom": 2.0,
                    "max_size": 1568,
                    "max_pixels": 1_000_000,
                    "delay": 0.0,
                    "wait_for": "#chart svg",
                    "wait_until": "networkidle",
                    "wait_js": "window.ready",
                    "timeout": 12.5,
                    "strict": True,
                    "quality": 80,
                    "useragent": "bot",
                    "page_size": "a4",
                    "margins": (1.0, 0.5, 1.0, 0.5),
                    "landscape": True,
                    "print_background": True,
                },
            )
        ]

    def test_defaults_match_the_library(self, runner, calls):
        import inspect

        result = runner.invoke(cli, ["webshot", "https://example.com"])
        assert result.exit_code == 0, result.output
        _, args, kwargs = calls[0]
        assert args == ("https://example.com", "webshot.png")
        defaults = {
            name: param.default
            for name, param in inspect.signature(nokap._api.webshot).parameters.items()
            if name not in ("url", "file", "renderer")
        }
        assert kwargs == defaults

    def test_one_number_stays_a_number(self, runner, calls):
        result = runner.invoke(
            cli, ["webshot", "x.html", "out.pdf", "--margins", "0", "-e", "5"]
        )
        assert result.exit_code == 0, result.output
        assert calls[0][2]["margins"] == 0.0
        assert calls[0][2]["expand"] == 5

    @pytest.mark.parametrize(
        ("option", "value", "message"),
        [
            ("--cliprect", "1,2,3", "has 3 numbers, not 4"),
            ("--margins", "1,2", "has 2 numbers, not 1 or 4"),
            ("--expand", "1.5", "not a list of numbers"),
            ("--margins", "wide", "not a list of numbers"),
            ("--quality", "101", "0<=x<=100"),
            ("--page-size", "b5", "b5"),
            ("--wait-until", "idle", "idle"),
            ("--timeout", "soon", "soon"),
        ],
    )
    def test_invalid_values(self, runner, calls, option, value, message):
        result = runner.invoke(cli, ["webshot", "x.html", option, value])
        assert result.exit_code == 2
        assert message in result.output
        assert calls == []

    def test_from_html_passes_pdf_options(self, runner, calls, page):
        result = runner.invoke(
            cli,
            [
                "from-html",
                page,
                "out.pdf",
                "--page-size",
                "legal",
                "--landscape",
                "--print-background",
                "--margins",
                "0.25",
            ],
        )
        assert result.exit_code == 0, result.output
        name, args, kwargs = calls[0]
        assert (name, args[0], args[1]) == ("from_html", "<p>Hi</p>", "out.pdf")
        assert kwargs["selector"] == "html"
        assert kwargs["page_size"] == "legal"
        assert kwargs["landscape"] is True
        assert kwargs["print_background"] is True
        assert kwargs["margins"] == 0.25

    def test_cliprect_replaces_the_default_selector(self, runner, calls, page):
        result = runner.invoke(cli, ["from-html", page, "--cliprect", "0,0,10,10"])
        assert result.exit_code == 0, result.output
        assert calls[0][2]["selector"] is None
        assert calls[0][2]["cliprect"] == (0, 0, 10, 10)

    @pytest.mark.parametrize("command", ["webshot", "from-html"])
    def test_selector_and_cliprect_conflict(self, runner, calls, page, command):
        result = runner.invoke(
            cli, [command, page, "-s", "p", "--cliprect", "0,0,10,10"]
        )
        assert result.exit_code == 2
        assert "either --selector or --cliprect" in result.output
        assert calls == []

    def test_value_errors_are_reported(self, runner, monkeypatch):
        def fail(*args, **kwargs):
            raise ValueError("bad value")

        monkeypatch.setattr(nokap, "webshot", fail)
        result = runner.invoke(cli, ["webshot", "x.html"])
        assert result.exit_code == 1
        assert "Error: bad value" in result.output


WARNING = nokap.Diagnostic("console", "warning", "console.warn: careful")
ERROR = nokap.Diagnostic("exception", "error", "Uncaught Error: boom")


def log(*diagnostics):
    """Log diagnostics as a capture does."""
    for diagnostic in diagnostics:
        logging.getLogger("nokap").warning(
            "%s", diagnostic, extra={"diagnostic": diagnostic}
        )


class TestWarnings:
    def test_printed_after_the_path(self, runner, monkeypatch):
        def capture(url, file, **kwargs):
            log(WARNING, ERROR)
            return file

        monkeypatch.setattr(nokap, "webshot", capture)
        result = runner.invoke(cli, ["webshot", "x.html", "out.png"])
        assert result.exit_code == 0, result.output
        assert result.stdout == "out.png\n"
        assert result.stderr == (
            "Warning: console.warn: careful\nWarning: Uncaught Error: boom\n"
        )

    def test_strict_failure_lists_errors_once(self, runner, monkeypatch, page):
        def capture(html, file, **kwargs):
            log(WARNING, ERROR)
            raise nokap.CaptureProblemError((WARNING, ERROR), None)  # type: ignore[arg-type]

        monkeypatch.setattr(nokap, "from_html", capture)
        result = runner.invoke(cli, ["from-html", page, "--strict"])
        assert result.exit_code == 1
        assert result.stderr == (
            "Warning: console.warn: careful\n"
            "Error: The capture has 1 problem:\n"
            "  - Uncaught Error: boom\n"
        )

    def test_handler_is_removed(self, runner, calls):
        before = list(logging.getLogger("nokap").handlers)
        runner.invoke(cli, ["webshot", "x.html"])
        assert logging.getLogger("nokap").handlers == before

    def test_batch_indents_them_under_the_job(self, runner, tmp_path, monkeypatch):
        def capture(url, file, **kwargs):
            if "bad" in url:
                log(ERROR)
                raise nokap.CaptureProblemError((ERROR,), None)  # type: ignore[arg-type]
            log(WARNING)
            return file

        monkeypatch.setattr(nokap, "webshot", capture)
        manifest = tmp_path / "jobs.json"
        manifest.write_text(
            '[{"url": "good.html", "file": "a.png"},'
            ' {"url": "bad.html", "file": "b.png"}]'
        )
        result = runner.invoke(cli, ["batch", str(manifest), "-o", str(tmp_path)])
        assert result.exit_code == 1
        assert result.stderr == (
            "       Warning: console.warn: careful\n"
            "       The capture has 1 problem:\n"
            "         - Uncaught Error: boom\n"
        )


class TestBatchOptions:
    def run(self, runner, tmp_path, jobs, *args):
        import json

        manifest = tmp_path / "jobs.json"
        manifest.write_text(json.dumps(jobs))
        out_dir = tmp_path / "out"
        return runner.invoke(cli, ["batch", str(manifest), "-o", str(out_dir), *args])

    def test_help_shows_all_options(self, runner):
        result = runner.invoke(cli, ["batch", "--help"])
        for option in CAPTURE_OPTIONS:
            assert option in result.output

    def test_every_webshot_keyword_is_a_job_key(self, runner, tmp_path, calls):
        job = {
            "url": "https://example.com",
            "file": "a.jpg",
            "cliprect": [0, 0, 100, 50],
            "margins": [1, 0, 1, 0],
            "expand": 2,
            "quality": 70,
            "useragent": "bot",
            "vwidth": 400,
        }
        result = self.run(runner, tmp_path, [job])
        assert result.exit_code == 0, result.output
        name, _, kwargs = calls[0]
        assert name == "webshot"
        assert kwargs == {
            "cliprect": (0, 0, 100, 50),
            "margins": (1, 0, 1, 0),
            "expand": 2,
            "quality": 70,
            "useragent": "bot",
            "vwidth": 400,
        }

    def test_command_line_options_are_defaults(self, runner, tmp_path, calls):
        jobs = [
            {"html": "<p>a</p>", "file": "a.pdf"},
            {"html": "<p>b</p>", "file": "b.pdf", "margins": 0, "landscape": False},
        ]
        result = self.run(
            runner, tmp_path, jobs, "--margins", "1", "--landscape", "-z", "2"
        )
        assert result.exit_code == 0, result.output
        assert calls[0][2] == {"margins": 1.0, "landscape": True, "zoom": 2.0}
        assert calls[1][2] == {"margins": 0, "landscape": False, "zoom": 2.0}

    def test_job_cliprect_replaces_the_default_selector(self, runner, tmp_path, calls):
        jobs = [{"html": "<p>a</p>", "file": "a.png", "cliprect": [0, 0, 5, 5]}]
        result = self.run(runner, tmp_path, jobs, "-s", "p")
        assert result.exit_code == 0, result.output
        assert "selector" not in calls[0][2]

    def test_encoding_only_for_html_jobs(self, runner, tmp_path, calls):
        jobs = [
            {"html": "<p>a</p>", "file": "a.png", "encoding": "latin-1"},
            {"url": "https://example.com", "file": "b.png", "encoding": "latin-1"},
        ]
        result = self.run(runner, tmp_path, jobs)
        assert result.exit_code == 1
        assert [call[0] for call in calls] == ["from_html"]
        assert calls[0][2] == {"encoding": "latin-1"}
        assert "unknown keys: encoding" in result.output

    def test_unknown_keys_fail_the_job_and_list_valid_keys(
        self, runner, tmp_path, calls
    ):
        jobs = [
            {"html": "<p>a</p>", "file": "a.png", "zoomm": 2, "colour": "red"},
            {"html": "<p>b</p>", "file": "b.png"},
        ]
        result = self.run(runner, tmp_path, jobs)
        assert result.exit_code == 1
        assert "unknown keys: colour, zoomm" in result.output
        assert "Valid keys: url, html, file," in result.output
        assert "quality" in result.output and "cliprect" in result.output
        assert "1/2 succeeded" in result.output
        assert len(calls) == 1


# ---------------------------------------------------------------------------
# webshot command - integration (requires Chrome)
# ---------------------------------------------------------------------------


@pytest.mark.integration
@pytest.mark.skipif(not HAS_CHROME, reason="Chrome not installed")
class TestWebshotIntegration:
    def test_screenshot_url(self, runner, tmp_path):
        out = str(tmp_path / "out.png")
        result = runner.invoke(cli, ["webshot", "https://www.google.com", out])
        assert result.exit_code == 0
        assert out in result.output
        assert (tmp_path / "out.png").exists()
        assert (tmp_path / "out.png").stat().st_size > 0

    def test_screenshot_local_file(self, runner, tmp_path):
        html_file = tmp_path / "page.html"
        html_file.write_text("<html><body><h1>Hello</h1></body></html>")
        out = str(tmp_path / "out.png")
        result = runner.invoke(cli, ["webshot", str(html_file), out])
        assert result.exit_code == 0
        assert (tmp_path / "out.png").exists()

    def test_screenshot_jpeg(self, runner, tmp_path):
        html_file = tmp_path / "page.html"
        html_file.write_text("<html><body><p>JPEG test</p></body></html>")
        out = str(tmp_path / "out.jpg")
        result = runner.invoke(cli, ["webshot", str(html_file), out])
        assert result.exit_code == 0
        assert (tmp_path / "out.jpg").exists()
        assert (tmp_path / "out.jpg").stat().st_size > 0

    def test_screenshot_webp(self, runner, tmp_path):
        html_file = tmp_path / "page.html"
        html_file.write_text("<html><body><p>WebP test</p></body></html>")
        out = str(tmp_path / "out.webp")
        result = runner.invoke(cli, ["webshot", str(html_file), out])
        assert result.exit_code == 0
        assert (tmp_path / "out.webp").exists()

    def test_pdf_output(self, runner, tmp_path):
        html_file = tmp_path / "page.html"
        html_file.write_text("<html><body><p>PDF test</p></body></html>")
        out = str(tmp_path / "out.pdf")
        result = runner.invoke(cli, ["webshot", str(html_file), out])
        assert result.exit_code == 0
        assert (tmp_path / "out.pdf").exists()
        # Verify it's actually a PDF
        assert (tmp_path / "out.pdf").read_bytes()[:4] == b"%PDF"

    def test_selector_option(self, runner, tmp_path):
        html_file = tmp_path / "page.html"
        html_file.write_text(
            "<html><body>"
            "<div id='target' style='width:100px;height:100px;background:red;'>"
            "Target</div></body></html>"
        )
        out = str(tmp_path / "out.png")
        result = runner.invoke(cli, ["webshot", str(html_file), out, "-s", "#target"])
        assert result.exit_code == 0
        assert (tmp_path / "out.png").exists()

    def test_selector_short_option(self, runner, tmp_path):
        html_file = tmp_path / "page.html"
        html_file.write_text("<html><body><p class='x'>Hi</p></body></html>")
        out = str(tmp_path / "out.png")
        result = runner.invoke(cli, ["webshot", str(html_file), out, "-s", ".x"])
        assert result.exit_code == 0

    def test_zoom_option(self, runner, tmp_path):
        html_file = tmp_path / "page.html"
        html_file.write_text("<html><body><p>Zoom</p></body></html>")
        out_1x = str(tmp_path / "out_1x.png")
        out_2x = str(tmp_path / "out_2x.png")
        runner.invoke(cli, ["webshot", str(html_file), out_1x, "-z", "1"])
        runner.invoke(cli, ["webshot", str(html_file), out_2x, "-z", "2"])
        # 2x zoom should produce a larger file
        size_1x = (tmp_path / "out_1x.png").stat().st_size
        size_2x = (tmp_path / "out_2x.png").stat().st_size
        assert size_2x > size_1x

    def test_expand_option(self, runner, tmp_path):
        html_file = tmp_path / "page.html"
        html_file.write_text(
            "<html><body>"
            "<div id='box' style='width:50px;height:50px;background:blue;'>"
            "</div></body></html>"
        )
        out = str(tmp_path / "out.png")
        result = runner.invoke(
            cli, ["webshot", str(html_file), out, "-s", "#box", "-e", "10"]
        )
        assert result.exit_code == 0
        assert (tmp_path / "out.png").exists()

    def test_viewport_options(self, runner, tmp_path):
        html_file = tmp_path / "page.html"
        html_file.write_text("<html><body><p>Viewport</p></body></html>")
        out = str(tmp_path / "out.png")
        result = runner.invoke(
            cli,
            ["webshot", str(html_file), out, "--vwidth", "1920", "--vheight", "1080"],
        )
        assert result.exit_code == 0
        assert (tmp_path / "out.png").exists()

    def test_delay_option(self, runner, tmp_path):
        html_file = tmp_path / "page.html"
        html_file.write_text("<html><body><p>Delay</p></body></html>")
        out = str(tmp_path / "out.png")
        result = runner.invoke(cli, ["webshot", str(html_file), out, "-d", "0"])
        assert result.exit_code == 0

    def test_pdf_landscape(self, runner, tmp_path):
        html_file = tmp_path / "page.html"
        html_file.write_text("<html><body><p>Landscape</p></body></html>")
        out = str(tmp_path / "out.pdf")
        result = runner.invoke(cli, ["webshot", str(html_file), out, "--landscape"])
        assert result.exit_code == 0
        assert (tmp_path / "out.pdf").exists()

    def test_pdf_page_size(self, runner, tmp_path):
        html_file = tmp_path / "page.html"
        html_file.write_text("<html><body><p>A4</p></body></html>")
        out = str(tmp_path / "out.pdf")
        result = runner.invoke(
            cli, ["webshot", str(html_file), out, "--page-size", "a4"]
        )
        assert result.exit_code == 0

    def test_pdf_print_background(self, runner, tmp_path):
        html_file = tmp_path / "page.html"
        html_file.write_text(
            "<html><body style='background:yellow;'><p>BG</p></body></html>"
        )
        out = str(tmp_path / "out.pdf")
        result = runner.invoke(
            cli, ["webshot", str(html_file), out, "--print-background"]
        )
        assert result.exit_code == 0

    def test_default_output_filename(self, runner, tmp_path):
        html_file = tmp_path / "page.html"
        html_file.write_text("<html><body><p>Default</p></body></html>")
        # Without specifying output, it goes to "webshot.png" in cwd
        with runner.isolated_filesystem(temp_dir=tmp_path):
            result = runner.invoke(cli, ["webshot", str(html_file)])
            assert result.exit_code == 0
            assert "webshot.png" in result.output

    def test_invalid_selector_reports_error(self, runner, tmp_path):
        html_file = tmp_path / "page.html"
        html_file.write_text("<html><body><p>Hello</p></body></html>")
        out = str(tmp_path / "out.png")
        result = runner.invoke(cli, ["webshot", str(html_file), out, "-s", "#nope"])
        assert result.exit_code == 1
        assert "Error:" in result.output


# ---------------------------------------------------------------------------
# from-html command - integration (requires Chrome)
# ---------------------------------------------------------------------------


@pytest.mark.integration
@pytest.mark.skipif(not HAS_CHROME, reason="Chrome not installed")
class TestFromHtmlIntegration:
    def test_basic_html_file(self, runner, tmp_path):
        html_file = tmp_path / "input.html"
        html_file.write_text("<html><body><h1>Hello CLI</h1></body></html>")
        out = str(tmp_path / "out.png")
        result = runner.invoke(cli, ["from-html", str(html_file), out])
        assert result.exit_code == 0
        assert (tmp_path / "out.png").exists()
        assert (tmp_path / "out.png").stat().st_size > 0

    def test_with_selector(self, runner, tmp_path):
        html_file = tmp_path / "input.html"
        html_file.write_text(
            "<html><body>"
            "<div id='capture' style='width:200px;height:100px;background:green;'>"
            "Capture me</div>"
            "<p>Not this</p></body></html>"
        )
        out = str(tmp_path / "out.png")
        result = runner.invoke(
            cli, ["from-html", str(html_file), out, "-s", "#capture"]
        )
        assert result.exit_code == 0
        assert (tmp_path / "out.png").exists()

    def test_with_zoom(self, runner, tmp_path):
        html_file = tmp_path / "input.html"
        html_file.write_text("<html><body><p>Zoom test</p></body></html>")
        out = str(tmp_path / "out.png")
        result = runner.invoke(cli, ["from-html", str(html_file), out, "-z", "2"])
        assert result.exit_code == 0
        assert (tmp_path / "out.png").exists()

    def test_to_pdf(self, runner, tmp_path):
        html_file = tmp_path / "input.html"
        html_file.write_text("<html><body><p>PDF from HTML</p></body></html>")
        out = str(tmp_path / "out.pdf")
        result = runner.invoke(cli, ["from-html", str(html_file), out])
        assert result.exit_code == 0
        assert (tmp_path / "out.pdf").read_bytes()[:4] == b"%PDF"

    def test_with_expand(self, runner, tmp_path):
        html_file = tmp_path / "input.html"
        html_file.write_text(
            "<html><body>"
            "<span id='el' style='display:inline-block;width:80px;height:40px;"
            "background:orange;'>Box</span></body></html>"
        )
        out = str(tmp_path / "out.png")
        result = runner.invoke(
            cli, ["from-html", str(html_file), out, "-s", "#el", "-e", "20"]
        )
        assert result.exit_code == 0

    def test_viewport_options(self, runner, tmp_path):
        html_file = tmp_path / "input.html"
        html_file.write_text("<html><body><p>Wide</p></body></html>")
        out = str(tmp_path / "out.png")
        result = runner.invoke(
            cli,
            ["from-html", str(html_file), out, "--vwidth", "1440", "--vheight", "900"],
        )
        assert result.exit_code == 0

    def test_delay_option(self, runner, tmp_path):
        html_file = tmp_path / "input.html"
        html_file.write_text("<html><body><p>Quick</p></body></html>")
        out = str(tmp_path / "out.png")
        result = runner.invoke(cli, ["from-html", str(html_file), out, "-d", "0"])
        assert result.exit_code == 0

    def test_default_output_filename(self, runner, tmp_path):
        html_file = tmp_path / "input.html"
        html_file.write_text("<html><body><p>Default out</p></body></html>")
        with runner.isolated_filesystem(temp_dir=tmp_path):
            result = runner.invoke(cli, ["from-html", str(html_file)])
            assert result.exit_code == 0
            assert "webshot.png" in result.output

    def test_unicode_html(self, runner, tmp_path):
        html_file = tmp_path / "input.html"
        html_file.write_text(
            "<html><body><p>日本語テスト 🎉</p></body></html>", encoding="utf-8"
        )
        out = str(tmp_path / "out.png")
        result = runner.invoke(cli, ["from-html", str(html_file), out])
        assert result.exit_code == 0
        assert (tmp_path / "out.png").exists()

    def test_large_html_table(self, runner, tmp_path):
        rows = "".join(
            f"<tr><td>Row {i}</td><td>Data {i}</td></tr>" for i in range(100)
        )
        html_file = tmp_path / "input.html"
        html_file.write_text(f"<html><body><table>{rows}</table></body></html>")
        out = str(tmp_path / "out.png")
        result = runner.invoke(cli, ["from-html", str(html_file), out, "-s", "table"])
        assert result.exit_code == 0
        assert (tmp_path / "out.png").stat().st_size > 1000


@pytest.mark.integration
@pytest.mark.skipif(not HAS_CHROME, reason="Chrome not installed")
class TestCaptureOptionsIntegration:
    """One capture per output kind with the options W1 added."""

    # Stripes, so lower quality makes a smaller file
    HTML = (
        '<body style="margin:0"><div style="width:400px;height:300px;background:'
        'repeating-linear-gradient(45deg,#f00 0 3px,#00f 3px 7px)"></div></body>'
    )

    @pytest.fixture()
    def page(self, tmp_path):
        html_file = tmp_path / "page.html"
        html_file.write_text(self.HTML)
        return str(html_file)

    @pytest.mark.parametrize(("ext", "kind"), [("jpg", "JPEG"), ("webp", "WEBP")])
    def test_webshot_cliprect_and_quality(self, runner, tmp_path, page, ext, kind):
        from PIL import Image

        sizes = []
        for quality in ("90", "10"):
            out = tmp_path / f"q{quality}.{ext}"
            args = ["webshot", page, str(out), "--cliprect", "10,20,120,80"]
            result = runner.invoke(cli, [*args, "--quality", quality, "-d", "0"])
            assert result.exit_code == 0, result.output
            with Image.open(out) as image:
                assert (image.format, image.size) == (kind, (120, 80))
            sizes.append(out.stat().st_size)
        assert sizes[1] < sizes[0]

    def test_from_html_cliprect_png(self, runner, tmp_path, page):
        from PIL import Image

        out = tmp_path / "region.png"
        result = runner.invoke(
            cli, ["from-html", page, str(out), "--cliprect", "0,0,50,40", "-z", "2"]
        )
        assert result.exit_code == 0, result.output
        with Image.open(out) as image:
            assert image.size == (100, 80)

    def test_from_html_pdf_options(self, runner, tmp_path, page):
        out = tmp_path / "page.pdf"
        result = runner.invoke(
            cli,
            [
                "from-html",
                page,
                str(out),
                "--page-size",
                "a4",
                "--landscape",
                "--margins",
                "0",
                "--print-background",
            ],
        )
        assert result.exit_code == 0, result.output
        width, height = measure(out.read_bytes(), "pdf")
        assert width == pytest.approx(842, abs=1)
        assert height == pytest.approx(595, abs=1)

    def test_batch_with_new_keys(self, runner, tmp_path):
        import json

        from PIL import Image

        manifest = tmp_path / "jobs.json"
        manifest.write_text(
            json.dumps(
                [
                    {
                        "html": self.HTML,
                        "file": "region.jpg",
                        "cliprect": [0, 0, 60, 30],
                        "quality": 50,
                    },
                    {"html": self.HTML, "file": "page.pdf", "margins": [0, 0, 0, 0]},
                ]
            )
        )
        out_dir = tmp_path / "output"
        result = runner.invoke(
            cli, ["batch", str(manifest), "-o", str(out_dir), "-d", "0"]
        )
        assert result.exit_code == 0, result.output
        with Image.open(out_dir / "region.jpg") as image:
            assert image.size == (60, 30)
        assert (out_dir / "page.pdf").read_bytes()[:4] == b"%PDF"


# ---------------------------------------------------------------------------
# Error handling in CLI
# ---------------------------------------------------------------------------


@pytest.mark.integration
@pytest.mark.skipif(not HAS_CHROME, reason="Chrome not installed")
class TestCLIErrorHandling:
    def test_webshot_invalid_selector_exits_1(self, runner, tmp_path):
        html_file = tmp_path / "page.html"
        html_file.write_text("<html><body><p>Hello</p></body></html>")
        out = str(tmp_path / "out.png")
        result = runner.invoke(cli, ["webshot", str(html_file), out, "-s", "#missing"])
        assert result.exit_code == 1
        assert "Error:" in result.output

    def test_from_html_nonexistent_file(self, runner):
        result = runner.invoke(cli, ["from-html", "/does/not/exist.html", "out.png"])
        assert result.exit_code != 0

    def test_webshot_outputs_path_on_success(self, runner, tmp_path):
        html_file = tmp_path / "page.html"
        html_file.write_text("<html><body><p>Path check</p></body></html>")
        out = str(tmp_path / "result.png")
        result = runner.invoke(cli, ["webshot", str(html_file), out])
        assert result.exit_code == 0
        # Output should contain the resolved path
        assert "result.png" in result.output


# ---------------------------------------------------------------------------
# Option validation / edge cases
# ---------------------------------------------------------------------------


class TestCLIOptionValidation:
    def test_webshot_invalid_vwidth_type(self, runner):
        result = runner.invoke(
            cli, ["webshot", "https://example.com", "o.png", "--vwidth", "abc"]
        )
        assert result.exit_code != 0

    def test_webshot_invalid_vheight_type(self, runner):
        result = runner.invoke(
            cli, ["webshot", "https://example.com", "o.png", "--vheight", "abc"]
        )
        assert result.exit_code != 0

    def test_webshot_invalid_expand_type(self, runner):
        result = runner.invoke(
            cli, ["webshot", "https://example.com", "o.png", "-e", "abc"]
        )
        assert result.exit_code != 0

    def test_webshot_invalid_delay_type(self, runner):
        result = runner.invoke(
            cli, ["webshot", "https://example.com", "o.png", "-d", "abc"]
        )
        assert result.exit_code != 0

    def test_webshot_invalid_zoom_type(self, runner):
        result = runner.invoke(
            cli, ["webshot", "https://example.com", "o.png", "-z", "abc"]
        )
        assert result.exit_code != 0

    def test_from_html_invalid_expand_type(self, runner, tmp_path):
        html_file = tmp_path / "page.html"
        html_file.write_text("<html><body><p>x</p></body></html>")
        result = runner.invoke(cli, ["from-html", str(html_file), "o.png", "-e", "abc"])
        assert result.exit_code != 0

    def test_from_html_invalid_zoom_type(self, runner, tmp_path):
        html_file = tmp_path / "page.html"
        html_file.write_text("<html><body><p>x</p></body></html>")
        result = runner.invoke(cli, ["from-html", str(html_file), "o.png", "-z", "abc"])
        assert result.exit_code != 0


# ---------------------------------------------------------------------------
# doctor command
# ---------------------------------------------------------------------------


@pytest.mark.integration
@pytest.mark.skipif(not HAS_CHROME, reason="Chrome not installed")
class TestDoctor:
    def test_doctor_passes(self, runner):
        result = runner.invoke(cli, ["doctor"])
        assert result.exit_code == 0
        assert "All checks passed" in result.output

    def test_doctor_reports_chrome_path(self, runner):
        result = runner.invoke(cli, ["doctor"])
        assert "Path:" in result.output

    def test_doctor_reports_timing(self, runner):
        result = runner.invoke(cli, ["doctor"])
        assert "ms" in result.output


# ---------------------------------------------------------------------------
# install-chrome command
# ---------------------------------------------------------------------------


class TestInstallChrome:
    def test_install_chrome(self, runner, monkeypatch):
        calls = []

        def fake_install(version, *, force=False):
            calls.append((version, force))
            return "/cache/chrome-headless-shell"

        monkeypatch.setattr(nokap, "install_chrome", fake_install)
        monkeypatch.delenv("CHROME_PATH", raising=False)
        result = runner.invoke(cli, ["install-chrome", "--version", "156", "--force"])
        assert result.exit_code == 0
        assert "Installed: /cache/chrome-headless-shell" in result.output
        assert calls == [("156", True)]

    def test_install_chrome_notes_chrome_path(self, runner, monkeypatch):
        monkeypatch.setattr(nokap, "install_chrome", lambda v, force=False: "/cache/x")
        monkeypatch.setenv("CHROME_PATH", "/usr/bin/chromium")
        result = runner.invoke(cli, ["install-chrome"])
        assert result.exit_code == 0
        assert "CHROME_PATH is set" in result.output

    def test_install_chrome_failure(self, runner, monkeypatch):
        def fail(version, *, force=False):
            raise nokap.NokapError("offline")

        monkeypatch.setattr(nokap, "install_chrome", fail)
        result = runner.invoke(cli, ["install-chrome"])
        assert result.exit_code == 1
        assert "Error: offline" in result.output


# ---------------------------------------------------------------------------
# batch command
# ---------------------------------------------------------------------------


@pytest.mark.integration
@pytest.mark.skipif(not HAS_CHROME, reason="Chrome not installed")
class TestBatch:
    def test_batch_html_jobs(self, runner, tmp_path):
        import json

        manifest = tmp_path / "jobs.json"
        manifest.write_text(
            json.dumps(
                [
                    {"html": "<h1>One</h1>", "file": "one.png"},
                    {"html": "<h1>Two</h1>", "file": "two.png", "zoom": 2},
                ]
            )
        )
        out_dir = tmp_path / "output"
        result = runner.invoke(cli, ["batch", str(manifest), "-o", str(out_dir)])
        assert result.exit_code == 0
        assert (out_dir / "one.png").exists()
        assert (out_dir / "two.png").exists()
        assert "2/2 succeeded" in result.output

    def test_batch_with_selector(self, runner, tmp_path):
        import json

        manifest = tmp_path / "jobs.json"
        manifest.write_text(
            json.dumps(
                [
                    {
                        "html": "<div><table><tr><td>X</td></tr></table></div>",
                        "file": "table.pdf",
                        "selector": "table",
                        "expand": 5,
                    }
                ]
            )
        )
        out_dir = tmp_path / "output"
        result = runner.invoke(cli, ["batch", str(manifest), "-o", str(out_dir)])
        assert result.exit_code == 0
        pdf_file = out_dir / "table.pdf"
        assert pdf_file.exists()
        assert pdf_file.read_bytes()[:4] == b"%PDF"

    def test_batch_missing_file_key(self, runner, tmp_path):
        import json

        manifest = tmp_path / "jobs.json"
        manifest.write_text(json.dumps([{"html": "<h1>No file</h1>"}]))
        out_dir = tmp_path / "output"
        result = runner.invoke(cli, ["batch", str(manifest), "-o", str(out_dir)])
        assert result.exit_code == 1
        assert "0/1 succeeded" in result.output

    def test_batch_invalid_json(self, runner, tmp_path):
        manifest = tmp_path / "jobs.json"
        manifest.write_text("not json")
        result = runner.invoke(cli, ["batch", str(manifest)])
        assert result.exit_code == 1
        assert "Error reading manifest" in result.output

    def test_batch_not_array(self, runner, tmp_path):
        manifest = tmp_path / "jobs.json"
        manifest.write_text('{"not": "array"}')
        result = runner.invoke(cli, ["batch", str(manifest)])
        assert result.exit_code == 1
        assert "JSON array" in result.output

    def test_batch_default_selector(self, runner, tmp_path):
        """Command-line --selector applies to all jobs as default."""
        import json

        manifest = tmp_path / "jobs.json"
        manifest.write_text(
            json.dumps(
                [
                    {
                        "html": "<div><p id='x'>Hi</p></div>",
                        "file": "p.png",
                    }
                ]
            )
        )
        out_dir = tmp_path / "output"
        result = runner.invoke(
            cli, ["batch", str(manifest), "-o", str(out_dir), "-s", "p"]
        )
        assert result.exit_code == 0
        assert (out_dir / "p.png").exists()
