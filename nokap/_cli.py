from __future__ import annotations

import inspect
import json
import logging
import os
import sys
import textwrap
import time
from collections.abc import Callable, Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, NoReturn, TypeVar, cast, get_args

import click
from click.core import ParameterSource

import nokap
from nokap._browser import find_chrome, is_headless_shell
from nokap._errors import (
    BlockedError,
    CaptureProblemError,
    ChromeNotFoundError,
    NavigationError,
    NokapError,
    PageLoadTimeout,
    SelectorError,
)
from nokap._types import PAPER_SIZES, Media, WaitUntil
from nokap._utils import current_platform

F = TypeVar("F", bound=Callable[..., Any])

# The version of the JSON that --json prints, in every object as "schema"
SCHEMA = 1


def _browser_type(path: str) -> str:
    return "chrome-headless-shell" if is_headless_shell(path) else "full browser"


_JSON_HELP = "Print the result, or the error, as JSON."


@click.group(invoke_without_command=True)
@click.version_option(package_name="nokap", prog_name="nokap")
@click.option("--json", "json_output", is_flag=True, help=_JSON_HELP)
@click.pass_context
def cli(ctx: click.Context, json_output: bool) -> None:
    """Screenshots and PDFs from web pages. Powered by headless Chrome.

    nokap captures web pages and HTML content as PNG, JPEG, WebP, or PDF
    using a headless Chrome browser. It can target specific elements via CSS
    selectors, add padding, and produce element-bounded PDFs sized exactly
    to the content.

    With --json (before or after the command), each command prints JSON
    instead: one object, or for 'batch', one line per job and then a
    summary. Each object has "schema": 1 and a "status" of "success" or
    "error".

    \b
    Examples:
      nokap webshot https://example.com screenshot.png
      nokap from-html table.html table.pdf -s "table" -e 10
      cat page.html | nokap from-html - - > page.png
      nokap --json webshot https://example.com
      nokap doctor
    """
    if ctx.invoked_subcommand is None:
        click.echo(ctx.get_help())


def _json_option(command: F) -> F:
    """The command's own --json, the same as the one before it."""
    return click.option("--json", "json_output", is_flag=True, help=_JSON_HELP)(command)


def _wants_json(ctx: click.Context, json_output: bool) -> bool:
    """Whether --json was given, before the command or after it."""
    return json_output or bool(ctx.find_root().params.get("json_output"))


def _emit(fields: dict[str, Any], *, err: bool = False) -> None:
    """Print one JSON object, on one line."""
    click.echo(json.dumps({"schema": SCHEMA, **fields}), err=err)


# What to try for an error, in the JSON
_HINTS: tuple[tuple[type[Exception], str], ...] = (
    (
        SelectorError,
        "Check the selector. If the element is drawn after the page loads, "
        "wait for it with --wait-for.",
    ),
    (
        PageLoadTimeout,
        "Raise --timeout, or check that the page and the wait conditions can finish.",
    ),
    (NavigationError, "Check the URL, and that the browser can reach it."),
    (
        BlockedError,
        "Without --block-network, or with --allow-url for what it needs, the "
        "page can load it.",
    ),
    (
        ChromeNotFoundError,
        "Run 'nokap install-chrome', or set CHROME_PATH to a Chrome or "
        "Chromium executable.",
    ),
    (
        CaptureProblemError,
        "The diagnostics say what went wrong. Without --strict, the capture "
        "is written anyway.",
    ),
)


def _error(error: BaseException, hint: str | None = None) -> dict[str, Any]:
    """An error, as JSON: its type, message and a hint."""
    if hint is None:
        hint = next((h for kind, h in _HINTS if isinstance(error, kind)), None)
    return {
        # ConnectionError_ is named so as not to shadow the builtin
        "type": type(error).__name__.rstrip("_"),
        "message": str(error),
        "hint": hint,
    }


def _failure(error: BaseException) -> dict[str, Any]:
    """A failed capture, as JSON, with the problems noticed."""
    diagnostics = error.diagnostics if isinstance(error, CaptureProblemError) else ()
    return {
        "status": "error",
        "error": _error(error),
        "diagnostics": [d.to_dict() for d in diagnostics],
    }


