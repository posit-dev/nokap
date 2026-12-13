import asyncio
import base64
import json
import os
import struct
import threading
import time
import zlib
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest

pytest.importorskip("mcp")

from mcp.shared.memory import (  # noqa: E402
    create_connected_server_and_client_session,
)
from mcp.types import (  # noqa: E402
    BlobResourceContents,
    EmbeddedResource,
    ImageContent,
    ListRootsResult,
    Root,
    TextContent,
)

import nokap  # noqa: E402
from nokap import mcp  # noqa: E402
from nokap._capture import measure  # noqa: E402
from nokap._errors import ConnectionError_  # noqa: E402
from nokap._policy import Policy  # noqa: E402

PROBLEM = nokap.Diagnostic("console", "warning", "console.warn: x", line=2)
WAIT_OPTIONS = {"wait_for", "wait_until", "wait_js", "timeout"}
CAPTURE_TOOLS = ("screenshot_url", "screenshot_html", "generate_pdf")


def png(width: int, height: int) -> bytes:
    """A blank PNG of this size."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    header = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    rows = (b"\x00" + b"\xff" * width) * height
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )


@pytest.fixture(autouse=True)
def no_server_renderer() -> Iterator[None]:
    mcp._close_renderer()
    yield
    mcp._close_renderer()


@pytest.fixture()
def calls(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[dict[str, Any]]:
    """
    Record the captures the tools make. Each makes a 3000x1000 image (or a
    PDF) and an image to show of 1568x523, without a browser.
    """
    recorded: list[dict[str, Any]] = []
    renderer = Mock()

    def capture(**kwargs: Any) -> tuple[nokap.Capture, nokap.Capture]:
        recorded.append(kwargs)
        pdf = kwargs.get("format") == "pdf"
        data = b"%PDF-1.4 stand-in" if pdf else png(3000, 1000)
        path = tmp_path / ("out.pdf" if pdf else "out.png")
        path.write_bytes(data)
        result = nokap.Capture(
            data=data,
            format="pdf" if pdf else "png",
            width=612 if pdf else 3000,
            height=792 if pdf else 1000,
            path=path,
            diagnostics=(PROBLEM,),
        )
        image = nokap.Capture(data=png(1568, 523), format="png", width=1568, height=523)
        return result, image

    monkeypatch.setattr("nokap._api._capture", capture)
    monkeypatch.setattr(mcp, "_get_renderer", lambda: renderer)
    return recorded


def contents(name: str, arguments: dict[str, Any]) -> list[Any]:
    return list(asyncio.run(mcp.call_tool(name, arguments)))


def call(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    content = contents(name, arguments)[0]
    assert isinstance(content, TextContent)
    return json.loads(content.text)


def test_capture_tools_take_the_wait_options_and_max_size() -> None:
    tools = {tool.name: tool for tool in asyncio.run(mcp.list_tools())}
    for name in CAPTURE_TOOLS:
        properties = tools[name].inputSchema["properties"]
        assert set(properties) >= WAIT_OPTIONS
        assert properties["max_size"]["default"] == 1568


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("screenshot_url", {"url": "https://example.com"}),
        ("screenshot_html", {"html": "<p>x</p>"}),
        ("generate_pdf", {"source": "<p>x</p>"}),
        ("generate_pdf", {"source": "https://example.com"}),
    ],
)
def test_wait_options_and_diagnostics(
    calls: list[dict[str, Any]], tool: str, arguments: dict[str, Any]
) -> None:
    waits = {
        "wait_for": "#c",
        "wait_until": "networkidle",
        "wait_js": "ok",
        "timeout": 5,
    }
    result = call(tool, {**arguments, **waits})
    assert result["status"] == "success"
    assert result["diagnostics"] == [PROBLEM.to_dict()]
    assert {name: calls[0][name] for name in WAIT_OPTIONS} == waits


def test_wait_options_are_optional(calls: list[dict[str, Any]]) -> None:
    call("screenshot_url", {"url": "https://example.com"})
    assert not WAIT_OPTIONS & set(calls[0])


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("screenshot_url", {"url": "https://example.com"}),
        ("screenshot_html", {"html": "<p>x</p>"}),
    ],
)
def test_screenshots_return_the_image(
    calls: list[dict[str, Any]], tool: str, arguments: dict[str, Any]
) -> None:
    text, image = contents(tool, arguments)
    summary = json.loads(text.text)
    assert (summary["width"], summary["height"]) == (3000, 1000)
    assert Path(summary["path"]).name == "out.png"
    assert summary["image"] == {"format": "png", "width": 1568, "height": 523}
    assert "1568x523" in summary["note"] and "3000x1000" in summary["note"]
    assert isinstance(image, ImageContent)
    assert image.mimeType == "image/png"
    assert measure(base64.b64decode(image.data), "png") == (1568, 523)
    assert calls[0]["inline"] == 1568


def test_max_size_is_passed_on(calls: list[dict[str, Any]]) -> None:
    call("screenshot_html", {"html": "<p>x</p>", "max_size": 0})
    call("generate_pdf", {"source": "<p>x</p>", "max_size": 800})
    assert [kwargs["inline"] for kwargs in calls] == [0, 800]


def test_pdf_comes_with_a_preview(calls: list[dict[str, Any]]) -> None:
    text, pdf, preview = contents("generate_pdf", {"source": "<p>x</p>"})
    summary = json.loads(text.text)
    assert summary["mode"] == "full-page"
    assert "preview" in summary["note"]
    assert isinstance(pdf, EmbeddedResource)
    assert isinstance(pdf.resource, BlobResourceContents)
    assert pdf.resource.mimeType == "application/pdf"
    assert base64.b64decode(pdf.resource.blob) == b"%PDF-1.4 stand-in"
    assert str(pdf.resource.uri).startswith("file://")
    assert isinstance(preview, ImageContent) and preview.mimeType == "image/png"


EMULATION = {
    "color_scheme": "dark",
    "reduced_motion": True,
    "media": "print",
    "background": "transparent",
}


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("screenshot_url", {"url": "https://example.com"}),
        ("screenshot_html", {"html": "<p>x</p>"}),
        ("generate_pdf", {"source": "<p>x</p>"}),
    ],
)
def test_emulation_options(
    calls: list[dict[str, Any]], tool: str, arguments: dict[str, Any]
) -> None:
    tools = {tool.name: tool for tool in asyncio.run(mcp.list_tools())}
    assert set(tools[tool].inputSchema["properties"]) >= set(EMULATION)
    call(tool, arguments)
    assert not set(EMULATION) & set(calls[0])
    call(tool, {**arguments, **EMULATION})
    assert {name: calls[1][name] for name in EMULATION} == EMULATION


def test_a_pdf_note_names_its_media(calls: list[dict[str, Any]]) -> None:
    assert "print styles" in call("generate_pdf", {"source": "<p>x</p>"})["note"]
    screen = call("generate_pdf", {"source": "<p>x</p>", "media": "screen"})
    assert "screen styles" in screen["note"]


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("screenshot_html", {"html": "<p>x</p>"}),
        ("generate_pdf", {"source": "<p>x</p>"}),
    ],
)
def test_base_url_for_html(
    calls: list[dict[str, Any]],
    tool: str,
    arguments: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)
    tools = {tool.name: tool for tool in asyncio.run(mcp.list_tools())}
    assert "base_url" in tools[tool].inputSchema["properties"]
    call(tool, arguments)
    call(tool, {**arguments, "base_url": "https://example.com/docs/"})
    call(tool, {**arguments, "base_url": "docs/"})
    # A relative one is in the first directory allowed, here the working one
    assert [kwargs["base_url"] for kwargs in calls] == [
        os.path.join(tmp_path.resolve(), "."),
        "https://example.com/docs/",
        os.path.join(tmp_path.resolve(), "docs/"),
    ]


def test_no_base_url_for_a_pdf_of_a_url(calls: list[dict[str, Any]]) -> None:
    call("generate_pdf", {"source": "https://example.com"})
    assert "base_url" not in calls[0]


def test_failure_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    def capture(**_: Any) -> None:
        raise nokap.SelectorError("#missing")

    monkeypatch.setattr("nokap._api._capture", capture)
    monkeypatch.setattr(mcp, "_get_renderer", Mock)
    (content,) = contents("screenshot_html", {"html": "<p>x</p>"})
    result = json.loads(content.text)
    assert result["status"] == "error" and "#missing" in result["error"]


def test_tools_run_off_the_event_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    threads: list[threading.Thread] = []

    def handler(_: dict[str, Any], __: Policy) -> list[Any]:
        threads.append(threading.current_thread())
        return []

    monkeypatch.setitem(mcp._HANDLERS, "doctor", handler)
    contents("doctor", {})
    assert threads and threads[0] is not threading.main_thread()


def test_lost_connection_replaces_the_renderer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    renderer = Mock()
    monkeypatch.setattr(mcp, "_renderer", renderer)

    def capture(**_: Any) -> None:
        raise ConnectionError_("gone")

    monkeypatch.setattr("nokap._api._capture", capture)
    assert call("screenshot_html", {"html": "<p>x</p>"})["status"] == "error"
    renderer.close.assert_called_once_with()
    assert mcp._renderer is None


# ---------------------------------------------------------------------------
# Limits
# ---------------------------------------------------------------------------


@pytest.fixture
def work(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The server's working directory, with nothing else allowed."""
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    return work.resolve()


