from __future__ import annotations

import inspect
import logging
import os
import sys
import textwrap
from collections.abc import Callable, Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, TypeVar, cast, get_args

import click
from click.core import ParameterSource

import nokap
from nokap._browser import find_chrome, is_headless_shell
from nokap._errors import CaptureProblemError, ChromeNotFoundError, NokapError
from nokap._types import PAPER_SIZES, WaitUntil
from nokap._utils import current_platform

F = TypeVar("F", bound=Callable[..., Any])


def _browser_type(path: str) -> str:
    return "chrome-headless-shell" if is_headless_shell(path) else "full browser"


@click.group(invoke_without_command=True)
@click.version_option(package_name="nokap", prog_name="nokap")
@click.pass_context
def cli(ctx: click.Context) -> None:
    """Screenshots and PDFs from web pages. Powered by headless Chrome.

    nokap captures web pages and HTML content as PNG, JPEG, WebP, or PDF
    using a headless Chrome browser. It can target specific elements via CSS
    selectors, add padding, and produce element-bounded PDFs sized exactly
    to the content.

    \b
    Examples:
      nokap webshot https://example.com screenshot.png
      nokap from-html table.html table.pdf -s "table" -e 10
      nokap doctor
    """
    if ctx.invoked_subcommand is None:
        click.echo(ctx.get_help())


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
    ]

    def decorate(command: F) -> F:
        for option in reversed(options):
            command = option(command)
        return command

    return decorate


class _Warnings(logging.Handler):
    """
    Hold the `nokap` logger's warnings (the capture's diagnostics) until the
    line in progress is done, then print them to stderr.
    """

    def __init__(self) -> None:
        super().__init__(logging.WARNING)
        self._pending: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self._pending.append(record)

    def echo(self, indent: str = "", error: BaseException | None = None) -> None:
        """Print the warnings so far, leaving out the errors `error` lists."""
        listed = (
            [d for d in error.diagnostics if d.severity == "error"]
            if isinstance(error, CaptureProblemError)
            else []
        )
        for record in self._pending:
            if getattr(record, "diagnostic", None) not in listed:
                click.echo(f"{indent}Warning: {record.getMessage()}", err=True)
        self._pending.clear()


@contextmanager
def _warnings() -> Generator[_Warnings]:
    """Collect the warnings logged while the command runs."""
    logger = logging.getLogger("nokap")
    handler = _Warnings()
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


@cli.command()
@click.argument("url")
@click.argument("file", default="webshot.png")
@_capture_options(selector=None)
@click.pass_context
def webshot(ctx: click.Context, url: str, file: str, **options: Any) -> None:
    """Take a screenshot or PDF of a URL or local file.

    URL can be an http/https URL or a local file path. `FILE` is the output
    path (default: `webshot.png`). The output format is determined by the file
    extension: `.png`, `.jpg`, `.webp` for raster images; `.pdf` for PDF.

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
    """
    options = _without_default_selector(ctx, options)
    with _warnings() as warnings:
        try:
            result = nokap.webshot(url, file, **options)
            click.echo(result)
        except (nokap.NokapError, ValueError) as e:
            warnings.echo(error=e)
            click.echo(f"Error: {e}", err=True)
            sys.exit(1)
        finally:
            nokap.close()


@cli.command("from-html")
@click.argument("html_file", type=click.Path(exists=True))
@click.argument("file", default="webshot.png")
@_capture_options(selector="html")
@click.pass_context
def from_html(ctx: click.Context, html_file: str, file: str, **options: Any) -> None:
    """Render an HTML file to an image or PDF.

    `HTML_FILE` is a path to an HTML file to render. `FILE` is the output path
    (default: `webshot.png`). Unlike 'nokap webshot', this command defaults to
    `selector="html"` so the entire document is captured regardless of
    viewport height.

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
    """
    options = _without_default_selector(ctx, options)
    html_content = Path(html_file).read_text(encoding="utf-8")
    with _warnings() as warnings:
        try:
            result = nokap.from_html(html_content, file, **options)
            click.echo(result)
        except (nokap.NokapError, ValueError) as e:
            warnings.echo(error=e)
            click.echo(f"Error: {e}", err=True)
            sys.exit(1)
        finally:
            nokap.close()


@cli.command("install-chrome")
@click.option(
    "--version",
    "version_",
    default="stable",
    show_default=True,
    help="Channel (stable, beta, dev, canary), milestone (e.g., 156), or version.",
)
@click.option("--force", is_flag=True, help="Reinstall even if already present.")
def install_chrome(version_: str, force: bool) -> None:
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
    click.echo(f"Installing chrome-headless-shell ({version_})...")
    try:
        path = nokap.install_chrome(version_, force=force)
    except NokapError as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)
    click.echo(f"Installed: {path}")

    env_path = os.environ.get("CHROME_PATH")
    if env_path and env_path != path:
        click.echo(f"Note: CHROME_PATH is set ({env_path}) and takes precedence.")