def _numbers(
    *counts: int, cast: type[int] | type[float] = float
) -> Callable[[click.Context, click.Parameter, Any], Any]:
    """
    An option callback for one number or several separated by commas, such as
    `0.5` or `1,0,1,0`. A single number stays a number; several are a tuple.
    """
    name = " or ".join(str(n) for n in counts)

    def convert(ctx: click.Context, param: click.Parameter, value: Any) -> Any:
        if not isinstance(value, str):
            return value
        try:
            numbers = tuple(cast(part) for part in value.split(","))
        except ValueError:
            raise click.BadParameter(f"{value!r} is not a list of numbers.") from None
        if len(numbers) not in counts:
            raise click.BadParameter(
                f"{value!r} has {len(numbers)} numbers, not {name}."
            )
        return numbers[0] if len(numbers) == 1 else numbers

    return convert


def _color_scheme(ctx: click.Context, param: click.Parameter, dark: Any) -> Any:
    """`--dark` or `--light` as the `color_scheme` of the library."""
    return "dark" if dark else "light"


def _patterns(ctx: click.Context, param: click.Parameter, value: Any) -> Any:
    """`--allow-url`, given or not, as the `allow_urls` of the library."""
    return list(value) if value else None


def _capture_options(selector: str | None) -> Callable[[F], F]:
    """
    The capture options shared by `webshot`, `from-html` and `batch`.

    They map onto the `nokap.webshot()` keywords of the same names, so the
    commands can't drift apart.
    """
    options = [
        click.option(
            "--selector",
            "-s",
            default=selector,
            help="CSS selector of the element to capture.",
        ),
        click.option(
            "--cliprect",
            type=str,
            callback=_numbers(4),
            default=None,
            metavar="X,Y,W,H",
            help="Region to capture, in CSS pixels (instead of a selector).",
        ),
        click.option(
            "--expand",
            "-e",
            type=str,
            callback=_numbers(1, 4, cast=int),
            default=0,
            metavar="PX",
            help="Pixels to add around the selector: one number, or "
            "TOP,RIGHT,BOTTOM,LEFT.",
        ),
        click.option(
            "--vwidth", default=992, type=int, help="Viewport width in pixels."
        ),
        click.option(
            "--vheight", default=744, type=int, help="Viewport height in pixels."
        ),
        click.option(
            "--zoom", "-z", default=1.0, type=float, help="Zoom/scale factor."
        ),
        click.option(
            "--max-size",
            type=click.IntRange(min=1),
            default=None,
            metavar="PX",
            help="Largest width or height of the image; a bigger one is drawn smaller.",
        ),
        click.option(
            "--max-pixels",
            type=click.IntRange(min=1),
            default=None,
            metavar="PX",
            help="Largest area of the image (width times height).",
        ),
        click.option(
            "--delay",
            "-d",
            default=0.2,
            type=float,
            help="Seconds to wait after the page loads and the waits are done.",
        ),
        click.option(
            "--wait-for",
            default=None,
            metavar="SELECTOR",
            help="Wait until this CSS selector matches a visible element.",
        ),
        click.option(
            "--wait-until",
            type=click.Choice(get_args(WaitUntil)),
            default="load",
            help="Page event to wait for: 'networkidle' also waits for half a "
            "second without network requests.",
        ),
        click.option(
            "--wait-js",
            default=None,
            metavar="EXPR",
            help="Wait until this JavaScript expression is truthy (a Promise is "
            "awaited).",
        ),
        click.option(
            "--timeout",
            default=30.0,
            type=float,
            help="Seconds to wait for the page to load and the waits to be done.",
        ),
        click.option(
            "--strict",
            is_flag=True,
            help="Fail if the capture has a problem, such as a JavaScript error, "
            "a missing resource or a blank image.",
        ),
        click.option(
            "--quality",
            type=click.IntRange(0, 100),
            default=None,
            help="JPEG or WebP quality (0-100).",
        ),
        click.option("--useragent", default=None, help="Custom User-Agent string."),
        click.option(
            "--page-size",
            type=click.Choice(sorted(PAPER_SIZES), case_sensitive=False),
            default="letter",
            help="Paper size for PDF.",
        ),
        click.option(
            "--margins",
            type=str,
            callback=_numbers(1, 4),
            default=0.5,
            metavar="IN",
            help="PDF margins in inches: one number, or TOP,RIGHT,BOTTOM,LEFT.",
        ),
        click.option(
            "--landscape", is_flag=True, help="Use landscape orientation for PDF."
        ),
        click.option(
            "--print-background", is_flag=True, help="Print CSS backgrounds in PDF."
        ),
        click.option(
            "--dark/--light",
            "color_scheme",
            default=False,
            callback=_color_scheme,
            help="Draw the page in its dark (or light) color scheme, the one its "
            "prefers-color-scheme media queries pick (default: light).",
        ),
        click.option(
            "--reduced-motion",
            is_flag=True,
            help="Tell the page the user prefers reduced motion.",
        ),
        click.option(
            "--media",
            type=click.Choice(get_args(Media)),
            default=None,
            help="CSS media type to draw with (default: screen for images, print "
            "for PDF).",
        ),
        click.option(
            "--background",
            default=None,
            metavar="COLOR",
            help="CSS color to draw where the page has no background, instead of "
            "white, or 'transparent' (PNG or WebP).",
        ),
        click.option(
            "--block-network",
            is_flag=True,
            help="Fail every request the page makes (to the network or to local "
            "files), except for data: and blob: URLs. The page itself loads.",
        ),
        click.option(
            "--allow-url",
            "allow_urls",
            multiple=True,
            callback=_patterns,
            metavar="GLOB",
            help="Allow only what matches, besides the page: a host such as "
            "'*.example.com', or a URL with '://'. Repeat for more.",
        ),
    ]

    def decorate(command: F) -> F:
        for option in reversed(options):
            command = option(command)
        return command

    return decorate