@pytest.mark.usefixtures("work")
def test_captures_are_limited(calls: list[dict[str, Any]]) -> None:
    call("screenshot_url", {"url": "https://example.com"})
    policy = calls[0]["policy"]
    assert isinstance(policy, Policy)
    assert policy.allow_files == (Path.cwd().resolve(),)
    assert policy.block_metadata and not policy.block_network
    assert "block_network" not in calls[0]


def test_relative_paths_are_in_the_working_directory(
    calls: list[dict[str, Any]], work: Path
) -> None:
    call("screenshot_url", {"url": "page.html", "file": "shots/a.png"})
    assert calls[0]["url"] == os.path.join(work, "page.html")
    assert calls[0]["file"] == os.path.join(work, "shots/a.png")
    call("screenshot_html", {"html": "<p>x</p>"})
    assert calls[1]["file"] == os.path.join(work, "screenshot.png")


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("screenshot_url", {"url": "https://example.com"}),
        ("screenshot_html", {"html": "<p>x</p>"}),
        ("generate_pdf", {"source": "<p>x</p>"}),
    ],
)
def test_block_network_is_passed_on(
    calls: list[dict[str, Any]], tool: str, arguments: dict[str, Any]
) -> None:
    tools = {tool.name: tool for tool in asyncio.run(mcp.list_tools())}
    assert tools[tool].inputSchema["properties"]["block_network"]["type"] == "boolean"
    call(tool, {**arguments, "block_network": True})
    assert calls[0]["block_network"] is True


