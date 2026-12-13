from __future__ import annotations

import json
import logging
import platform
import sys
from pathlib import Path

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
    "--dark",
    "--light",
    "--reduced-motion",
    "--media",
    "--background",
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


DATA = b"\x89PNG not really"


def fake_capture(file=None, diagnostics=()):
    """A capture as `nokap.capture()` returns it, without Chrome."""
    return nokap.Capture(
        data=DATA,
        format="png",
        width=10,
        height=5,
        url="https://example.com/",
        path=None if file is None else Path(file),
        timing={"total": 0.5},
        diagnostics=diagnostics,
    )


@pytest.fixture()
def calls(monkeypatch):
    """Record the calls to `nokap.capture()`, which returns a fake capture."""
    recorded: list[dict] = []

    def fake(**kwargs):
        recorded.append(kwargs)
        return fake_capture(kwargs.get("file"))

    monkeypatch.setattr(nokap, "capture", fake)
    return recorded


@pytest.fixture()
def page(tmp_path):
    html_file = tmp_path / "page.html"
    html_file.write_text("<p>Hi</p>")
    return str(html_file)


# The emulation options, at their defaults
NO_EMULATION = {
    "color_scheme": "light",
    "reduced_motion": False,
    "media": None,
    "background": None,
}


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
                "--dark",
                "--reduced-motion",
                "--media",
                "print",
                "--background",
                "#123456",
                "--block-network",
                "--allow-url",
                "example.com",
                "--allow-url",
                "https://cdn.example.org/*",
            ],
        )
        assert result.exit_code == 0, result.output
        assert calls == [
            {
                "url": "https://example.com",
                "file": "out.jpg",
                "format": None,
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
                "color_scheme": "dark",
                "reduced_motion": True,
                "media": "print",
                "background": "#123456",
                "block_network": True,
                "allow_urls": ["example.com", "https://cdn.example.org/*"],
            }
        ]

    def test_defaults_match_the_library(self, runner, calls):
        import inspect

        result = runner.invoke(cli, ["webshot", "https://example.com"])
        assert result.exit_code == 0, result.output
        kwargs = dict(calls[0])
        assert kwargs.pop("url") == "https://example.com"
        assert kwargs.pop("file") == "webshot.png"
        assert kwargs.pop("format") is None
        defaults = {
            name: param.default
            for name, param in inspect.signature(nokap._api.webshot).parameters.items()
            if name not in ("url", "file", "renderer")
        }
        assert kwargs == defaults

    def test_light(self, runner, calls):
        result = runner.invoke(cli, ["webshot", "x.html", "--light"])
        assert result.exit_code == 0, result.output
        assert calls[0]["color_scheme"] == "light"

    def test_one_number_stays_a_number(self, runner, calls):
        result = runner.invoke(
            cli, ["webshot", "x.html", "out.pdf", "--margins", "0", "-e", "5"]
        )
        assert result.exit_code == 0, result.output
        assert calls[0]["margins"] == 0.0
        assert calls[0]["expand"] == 5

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
            ("--media", "tv", "tv"),
            ("--format", "gif", "gif"),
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
        kwargs = calls[0]
        assert (kwargs["html"], kwargs["file"]) == ("<p>Hi</p>", "out.pdf")
        assert "url" not in kwargs
        assert kwargs["selector"] == "html"
        assert kwargs["page_size"] == "legal"
        assert kwargs["landscape"] is True
        assert kwargs["print_background"] is True
        assert kwargs["margins"] == 0.25

    def test_cliprect_replaces_the_default_selector(self, runner, calls, page):
        result = runner.invoke(cli, ["from-html", page, "--cliprect", "0,0,10,10"])
        assert result.exit_code == 0, result.output
        assert calls[0]["selector"] is None
        assert calls[0]["cliprect"] == (0, 0, 10, 10)

    @pytest.mark.parametrize("command", ["webshot", "from-html"])
    def test_selector_and_cliprect_conflict(self, runner, calls, page, command):
        result = runner.invoke(
            cli, [command, page, "-s", "p", "--cliprect", "0,0,10,10"]
        )
        assert result.exit_code == 2
        assert "either --selector or --cliprect" in result.output
        assert calls == []

    @pytest.mark.parametrize("error", [ValueError("bad value"), OSError("bad value")])
    def test_value_and_os_errors_are_reported(self, runner, monkeypatch, error):
        def fail(**kwargs):
            raise error

        monkeypatch.setattr(nokap, "capture", fail)
        result = runner.invoke(cli, ["webshot", "x.html"])
        assert result.exit_code == 1
        assert "Error: bad value" in result.output