class _Warnings(logging.Handler):
    """
    Hold the `nokap` logger's warnings (the capture's diagnostics) until the
    line in progress is done, then print them to stderr. With `quiet`, drop
    them instead, as the JSON has them.
    """

    def __init__(self, quiet: bool = False) -> None:
        super().__init__(logging.WARNING)
        self._pending: list[logging.LogRecord] = []
        self._quiet = quiet

    def emit(self, record: logging.LogRecord) -> None:
        self._pending.append(record)

    def echo(self, indent: str = "", error: BaseException | None = None) -> None:
        """Print the warnings so far, leaving out the errors `error` lists."""
        listed = (
            [d for d in error.diagnostics if d.severity == "error"]
            if isinstance(error, CaptureProblemError)
            else []
        )
        if self._quiet:
            self._pending.clear()
        for record in self._pending:
            if getattr(record, "diagnostic", None) not in listed:
                click.echo(f"{indent}Warning: {record.getMessage()}", err=True)
        self._pending.clear()


@contextmanager
def _warnings(quiet: bool = False) -> Generator[_Warnings]:
    """Collect the warnings logged while the command runs."""
    logger = logging.getLogger("nokap")
    handler = _Warnings(quiet)
    logger.addHandler(handler)
    try:
        yield handler
    finally:
        logger.removeHandler(handler)
        handler.echo()


def _given(ctx: click.Context, options: dict[str, Any]) -> dict[str, Any]:
    """The options set on the command line, rather than left at their default."""
    return {
        name: value
        for name, value in options.items()
        if ctx.get_parameter_source(name) is not ParameterSource.DEFAULT
    }


def _without_default_selector(
    ctx: click.Context, options: dict[str, Any]
) -> dict[str, Any]:
    """Drop a default selector when `--cliprect` picks the region instead."""
    if options["cliprect"] is not None:
        if ctx.get_parameter_source("selector") is ParameterSource.DEFAULT:
            options["selector"] = None
        elif options["selector"] is not None:
            raise click.UsageError("Use either --selector or --cliprect, not both.")
    return options


_FORMATS = ("png", "jpeg", "jpg", "webp", "pdf")


def _output_options(command: F) -> F:
    """`--format` and `--json`, for the commands that make one capture."""
    command = _json_option(command)
    return click.option(
        "--format",
        "format_",
        type=click.Choice(_FORMATS, case_sensitive=False),
        default=None,
        help="Output format, if not the extension of FILE (default: png, when "
        "FILE is - or not given).",
    )(command)