@cli.command()
def info() -> None:
    """Display system info and whether a compatible browser is found.

    Shows the nokap version, Python version, platform, and whether a
    Chrome/Chromium binary can be located. This is a quick sanity check
    that does NOT launch Chrome. Use 'nokap doctor' for a full end-to-end
    diagnostic that actually tests captures.

    \b
    Examples:
      nokap info
    """
    import platform
    import subprocess
    from importlib.metadata import version

    click.echo(f"nokap version: {version('nokap')}")
    click.echo(f"Python: {sys.version.split()[0]}")
    click.echo(f"Platform: {current_platform()} ({platform.platform()})")
    click.echo("")

    try:
        chrome_path = find_chrome()
        click.echo(f"Browser found: {chrome_path}")
        click.echo(f"Browser type: {_browser_type(chrome_path)}")

        # Try to get the version
        try:
            result = subprocess.run(
                [chrome_path, "--version"],
                capture_output=True,
                text=True,
                timeout=5,
            )
            version = result.stdout.strip()
            if version:
                click.echo(f"Browser version: {version}")
        except (subprocess.TimeoutExpired, OSError):
            pass

    except ChromeNotFoundError:
        click.echo("Browser found: No")
        click.echo(
            "Install Chrome or Chromium, run 'nokap install-chrome', or set the "
            "CHROME_PATH environment variable."
        )
        sys.exit(1)