@pytest.mark.parametrize(
    "file",
    [
        "{tmp}/elsewhere.png",
        "../elsewhere.png",
        "link/elsewhere.png",
    ],
)
def test_output_outside_the_working_directory_fails(
    calls: list[dict[str, Any]], work: Path, tmp_path: Path, file: str
) -> None:
    if file.startswith("link/"):
        # A link out of it doesn't count as inside
        try:
            (work / "link").symlink_to(tmp_path, target_is_directory=True)
        except OSError:
            pytest.skip("Can't make symbolic links here")
    result = call(
        "screenshot_html", {"html": "<p>x</p>", "file": file.format(tmp=tmp_path)}
    )
    assert result["status"] == "error"
    target = (tmp_path / "elsewhere.png").resolve()
    assert result["error"] == (
        f"Can't write {str(target)!r}: it's outside the directories allowed ({work})."
    )
    assert calls == []


def test_server_flags(
    calls: list[dict[str, Any]],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    shots = tmp_path / "shots"
    settings = mcp._arguments(
        [
            "--allow-files",
            str(shots),
            "--allow-files",
            str(tmp_path / "pages"),
            "--allow-url",
            "*.example.com",
            "--block-network",
        ]
    )
    assert settings.allow_urls == ("*.example.com",)
    assert settings.block_network
    monkeypatch.setattr(mcp, "_settings", settings)
    call("screenshot_html", {"html": "<p>x</p>"})
    policy = calls[0]["policy"]
    assert policy.allow_files == (shots.resolve(), (tmp_path / "pages").resolve())
    assert policy.allow_urls == ("*.example.com",)
    assert policy.block_network and policy.block_metadata
    # The first directory is where relative paths go
    assert calls[0]["file"] == os.path.join(shots.resolve(), "screenshot.png")
    assert mcp._arguments([]) == mcp._Settings()


def test_doctor_reports_the_limits(monkeypatch: pytest.MonkeyPatch, work: Path) -> None:
    monkeypatch.setattr(
        "nokap._browser.find_chrome", Mock(side_effect=nokap.ChromeNotFoundError)
    )
    limits = call("doctor", {})["limits"]
    assert limits == {
        "files": [str(work)],
        "allow_urls": None,
        "block_network": False,
        "block_metadata": True,
    }


# ---------------------------------------------------------------------------
# Through an MCP client, with Chrome
# ---------------------------------------------------------------------------

WIDE = (
    "<body style='margin:0'><div style='width:3000px;height:1000px;"
    "background:linear-gradient(90deg,red,blue)'></div></body>"
)


@pytest.fixture
def chrome() -> None:
    try:
        nokap.find_chrome()
    except nokap.ChromeNotFoundError:
        pytest.skip("Chrome not installed")


def summary_of(result: Any) -> dict[str, Any]:
    assert not result.isError, result
    text = result.content[0]
    assert isinstance(text, TextContent)
    summary = json.loads(text.text)
    assert summary["status"] == "success", summary
    return summary


def server_pid() -> int:
    assert mcp._renderer is not None
    pid = mcp._renderer.browser.pid
    assert pid is not None
    return pid


@pytest.mark.integration
@pytest.mark.usefixtures("chrome")
def test_client_gets_a_model_sized_image(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)

    async def run() -> None:
        async with create_connected_server_and_client_session(mcp.server) as client:
            file = tmp_path / "wide.png"
            result = await client.call_tool(
                "screenshot_html",
                {"html": WIDE, "file": str(file), "selector": "div", "delay": 0},
            )
            summary = summary_of(result)
            image = result.content[1]
            assert isinstance(image, ImageContent) and image.mimeType == "image/png"
            assert measure(base64.b64decode(image.data), "png") == (1568, 523)
            assert summary["image"] == {"format": "png", "width": 1568, "height": 523}
            assert measure(file.read_bytes(), "png") == (3000, 1000)
            assert (summary["width"], summary["height"]) == (3000, 1000)

            pdf = tmp_path / "page.pdf"
            result = await client.call_tool(
                "generate_pdf", {"source": "<h1>Report</h1>", "file": str(pdf)}
            )
            summary_of(result)
            _, resource, preview = result.content
            assert isinstance(resource, EmbeddedResource)
            assert isinstance(resource.resource, BlobResourceContents)
            assert base64.b64decode(resource.resource.blob) == pdf.read_bytes()
            assert isinstance(preview, ImageContent)
            # Letter paper, less half-inch margins, at 96 pixels an inch
            assert measure(base64.b64decode(preview.data), "png") == (720, 960)

    asyncio.run(run())


@pytest.mark.integration
@pytest.mark.usefixtures("chrome")
def test_server_keeps_one_browser_and_replaces_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)

    async def run() -> None:
        async with create_connected_server_and_client_session(mcp.server) as client:

            async def capture(wait_js: str) -> dict[str, Any]:
                return summary_of(
                    await client.call_tool(
                        "screenshot_html",
                        {
                            "html": "<p>x</p>",
                            "file": str(tmp_path / "x.png"),
                            "wait_js": wait_js,
                            "timeout": 5,
                            "delay": 0,
                        },
                    )
                )

            await capture("(localStorage.setItem('k', '1'), true)")
            pid = server_pid()
            # Same browser, but none of the last capture's storage
            await capture("localStorage.getItem('k') === null")
            assert server_pid() == pid

            assert mcp._renderer is not None
            browser = mcp._renderer.browser
            process = browser._process
            assert process is not None
            process.kill()
            process.wait()
            await capture("true")
            assert server_pid() != pid
            renderer = mcp._renderer

        # The server closes its browser when it stops
        assert mcp._renderer is None
        assert renderer is not None and not renderer.browser.is_alive()

    asyncio.run(run())