class TestStdinAndStdout:
    def test_html_from_stdin(self, runner, calls):
        result = runner.invoke(
            cli, ["from-html", "-", "out.png"], input="<p>Héllo</p>".encode()
        )
        assert result.exit_code == 0, result.output
        assert calls[0]["html"] == "<p>Héllo</p>"
        assert calls[0]["base_url"] == "."
        assert result.stdout == "out.png\n"

    def test_a_file_resolves_against_its_directory(self, runner, calls, page):
        result = runner.invoke(cli, ["from-html", page, "out.png"])
        assert result.exit_code == 0, result.output
        assert calls[0]["base_url"] == Path(page).resolve().parent

    @pytest.mark.parametrize("source", ["file", "stdin"])
    def test_base_url_overrides_the_default(self, runner, calls, page, source):
        html_file = page if source == "file" else "-"
        result = runner.invoke(
            cli,
            ["from-html", html_file, "out.png", "--base-url", "https://x.org/a/"],
            input=b"<p>Hi</p>",
        )
        assert result.exit_code == 0, result.output
        assert calls[0]["base_url"] == "https://x.org/a/"

    def test_output_to_stdout(self, runner, calls):
        result = runner.invoke(cli, ["webshot", "x.html", "-"])
        assert result.exit_code == 0, result.output
        assert result.stdout_bytes == DATA
        assert result.stderr == ""
        assert calls[0]["file"] is None
        assert calls[0]["format"] == "png"

    def test_stdin_to_stdout(self, runner, calls):
        result = runner.invoke(
            cli, ["from-html", "-", "-", "--format", "WebP"], input=b"<p>Hi</p>"
        )
        assert result.exit_code == 0, result.output
        assert result.stdout_bytes == DATA
        assert calls[0]["html"] == "<p>Hi</p>"
        assert (calls[0]["file"], calls[0]["format"]) == (None, "webp")

    @pytest.mark.parametrize(
        ("format_", "file"),
        [("jpg", "webshot.jpg"), ("jpeg", "webshot.jpg"), ("pdf", "webshot.pdf")],
    )
    def test_format_names_the_default_file(self, runner, calls, format_, file):
        result = runner.invoke(cli, ["webshot", "x.html", "--format", format_])
        assert result.exit_code == 0, result.output
        assert (calls[0]["file"], calls[0]["format"]) == (file, format_)

    def test_errors_go_to_stderr(self, runner, monkeypatch):
        def fail(**kwargs):
            raise nokap.SelectorError("#nope")

        monkeypatch.setattr(nokap, "capture", fail)
        result = runner.invoke(cli, ["webshot", "x.html", "-", "-s", "#nope"])
        assert result.exit_code == 1
        assert result.stdout_bytes == b""
        assert "Error: No element matches selector: '#nope'" in result.stderr


def json_lines(text):
    return [json.loads(line) for line in text.splitlines()]