def _capture_one(
    file: str | None,
    format_: str | None,
    as_json: bool,
    **options: Any,
) -> None:
    """
    Make one capture and report it. A `file` of `-` writes the output to
    stdout, and the messages go to stderr.
    """
    to_stdout = file == "-"
    if to_stdout:
        if sys.stdout.buffer.isatty():
            raise click.UsageError(
                "Not writing the output to a terminal. Redirect it to a file or "
                "a pipe, or give FILE."
            )
        options |= {"file": None, "format": format_ or "png"}
    else:
        if file is None:
            extension = {"jpeg": "jpg"}.get(format_ or "png", format_ or "png")
            file = f"webshot.{extension}"
        options |= {"file": file, "format": format_}
    with _warnings(quiet=as_json) as warnings:
        try:
            result = nokap.capture(**options)
        except (NokapError, ValueError, OSError) as e:
            if as_json:
                _emit(_failure(e), err=to_stdout)
            else:
                warnings.echo(error=e)
                click.echo(f"Error: {e}", err=True)
            sys.exit(1)
        finally:
            nokap.close()
        if to_stdout:
            stdout = sys.stdout.buffer
            stdout.write(result.data)
            stdout.flush()
        if as_json:
            _emit({"status": "success", **result.to_dict()}, err=to_stdout)
        elif not to_stdout:
            click.echo(result.path)


@cli.command()
@click.argument("url")
@click.argument("file", required=False)
@_capture_options(selector=None)
@_output_options
@click.pass_context
def webshot(
    ctx: click.Context,
    url: str,
    file: str | None,
    format_: str | None,
    json_output: bool,
    **options: Any,
) -> None:
    """Take a screenshot or PDF of a URL or local file.

    URL can be an http/https URL or a local file path. `FILE` is the output
    path (default: `webshot.png`), or `-` for stdout. The output format is
    determined by the file extension: `.png`, `.jpg`, `.webp` for raster
    images; `.pdf` for PDF. --format sets it for stdout.

    When a selector is provided, only the matching element is captured
    (cropped to its bounding box). For PDF output with a selector, the
    paper is sized exactly to the element, producing a tight-fit vector PDF.

    \b
    Examples:
      nokap webshot https://example.com page.png
      nokap webshot https://example.com hero.png -s "h1" -z 2
      nokap webshot page.html table.png -s "table" -e 10 -z 2
      nokap webshot https://example.com mobile.png --vwidth 375 --vheight 812
      nokap webshot https://example.com top.jpg --cliprect 0,0,800,400 --quality 80
      nokap webshot https://example.com doc.pdf --page-size a4 --margins 1
      nokap webshot report.html report.pdf --landscape --print-background
      nokap webshot https://example.com shot.png -d 2.0
      nokap webshot dashboard.html chart.png -s "#chart" --wait-for "#chart svg"
      nokap webshot https://example.com app.png --wait-until networkidle --strict
      nokap webshot https://example.com dark.png --dark --reduced-motion
      nokap webshot https://example.com - --format webp > page.webp
      nokap webshot https://example.com --json
      nokap webshot page.html offline.png --block-network
      nokap webshot https://example.com own.png --allow-url example.com
    """
    options = _without_default_selector(ctx, options)
    _capture_one(file, format_, _wants_json(ctx, json_output), url=url, **options)