@pytest.mark.integration
@pytest.mark.usefixtures("chrome")
def test_slow_capture_does_not_hold_up_the_server(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)

    async def run() -> None:
        async with create_connected_server_and_client_session(mcp.server) as client:
            done: list[float] = []

            async def slow() -> None:
                await client.call_tool(
                    "screenshot_html",
                    {
                        "html": "<p>x</p>",
                        "file": str(tmp_path / "slow.png"),
                        "wait_js": "new Promise(r => setTimeout(() => r(true), 3000))",
                        "delay": 0,
                    },
                )
                done.append(time.monotonic())

            task = asyncio.create_task(slow())
            await asyncio.sleep(0.5)
            await client.list_tools()
            listed = time.monotonic()
            await task
            assert listed < done[0]

    asyncio.run(run())


def roots(*directories: Path) -> Any:
    """A client callback that declares `directories` as its roots."""

    async def list_roots(_: Any) -> ListRootsResult:
        return ListRootsResult(
            roots=[Root(uri=directory.as_uri()) for directory in directories]  # type: ignore[arg-type]
        )

    return list_roots


def error_of(result: Any) -> str:
    text = result.content[0]
    assert isinstance(text, TextContent)
    summary = json.loads(text.text)
    assert summary["status"] == "error", summary
    return summary["error"]