@cli.command()
def doctor() -> None:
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
      CHROME_PATH=/usr/bin/chromium nokap doctor
    """
    import platform
    import time
    from importlib.metadata import version

    click.echo("nokap doctor")
    click.echo("=" * 40)
    click.echo(f"nokap version: {version('nokap')}")
    click.echo(f"Python: {sys.version.split()[0]}")
    click.echo(f"Platform: {current_platform()} ({platform.platform()})")
    click.echo("")

    # Step 1: Find Chrome
    click.echo("1. Finding Chrome...", nl=False)
    t0 = time.perf_counter()
    try:
        chrome_path = find_chrome()
    except ChromeNotFoundError:
        click.echo(" FAIL")
        click.echo(
            "   Chrome/Chromium not found. Install it, run 'nokap install-chrome', "
            "or set CHROME_PATH."
        )
        sys.exit(1)
    elapsed = (time.perf_counter() - t0) * 1000
    click.echo(f" OK ({elapsed:.0f}ms)")
    click.echo(f"   Path: {chrome_path}")
    click.echo(f"   Type: {_browser_type(chrome_path)}")
    extra_args = os.environ.get("NOKAP_CHROME_ARGS")
    if extra_args:
        click.echo(f"   NOKAP_CHROME_ARGS: {extra_args}")

    # Step 2: Launch Chrome
    click.echo("2. Launching headless Chrome...", nl=False)
    t0 = time.perf_counter()
    try:
        _ = nokap.webshot.__module__  # Force module load
        from nokap._api import _get_renderer

        browser = _get_renderer().browser
    except Exception as e:
        click.echo(" FAIL")
        click.echo(f"   {e}")
        if not is_headless_shell(chrome_path) and "install-chrome" not in str(e):
            click.echo(
                "   If full Chrome can't start here, try chrome-headless-shell: "
                "run 'nokap install-chrome'."
            )
        sys.exit(1)
    elapsed = (time.perf_counter() - t0) * 1000
    click.echo(f" OK ({elapsed:.0f}ms)")
    if browser.transport == "pipe":
        click.echo("   Transport: pipe")
    else:
        click.echo(f"   WebSocket: {browser.ws_url}")

    # Step 3: Test a capture
    import tempfile

    click.echo("3. Test capture (HTML → PNG)...", nl=False)
    t0 = time.perf_counter()
    try:
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as f:
            out_path = Path(f.name)
        nokap.from_html(
            "<html><body><h1>nokap doctor test</h1></body></html>",
            out_path,
            delay=0,
        )
        size = out_path.stat().st_size
        out_path.unlink()
    except Exception as e:
        click.echo(" FAIL")
        click.echo(f"   {e}")
        sys.exit(1)
    finally:
        nokap.close()
    elapsed = (time.perf_counter() - t0) * 1000
    click.echo(f" OK ({elapsed:.0f}ms, {size / 1024:.1f} KB)")

    # Step 4: Test element-bounded PDF
    click.echo("4. Test capture (HTML → element PDF)...", nl=False)
    t0 = time.perf_counter()
    try:
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as f:
            out_path = Path(f.name)
        nokap.from_html(
            "<html><body><table><tr><td>A</td><td>B</td></tr></table></body></html>",
            out_path,
            selector="table",
            delay=0,
        )
        size = out_path.stat().st_size
        out_path.unlink()
    except Exception as e:
        click.echo(" FAIL")
        click.echo(f"   {e}")
        sys.exit(1)
    finally:
        nokap.close()
    elapsed = (time.perf_counter() - t0) * 1000
    click.echo(f" OK ({elapsed:.0f}ms, {size / 1024:.1f} KB)")

    click.echo("")
    click.echo("All checks passed.")


# Every `webshot()` option is a job key; HTML jobs also take `from_html()`'s
_JOB_OPTIONS = frozenset(inspect.signature(nokap.webshot).parameters) - {
    "url",
    "file",
    "renderer",
}
_HTML_JOB_OPTIONS = _JOB_OPTIONS | {"encoding"}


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
@click.pass_context
def batch(ctx: click.Context, manifest: str, output_dir: str, **options: Any) -> None:
    """Capture multiple URLs/files from a JSON manifest.

    `MANIFEST` is a path to a JSON file containing an array of capture jobs.
    Each job object requires a 'file' key (output filename) and either a
    'url' or 'html' key (source). All other keys are `webshot()` keywords
    ('encoding' too, for HTML jobs) and override the command-line options,
    which apply to every job. A job with an unknown key fails and lists the
    valid ones. Give 'cliprect' as a list of four numbers, and 'margins' or
    'expand' as one number or a list of four.

    Chrome is launched once and reused across all jobs, making batch
    processing significantly faster than individual 'nokap webshot' calls.
    Jobs that fail are reported individually without stopping the batch.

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
    """
    import json

    defaults = _given(ctx, options)
    manifest_path = Path(manifest)
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    try:
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as e:
        click.echo(f"Error reading manifest: {e}", err=True)
        sys.exit(1)

    if not isinstance(raw, list):
        click.echo("Error: Manifest must be a JSON array of objects.", err=True)
        sys.exit(1)

    jobs = cast(list[dict[str, object]], raw)
    total = len(jobs)
    failed = 0

    with _warnings() as warnings:
        for i, job in enumerate(jobs, 1):
            # Determine output file
            file_name = job.get("file")
            if not file_name or not isinstance(file_name, str):
                click.echo(
                    f"  [{i}/{total}] Skipping entry without 'file' key", err=True
                )
                failed += 1
                continue

            out_file = out_dir / file_name

            # Determine source
            url = job.get("url")
            html = job.get("html")

            if not url and not html:
                click.echo(
                    f"  [{i}/{total}] Skipping entry without 'url' or 'html' key",
                    err=True,
                )
                failed += 1
                continue

            job_options = {
                k: v for k, v in job.items() if k not in ("url", "html", "file")
            }
            valid = _HTML_JOB_OPTIONS if html else _JOB_OPTIONS
            unknown = sorted(set(job_options) - valid)
            if unknown:
                click.echo(
                    f"  [{i}/{total}] Skipping entry with unknown keys: "
                    f"{', '.join(unknown)}. Valid keys: url, html, file, "
                    f"{', '.join(sorted(valid))}",
                    err=True,
                )
                failed += 1
                continue

            # Job keys override the command-line options. JSON has lists, not tuples.
            kwargs: dict[str, Any] = dict(defaults)
            for key, value in job_options.items():
                kwargs[key] = tuple(value) if isinstance(value, list) else value  # type: ignore[arg-type]
            if "cliprect" in job_options and "selector" not in job_options:
                kwargs.pop("selector", None)

            label = url or "(html string)"
            click.echo(f"  [{i}/{total}] {label} → {out_file} ...", nl=False)

            try:
                if html:
                    nokap.from_html(str(html), str(out_file), **kwargs)
                else:
                    nokap.webshot(str(url), str(out_file), **kwargs)
                click.echo(" OK")
                warnings.echo(indent="       ")
            except Exception as e:
                click.echo(" FAIL")
                click.echo(textwrap.indent(str(e), "       "), err=True)
                warnings.echo(indent="       ", error=e)
                failed += 1

    nokap.close()

    click.echo("")
    if failed:
        click.echo(f"Done: {total - failed}/{total} succeeded, {failed} failed.")
        sys.exit(1)
    else:
        click.echo(f"Done: {total}/{total} succeeded.")