@cli.command("from-html")
@click.argument(
    "html_file", type=click.Path(exists=True, dir_okay=False, allow_dash=True)
)
@click.argument("file", required=False)
@click.option(
    "--base-url",
    default=None,
    metavar="DIR|URL",
    help="What relative paths in the HTML resolve against: a directory, or an "
    "http, https or file URL (default: the directory of HTML_FILE, or the "
    "current directory for stdin).",
)
@_capture_options(selector="html")
@_output_options
@click.pass_context
def from_html(
    ctx: click.Context,
    html_file: str,
    file: str | None,
    base_url: str | None,
    format_: str | None,
    json_output: bool,
    **options: Any,
) -> None:
    """Render an HTML file to an image or PDF.

    `HTML_FILE` is a path to an HTML file to render, or `-` to read the HTML
    from stdin. `FILE` is the output path (default: `webshot.png`), or `-`
    for stdout. Unlike 'nokap webshot', this command defaults to
    `selector="html"` so the entire document is captured regardless of
    viewport height.

    Relative paths in the HTML (to images, stylesheets or scripts) resolve
    against the file's directory, or the current directory for stdin.
    --base-url picks another.

    This is the natural choice for HTML generated by packages like Great
    Tables, Plotly, or custom report builders. Combine with a selector
    and `.pdf` extension to produce element-bounded vector PDFs.

    \b
    Examples:
      nokap from-html report.html report.png
      nokap from-html data.html table.png -s "table" -z 2
      nokap from-html chart.html chart.png -s "#chart" -e 20
      nokap from-html gt_table.html table.pdf -s "table" -e 5
      nokap from-html invoice.html invoice.pdf --page-size a4 --print-background
      nokap from-html slides.html slides.pdf --landscape --margins 0
      nokap from-html plot.html plot.png --wait-js "window.plotReady === true"
      cat table.html | nokap from-html - table.png --base-url assets/
      nokap from-html logo.html - --background transparent > logo.png
      nokap from-html untrusted.html safe.png --block-network
    """
    options = _without_default_selector(ctx, options)
    if html_file == "-":
        html = sys.stdin.buffer.read().decode("utf-8")
        base: str | Path = "."
    else:
        html = Path(html_file).read_text(encoding="utf-8")
        base = Path(html_file).resolve().parent
    _capture_one(
        file,
        format_,
        _wants_json(ctx, json_output),
        html=html,
        base_url=base if base_url is None else base_url,
        **options,
    )


@cli.command("install-chrome")
@click.option(
    "--version",
    "version_",
    default="stable",
    show_default=True,
    help="Channel (stable, beta, dev, canary), milestone (e.g., 156), or version.",
)
@click.option("--force", is_flag=True, help="Reinstall even if already present.")
@_json_option
@click.pass_context
def install_chrome(
    ctx: click.Context, version_: str, force: bool, json_output: bool
) -> None:
    """Download chrome-headless-shell from Chrome for Testing.

    chrome-headless-shell is Chrome's standalone headless build. It starts
    faster than full Chrome and works inside macOS sandboxes (such as those
    used by coding agents) where full Chrome aborts. nokap uses it
    automatically once installed; CHROME_PATH still takes precedence.

    The browser goes into nokap's cache directory (set NOKAP_CACHE_DIR to
    change it). Nothing is downloaded unless you run this command.

    \b
    Examples:
      nokap install-chrome
      nokap install-chrome --version 156
      nokap install-chrome --version beta --force
    """
    as_json = _wants_json(ctx, json_output)
    # With --json, stdout has only the JSON
    click.echo(f"Installing chrome-headless-shell ({version_})...", err=as_json)
    try:
        path = nokap.install_chrome(version_, force=force)
    except NokapError as e:
        if as_json:
            _emit({"status": "error", "error": _error(e)})
        else:
            click.echo(f"Error: {e}", err=True)
        sys.exit(1)
    env_path = os.environ.get("CHROME_PATH")
    overridden = bool(env_path) and env_path != path
    if as_json:
        _emit(
            {
                "status": "success",
                "path": path,
                "chrome_path": env_path or None,
                "chrome_path_takes_precedence": overridden,
            }
        )
        return
    click.echo(f"Installed: {path}")
    if overridden:
        click.echo(f"Note: CHROME_PATH is set ({env_path}) and takes precedence.")


def _system() -> dict[str, str]:
    """The versions and platform that `info` and `doctor` report."""
    import platform
    from importlib.metadata import version

    return {
        "nokap": version("nokap"),
        "python": sys.version.split()[0],
        "platform": current_platform(),
        "platform_detail": platform.platform(),
    }


def _echo_system(system: dict[str, str]) -> None:
    click.echo(f"nokap version: {system['nokap']}")
    click.echo(f"Python: {system['python']}")
    click.echo(f"Platform: {system['platform']} ({system['platform_detail']})")
    click.echo("")