@pytest.mark.integration
@pytest.mark.usefixtures("chrome")
def test_files_are_limited_to_the_client_roots(tmp_path: Path) -> None:
    root, outside = tmp_path / "root", tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    (outside / "secret.html").write_text("<h1>secret</h1>")
    (root / "page.html").write_text(
        f'<h1>page</h1><iframe src="{(outside / "secret.html").as_uri()}"></iframe>'
    )

    async def run() -> None:
        async with create_connected_server_and_client_session(
            mcp.server, list_roots_callback=roots(root)
        ) as client:
            # Inside the root, with a relative output path
            summary = summary_of(
                await client.call_tool(
                    "screenshot_url",
                    {"url": "page.html", "file": "page.png", "delay": 0},
                )
            )
            assert Path(summary["path"]) == (root / "page.png").resolve()
            # The frame outside isn't loaded
            (blocked,) = (d for d in summary["diagnostics"] if d["kind"] == "blocked")
            assert blocked["url"] == (outside / "secret.html").resolve().as_uri()
            assert "outside the directories allowed" in blocked["message"]

            # A page outside the root
            error = error_of(
                await client.call_tool(
                    "screenshot_url",
                    {"url": str(outside / "secret.html"), "file": "secret.png"},
                )
            )
            assert error.startswith("Can't load 'file://")
            assert "outside the directories allowed" in error
            assert not (root / "secret.png").exists()

            # An output outside the root
            error = error_of(
                await client.call_tool(
                    "screenshot_html",
                    {"html": "<p>x</p>", "file": str(outside / "x.png")},
                )
            )
            assert error.startswith("Can't write")
            assert not (outside / "x.png").exists()

    asyncio.run(run())


@pytest.mark.integration
@pytest.mark.usefixtures("chrome")
def test_metadata_addresses_are_blocked(tmp_path: Path) -> None:
    async def run() -> None:
        async with create_connected_server_and_client_session(
            mcp.server, list_roots_callback=roots(tmp_path)
        ) as client:
            for url in (
                "http://169.254.169.254/latest/meta-data/",
                "http://metadata.google.internal/computeMetadata/v1/",
                "http://[::ffff:a9fe:a9fe]/",
            ):
                error = error_of(
                    await client.call_tool(
                        "screenshot_url", {"url": url, "file": "meta.png"}
                    )
                )
                assert error.endswith("it's a cloud metadata or link-local address.")
            assert not (tmp_path / "meta.png").exists()

            # Nor can a page reach them
            html = '<img src="http://169.254.169.254/latest/meta-data/x.png">'
            summary = summary_of(
                await client.call_tool(
                    "screenshot_html", {"html": html, "file": "page.png", "delay": 0}
                )
            )
            assert [d["kind"] for d in summary["diagnostics"]][:1] == ["blocked"]

    asyncio.run(run())