class TestJSON:
    """With --json, the commands print JSON that tools can rely on."""

    SUCCESS = {
        "schema": 1,
        "status": "success",
        "format": "png",
        "mime_type": "image/png",
        "width": 10,
        "height": 5,
        "bytes": len(DATA),
        "url": "https://example.com/",
        "path": "out.png",
        "timing": {"total": 0.5},
        "diagnostics": [],
    }

    @pytest.mark.parametrize(
        "args",
        [
            ["--json", "webshot", "x.html", "out.png"],
            ["webshot", "x.html", "out.png", "--json"],
        ],
    )
    def test_success(self, runner, calls, args):
        result = runner.invoke(cli, args)
        assert result.exit_code == 0, result.output
        assert json.loads(result.stdout) == self.SUCCESS
        assert result.stderr == ""

    def test_from_html(self, runner, calls, page):
        result = runner.invoke(cli, ["--json", "from-html", page, "out.png"])
        assert result.exit_code == 0, result.output
        assert json.loads(result.stdout) == self.SUCCESS

    def test_selector_miss(self, runner, monkeypatch):
        def fail(**kwargs):
            raise nokap.SelectorError("#nope")

        monkeypatch.setattr(nokap, "capture", fail)
        result = runner.invoke(cli, ["--json", "webshot", "x.html", "-s", "#nope"])
        assert result.exit_code == 1
        assert json.loads(result.stdout) == {
            "schema": 1,
            "status": "error",
            "error": {
                "type": "SelectorError",
                "message": "No element matches selector: '#nope'",
                "hint": "Check the selector. If the element is drawn after the page "
                "loads, wait for it with --wait-for.",
            },
            "diagnostics": [],
        }
        assert result.stderr == ""

    def test_blocked(self, runner, monkeypatch):
        def fail(**kwargs):
            raise nokap.BlockedError("https://x.org/", "the network is blocked")

        monkeypatch.setattr(nokap, "capture", fail)
        result = runner.invoke(
            cli, ["--json", "webshot", "https://x.org/", "--block-network"]
        )
        assert result.exit_code == 1
        error = json.loads(result.stdout)["error"]
        assert error["type"] == "BlockedError"
        assert error["message"] == (
            "Can't load 'https://x.org/': the network is blocked."
        )
        assert "--allow-url" in error["hint"]

    def test_strict_failure_has_the_diagnostics(self, runner, monkeypatch):
        def fail(**kwargs):
            log(WARNING, ERROR)
            raise nokap.CaptureProblemError((WARNING, ERROR), None)  # type: ignore[arg-type]

        monkeypatch.setattr(nokap, "capture", fail)
        result = runner.invoke(cli, ["--json", "webshot", "x.html", "--strict"])
        assert result.exit_code == 1
        output = json.loads(result.stdout)
        assert output["error"]["type"] == "CaptureProblemError"
        assert output["diagnostics"] == [WARNING.to_dict(), ERROR.to_dict()]
        # The JSON has them, so they aren't printed as well
        assert result.stderr == ""

    def test_warnings_are_only_in_the_json(self, runner, monkeypatch):
        def capture(**kwargs):
            log(WARNING)
            return fake_capture(kwargs["file"], diagnostics=(WARNING,))

        monkeypatch.setattr(nokap, "capture", capture)
        result = runner.invoke(cli, ["--json", "webshot", "x.html", "out.png"])
        assert result.exit_code == 0, result.output
        assert json.loads(result.stdout)["diagnostics"] == [WARNING.to_dict()]
        assert result.stderr == ""

    def test_with_stdout_output_it_goes_to_stderr(self, runner, calls):
        result = runner.invoke(cli, ["--json", "webshot", "x.html", "-"])
        assert result.exit_code == 0, result.output
        assert result.stdout_bytes == DATA
        assert json.loads(result.stderr) == self.SUCCESS | {"path": None}

    def test_usage_errors_are_not_json(self, runner, calls):
        # Click reports these before the command runs
        result = runner.invoke(cli, ["--json", "webshot", "x.html", "-z", "big"])
        assert result.exit_code == 2
        assert "Invalid value" in result.output

    def test_batch_with_bad_jobs(self, runner, tmp_path, monkeypatch):
        def capture(**kwargs):
            if "bad" in kwargs.get("url", ""):
                raise nokap.SelectorError("#nope")
            return fake_capture(kwargs["file"])

        monkeypatch.setattr(nokap, "capture", capture)
        manifest = tmp_path / "jobs.json"
        manifest.write_text(
            json.dumps(
                [
                    {"url": "good.html", "file": "a.png"},
                    {"url": "bad.html", "file": "b.png", "selector": "#nope"},
                    {"url": "good.html"},
                    {"url": "good.html", "file": "c.png", "zoomm": 2},
                ]
            )
        )
        out = tmp_path / "out"
        result = runner.invoke(cli, ["batch", str(manifest), "-o", str(out), "--json"])
        assert result.exit_code == 1
        lines = json_lines(result.stdout)
        assert lines[0] == {"job": 1, **self.SUCCESS, "path": str(out / "a.png")}
        assert lines[1] == {
            "schema": 1,
            "job": 2,
            "file": str(out / "b.png"),
            "status": "error",
            "error": {
                "type": "SelectorError",
                "message": "No element matches selector: '#nope'",
                "hint": "Check the selector. If the element is drawn after the page "
                "loads, wait for it with --wait-for.",
            },
            "diagnostics": [],
        }
        assert lines[2] == {
            "schema": 1,
            "job": 3,
            "status": "error",
            "file": None,
            "error": {
                "type": "InvalidJob",
                "message": "The job has no 'file' key.",
                "hint": None,
            },
            "diagnostics": [],
        }
        assert lines[3]["error"]["message"] == "The job has unknown keys: zoomm."
        assert lines[3]["error"]["hint"].startswith("Valid keys: url, html, file,")
        assert lines[3]["file"] == str(out / "c.png")
        assert lines[4] == {
            "schema": 1,
            "status": "error",
            "summary": {"total": 4, "succeeded": 1, "failed": 3},
        }
        assert len(lines) == 5
        assert result.stderr == ""

    def test_batch_success_summary(self, runner, tmp_path, calls):
        manifest = tmp_path / "jobs.json"
        manifest.write_text(json.dumps([{"html": "<p>a</p>", "file": "a.png"}]))
        result = runner.invoke(
            cli, ["--json", "batch", str(manifest), "-o", str(tmp_path)]
        )
        assert result.exit_code == 0, result.output
        assert json_lines(result.stdout)[-1] == {
            "schema": 1,
            "status": "success",
            "summary": {"total": 1, "succeeded": 1, "failed": 0},
        }

    @pytest.mark.parametrize(
        ("content", "message"),
        [("not json", "Can't read the manifest"), ("{}", "must be a JSON array")],
    )
    def test_batch_bad_manifest(self, runner, tmp_path, calls, content, message):
        manifest = tmp_path / "jobs.json"
        manifest.write_text(content)
        result = runner.invoke(cli, ["--json", "batch", str(manifest)])
        assert result.exit_code == 1
        output = json.loads(result.stdout)
        assert output["status"] == "error"
        assert output["error"]["type"] == "InvalidManifest"
        assert message in output["error"]["message"]

    def test_info(self, runner, monkeypatch):
        monkeypatch.setattr("nokap._cli.find_chrome", lambda: sys.executable)
        result = runner.invoke(cli, ["info", "--json"])
        assert result.exit_code == 0, result.output
        output = json.loads(result.stdout)
        assert set(output) == {
            "schema",
            "status",
            "nokap",
            "python",
            "platform",
            "platform_detail",
            "browser",
        }
        assert output["status"] == "success"
        assert output["browser"] == {
            "path": sys.executable,
            "type": "full browser",
            "version": f"Python {platform.python_version()}",
        }

    def test_info_without_a_browser(self, runner, monkeypatch):
        def missing():
            raise ChromeNotFoundError()

        monkeypatch.setattr("nokap._cli.find_chrome", missing)
        result = runner.invoke(cli, ["--json", "info"])
        assert result.exit_code == 1
        output = json.loads(result.stdout)
        assert output["status"] == "error"
        assert output["browser"] is None
        assert output["error"]["type"] == "ChromeNotFoundError"
        assert "install-chrome" in output["error"]["hint"]

    def test_doctor_without_a_browser(self, runner, monkeypatch):
        def missing():
            raise ChromeNotFoundError()

        monkeypatch.setattr("nokap._cli.find_chrome", missing)
        result = runner.invoke(cli, ["--json", "doctor"])
        assert result.exit_code == 1
        output = json.loads(result.stdout)
        assert output["status"] == "error"
        assert output["steps"] == [{"name": "find", "status": "error"}]
        assert output["error"]["type"] == "ChromeNotFoundError"

    def test_install_chrome(self, runner, monkeypatch):
        monkeypatch.setattr(nokap, "install_chrome", lambda v, force=False: "/cache/x")
        monkeypatch.setenv("CHROME_PATH", "/usr/bin/chromium")
        result = runner.invoke(cli, ["--json", "install-chrome"])
        assert result.exit_code == 0, result.output
        assert json.loads(result.stdout) == {
            "schema": 1,
            "status": "success",
            "path": "/cache/x",
            "chrome_path": "/usr/bin/chromium",
            "chrome_path_takes_precedence": True,
        }
        assert "Installing" in result.stderr

    def test_install_chrome_failure(self, runner, monkeypatch):
        def fail(version, *, force=False):
            raise nokap.NokapError("offline")

        monkeypatch.setattr(nokap, "install_chrome", fail)
        result = runner.invoke(cli, ["install-chrome", "--json"])
        assert result.exit_code == 1
        assert json.loads(result.stdout)["error"] == {
            "type": "NokapError",
            "message": "offline",
            "hint": None,
        }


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
        def capture(**kwargs):
            log(WARNING, ERROR)
            return fake_capture(kwargs["file"])

        monkeypatch.setattr(nokap, "capture", capture)
        result = runner.invoke(cli, ["webshot", "x.html", "out.png"])
        assert result.exit_code == 0, result.output
        assert result.stdout == "out.png\n"
        assert result.stderr == (
            "Warning: console.warn: careful\nWarning: Uncaught Error: boom\n"
        )

    def test_strict_failure_lists_errors_once(self, runner, monkeypatch, page):
        def capture(**kwargs):
            log(WARNING, ERROR)
            raise nokap.CaptureProblemError((WARNING, ERROR), None)  # type: ignore[arg-type]

        monkeypatch.setattr(nokap, "capture", capture)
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
        runner.invoke(cli, ["--json", "webshot", "x.html"])
        assert logging.getLogger("nokap").handlers == before

    def test_batch_indents_them_under_the_job(self, runner, tmp_path, monkeypatch):
        def capture(**kwargs):
            if "bad" in kwargs["url"]:
                log(ERROR)
                raise nokap.CaptureProblemError((ERROR,), None)  # type: ignore[arg-type]
            log(WARNING)
            return fake_capture(kwargs["file"])

        monkeypatch.setattr(nokap, "capture", capture)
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
        manifest = tmp_path / "jobs.json"
        manifest.write_text(json.dumps(jobs))
        out_dir = tmp_path / "out"
        return runner.invoke(cli, ["batch", str(manifest), "-o", str(out_dir), *args])

    @staticmethod
    def options(call):
        """The options of a call, without its source and file."""
        return {k: v for k, v in call.items() if k not in ("url", "html", "file")}

    def test_help_shows_all_options(self, runner):
        result = runner.invoke(cli, ["batch", "--help"])
        for option in [*CAPTURE_OPTIONS, "--json"]:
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
            "color_scheme": "dark",
            "background": "transparent",
            "block_network": True,
            "allow_urls": ["*.example.com"],
        }
        result = self.run(runner, tmp_path, [job])
        assert result.exit_code == 0, result.output
        assert calls[0]["url"] == "https://example.com"
        assert calls[0]["file"] == str(tmp_path / "out" / "a.jpg")
        assert self.options(calls[0]) == {
            "cliprect": (0, 0, 100, 50),
            "margins": (1, 0, 1, 0),
            "expand": 2,
            "quality": 70,
            "useragent": "bot",
            "vwidth": 400,
            "color_scheme": "dark",
            "background": "transparent",
            "block_network": True,
            "allow_urls": ("*.example.com",),
        }

    def test_command_line_options_are_defaults(self, runner, tmp_path, calls):
        jobs = [
            {"html": "<p>a</p>", "file": "a.pdf"},
            {"html": "<p>b</p>", "file": "b.pdf", "margins": 0, "landscape": False},
        ]
        result = self.run(
            runner, tmp_path, jobs, "--margins", "1", "--landscape", "-z", "2", "--dark"
        )
        assert result.exit_code == 0, result.output
        assert calls[0]["html"] == "<p>a</p>"
        assert self.options(calls[0]) == {
            "selector": "html",
            "margins": 1.0,
            "landscape": True,
            "zoom": 2.0,
            "color_scheme": "dark",
        }
        assert self.options(calls[1]) == {
            "selector": "html",
            "margins": 0,
            "landscape": False,
            "zoom": 2.0,
            "color_scheme": "dark",
        }

    def test_job_cliprect_replaces_the_default_selector(self, runner, tmp_path, calls):
        jobs = [
            {"html": "<p>a</p>", "file": "a.png", "cliprect": [0, 0, 5, 5]},
            {"url": "x.html", "file": "b.png", "cliprect": [0, 0, 5, 5]},
        ]
        result = self.run(runner, tmp_path, jobs, "-s", "p")
        assert result.exit_code == 0, result.output
        assert calls[0]["selector"] is None
        assert "selector" not in calls[1]

    def test_encoding_and_base_url_only_for_html_jobs(self, runner, tmp_path, calls):
        jobs = [
            {
                "html": "<p>a</p>",
                "file": "a.png",
                "encoding": "latin-1",
                "base_url": "assets",
            },
            {"url": "https://example.com", "file": "b.png", "encoding": "latin-1"},
            {"url": "https://example.com", "file": "c.png", "base_url": "assets"},
        ]
        result = self.run(runner, tmp_path, jobs)
        assert result.exit_code == 1
        assert len(calls) == 1
        assert self.options(calls[0]) == {
            "selector": "html",
            "encoding": "latin-1",
            "base_url": "assets",
        }
        assert "unknown keys: encoding" in result.output
        assert "unknown keys: base_url" in result.output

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

    def test_an_entry_that_is_not_an_object(self, runner, tmp_path, calls):
        result = self.run(runner, tmp_path, ["a.png", {"url": "x", "file": "b.png"}])
        assert result.exit_code == 1
        assert "Skipping entry that isn't an object" in result.output
        assert "1/2 succeeded" in result.output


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

    def test_selector_miss_json(self, runner, tmp_path):
        html_file = tmp_path / "page.html"
        html_file.write_text("<html><body><p>Hello</p></body></html>")
        result = runner.invoke(
            cli, ["--json", "webshot", str(html_file), "-", "-s", "#missing"]
        )
        assert result.exit_code == 1
        assert result.stdout_bytes == b""
        output = json.loads(result.stderr)
        assert output["status"] == "error"
        assert output["error"]["type"] == "SelectorError"
        assert "#missing" in output["error"]["message"]

    def test_success_json(self, runner, tmp_path):
        html_file = tmp_path / "page.html"
        html_file.write_text("<p>Hello</p>")
        out = tmp_path / "out.png"
        result = runner.invoke(cli, ["from-html", str(html_file), str(out), "--json"])
        assert result.exit_code == 0, result.output
        output = json.loads(result.stdout)
        assert output["status"] == "success"
        assert output["path"] == str(out.resolve())
        assert output["bytes"] == out.stat().st_size
        assert output["diagnostics"] == []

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

    def test_doctor_json(self, runner):
        result = runner.invoke(cli, ["doctor", "--json"])
        assert result.exit_code == 0, result.output
        output = json.loads(result.stdout)
        assert (output["schema"], output["status"]) == (1, "success")
        steps = output["steps"]
        assert [step["name"] for step in steps] == ["find", "launch", "png", "pdf"]
        assert all(step["status"] == "success" for step in steps)
        assert all(step["ms"] >= 0 for step in steps)
        assert steps[0]["path"] == nokap.find_chrome()
        assert steps[1]["transport"] in ("pipe", "websocket")
        assert steps[2]["bytes"] > 0 and steps[3]["bytes"] > 0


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