@cli.command()
@_json_option
@click.pass_context
def info(ctx: click.Context, json_output: bool) -> None:
    """Display system info and whether a compatible browser is found.

    Shows the nokap version, Python version, platform, and whether a
    Chrome/Chromium binary can be located. This is a quick sanity check
    that does NOT launch Chrome. Use 'nokap doctor' for a full end-to-end
    diagnostic that actually tests captures.

    \b
    Examples:
      nokap info
      nokap info --json
    """
    import subprocess

    as_json = _wants_json(ctx, json_output)
    system = _system()
    if not as_json:
        _echo_system(system)

    try:
        chrome_path = find_chrome()
    except ChromeNotFoundError as e:
        if as_json:
            _emit(
                {
                    "status": "error",
                    **system,
                    "browser": None,
                    "error": _error(e),
                }
            )
        else:
            click.echo("Browser found: No")
            click.echo(
                "Install Chrome or Chromium, run 'nokap install-chrome', or set "
                "the CHROME_PATH environment variable."
            )
        sys.exit(1)

    browser: dict[str, Any] = {
        "path": chrome_path,
        "type": _browser_type(chrome_path),
        "version": None,
    }
    try:
        result = subprocess.run(
            [chrome_path, "--version"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        browser["version"] = result.stdout.strip() or None
    except (subprocess.TimeoutExpired, OSError):
        pass

    if as_json:
        _emit({"status": "success", **system, "browser": browser})
        return
    click.echo(f"Browser found: {browser['path']}")
    click.echo(f"Browser type: {browser['type']}")
    if browser["version"]:
        click.echo(f"Browser version: {browser['version']}")


@cli.command()
@_json_option
@click.pass_context
def doctor(ctx: click.Context, json_output: bool) -> None:
    """Run a full diagnostic: find Chrome, launch it, and test a capture.

    Goes beyond 'nokap info' by actually launching headless Chrome, creating
    a tab, rendering a test page, and capturing both a PNG screenshot and an
    element-bounded PDF. Reports timing for each step so you can identify
    bottlenecks in CI or slow environments.

    \b
    Steps performed:

    1. Locate Chrome/Chromium binary
    2. Launch headless Chrome and connect via WebSocket
    3. Render test HTML and capture as PNG
    4. Render test HTML and capture as element-bounded PDF

    \b
    Examples:
      nokap doctor              # Run full diagnostic
      nokap doctor --json
      CHROME_PATH=/usr/bin/chromium nokap doctor
    """
    from nokap._api import _get_renderer

    as_json = _wants_json(ctx, json_output)
    system = _system()
    steps: list[dict[str, Any]] = []
    if not as_json:
        click.echo("nokap doctor")
        click.echo("=" * 40)
        _echo_system(system)

    def run(
        number: int,
        name: str,
        title: str,
        check: Callable[[], Any],
        hint: Callable[[Exception], str | None] = lambda _: None,
    ) -> Any:
        """Run a step and time it; if it fails, say so and exit."""
        if not as_json:
            click.echo(f"{number}. {title}...", nl=False)
        started = time.perf_counter()
        try:
            value = check()
        except Exception as e:
            nokap.close()
            steps.append({"name": name, "status": "error"})
            tip = hint(e)
            if as_json:
                failure = {"steps": steps, "error": _error(e, tip)}
                _emit({"status": "error", **system, **failure})
            else:
                click.echo(" FAIL")
                for line in (str(e), tip):
                    if line:
                        click.echo(f"   {line}")
            sys.exit(1)
        ms = (time.perf_counter() - started) * 1000
        steps.append({"name": name, "status": "success", "ms": round(ms, 1)})
        return value

    def done(details: dict[str, Any], *lines: str) -> None:
        """Add a step's facts, and print them after its timing."""
        steps[-1].update(details)
        if as_json:
            return
        ms = steps[-1]["ms"]
        size = details.get("bytes")
        extra = "" if size is None else f", {size / 1024:.1f} KB"
        click.echo(f" OK ({ms:.0f}ms{extra})")
        for line in lines:
            click.echo(f"   {line}")

    # Step 1: Find Chrome
    chrome_path = run(1, "find", "Finding Chrome", find_chrome)
    extra_args = os.environ.get("NOKAP_CHROME_ARGS") or None
    lines = [f"Path: {chrome_path}", f"Type: {_browser_type(chrome_path)}"]
    if extra_args:
        lines.append(f"NOKAP_CHROME_ARGS: {extra_args}")
    done(
        {
            "path": chrome_path,
            "type": _browser_type(chrome_path),
            "chrome_args": extra_args,
        },
        *lines,
    )

    # Step 2: Launch Chrome
    def try_headless_shell(error: Exception) -> str | None:
        if is_headless_shell(chrome_path) or "install-chrome" in str(error):
            return None
        return (
            "If full Chrome can't start here, try chrome-headless-shell: run "
            "'nokap install-chrome'."
        )

    browser = run(
        2,
        "launch",
        "Launching headless Chrome",
        lambda: _get_renderer().browser,
        try_headless_shell,
    )
    websocket = None if browser.transport == "pipe" else browser.ws_url
    done(
        {"transport": browser.transport, "websocket": websocket},
        "Transport: pipe" if websocket is None else f"WebSocket: {websocket}",
    )

    # Step 3: Test a capture
    png = run(
        3,
        "png",
        "Test capture (HTML → PNG)",
        lambda: nokap.capture(
            html="<html><body><h1>nokap doctor test</h1></body></html>",
            selector="html",
            delay=0,
        ),
    )
    done({"bytes": len(png.data)})

    # Step 4: Test element-bounded PDF
    pdf = run(
        4,
        "pdf",
        "Test capture (HTML → element PDF)",
        lambda: nokap.capture(
            html="<html><body><table><tr><td>A</td><td>B</td></tr></table></body></html>",
            format="pdf",
            selector="table",
            delay=0,
        ),
    )
    done({"bytes": len(pdf.data)})
    nokap.close()

    if as_json:
        _emit({"status": "success", **system, "steps": steps})
        return
    click.echo("")
    click.echo("All checks passed.")


# Every `webshot()` option is a job key; HTML jobs also take `from_html()`'s
_JOB_OPTIONS = frozenset(inspect.signature(nokap.webshot).parameters) - {
    "url",
    "file",
    "renderer",
}
_HTML_JOB_OPTIONS = _JOB_OPTIONS | {"encoding", "base_url"}


@cli.command()
@click.argument("manifest", type=click.Path(exists=True))
@click.option(
    "--output-dir",
    "-o",
    default=".",
    type=click.Path(),
    help="Directory to write output files.",
)
@_capture_options(selector=None)
@_json_option
@click.pass_context
def batch(
    ctx: click.Context,
    manifest: str,
    output_dir: str,
    json_output: bool,
    **options: Any,
) -> None:
    """Capture multiple URLs/files from a JSON manifest.

    `MANIFEST` is a path to a JSON file containing an array of capture jobs.
    Each job object requires a 'file' key (output filename) and either a
    'url' or 'html' key (source). All other keys are `webshot()` keywords
    ('encoding' and 'base_url' too, for HTML jobs) and override the
    command-line options, which apply to every job. A job with an unknown
    key fails and lists the valid ones. Give 'cliprect' as a list of four
    numbers, and 'margins' or 'expand' as one number or a list of four.
    Relative paths in an HTML job resolve against the current directory,
    unless it has a 'base_url'.

    Chrome is launched once and reused across all jobs, making batch
    processing significantly faster than individual 'nokap webshot' calls.
    Jobs that fail are reported individually without stopping the batch.
    With --json, each job prints a line of JSON, with its number as "job",
    and a last line has the "summary".

    \b
    Example manifest (captures.json):

    [
      {"url": "https://example.com", "file": "homepage.png"},
      {"url": "report.html", "file": "report.pdf", "selector": "table"},
      {"html": "<h1>Hello</h1>", "file": "hello.png", "zoom": 2},
      {"url": "https://example.com", "file": "top.jpg",
       "cliprect": [0, 0, 800, 400], "quality": 80}
    ]

    \b
    Examples:
      nokap batch captures.json -o output/
      nokap batch tables.json -o images/ -s "table" -z 2 -e 5
      nokap batch pages.json -o out/ -d 0
      nokap batch docs.json -o pdfs/ --page-size a4 --margins 0.75
      nokap batch pages.json -o out/ --json
    """
    as_json = _wants_json(ctx, json_output)
    defaults = _given(ctx, options)
    manifest_path = Path(manifest)
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    def bad_manifest(message: str, prose: str | None = None) -> NoReturn:
        if as_json:
            error = {"type": "InvalidManifest", "message": message, "hint": None}
            _emit({"status": "error", "error": error})
        else:
            click.echo(prose or f"Error: {message}", err=True)
        sys.exit(1)

    try:
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as e:
        bad_manifest(f"Can't read the manifest: {e}", f"Error reading manifest: {e}")

    if not isinstance(raw, list):
        bad_manifest("Manifest must be a JSON array of objects.")

    jobs = cast(list[object], raw)
    total = len(jobs)
    failed = 0

    def skip(
        i: int, file: object, reason: str, message: str, hint: str | None = None
    ) -> None:
        """Report a job that can't run: `reason` in prose, `message` in JSON."""
        if as_json:
            error = {"type": "InvalidJob", "message": message, "hint": hint}
            file = file if isinstance(file, str) else None
            _emit(
                {
                    "job": i,
                    "status": "error",
                    "file": file,
                    "error": error,
                    "diagnostics": [],
                }
            )
        else:
            click.echo(f"  [{i}/{total}] Skipping entry {reason}", err=True)

    with _warnings(quiet=as_json) as warnings:
        for i, entry in enumerate(jobs, 1):
            if not isinstance(entry, dict):
                skip(i, None, "that isn't an object", "The job isn't an object.")
                failed += 1
                continue
            job = cast(dict[str, object], entry)

            # Determine output file
            file_name = job.get("file")
            if not file_name or not isinstance(file_name, str):
                skip(i, None, "without 'file' key", "The job has no 'file' key.")
                failed += 1
                continue

            out_file = out_dir / file_name

            # Determine source
            url = job.get("url")
            html = job.get("html")

            if not url and not html:
                skip(
                    i,
                    str(out_file),
                    "without 'url' or 'html' key",
                    "The job has no 'url' or 'html' key.",
                )
                failed += 1
                continue

            job_options = {
                k: v for k, v in job.items() if k not in ("url", "html", "file")
            }
            valid = _HTML_JOB_OPTIONS if html else _JOB_OPTIONS
            unknown = sorted(set(job_options) - valid)
            if unknown:
                valid_keys = f"Valid keys: url, html, file, {', '.join(sorted(valid))}"
                skip(
                    i,
                    str(out_file),
                    f"with unknown keys: {', '.join(unknown)}. {valid_keys}",
                    f"The job has unknown keys: {', '.join(unknown)}.",
                    valid_keys,
                )
                failed += 1
                continue

            # Job keys override the command-line options. JSON has lists, not tuples.
            kwargs: dict[str, Any] = dict(defaults)
            for key, value in job_options.items():
                kwargs[key] = tuple(value) if isinstance(value, list) else value  # type: ignore[arg-type]
            if "cliprect" in job_options and "selector" not in job_options:
                kwargs.pop("selector", None)
            if html and "selector" not in kwargs:
                # As for from_html(), the whole page, unless a region is given
                kwargs["selector"] = None if kwargs.get("cliprect") else "html"
            source = {"html": str(html)} if html else {"url": str(url)}

            if not as_json:
                label = url or "(html string)"
                click.echo(f"  [{i}/{total}] {label} → {out_file} ...", nl=False)

            try:
                result = nokap.capture(**source, file=str(out_file), **kwargs)
            except Exception as e:
                failed += 1
                if as_json:
                    warnings.echo()
                    _emit({"job": i, "file": str(out_file), **_failure(e)})
                    continue
                click.echo(" FAIL")
                click.echo(textwrap.indent(str(e), "       "), err=True)
                warnings.echo(indent="       ", error=e)
                continue
            if as_json:
                warnings.echo()
                _emit({"job": i, "status": "success", **result.to_dict()})
            else:
                click.echo(" OK")
                warnings.echo(indent="       ")

    nokap.close()

    if as_json:
        summary = {"total": total, "succeeded": total - failed, "failed": failed}
        _emit({"status": "error" if failed else "success", "summary": summary})
    elif failed:
        click.echo("")
        click.echo(f"Done: {total - failed}/{total} succeeded, {failed} failed.")
    else:
        click.echo("")
        click.echo(f"Done: {total}/{total} succeeded.")
    if failed:
        sys.exit(1)
