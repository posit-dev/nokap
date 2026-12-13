import asyncio
import base64
import json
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
    TextContent,
)

import nokap  # noqa: E402
from nokap import mcp  # noqa: E402
from nokap._capture import measure  # noqa: E402
from nokap._errors import ConnectionError_  # noqa: E402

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
    calls: list[dict[str, Any]], tool: str, arguments: dict[str, Any]
) -> None:
    tools = {tool.name: tool for tool in asyncio.run(mcp.list_tools())}
    assert "base_url" in tools[tool].inputSchema["properties"]
    call(tool, arguments)
    call(tool, {**arguments, "base_url": "https://example.com/docs/"})
    assert [kwargs["base_url"] for kwargs in calls] == [
        ".",
        "https://example.com/docs/",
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

    def handler(_: dict[str, Any]) -> list[Any]:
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
def test_client_gets_a_model_sized_image(tmp_path: Path) -> None:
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
def test_server_keeps_one_browser_and_replaces_it(tmp_path: Path) -> None:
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
def test_slow_capture_does_not_hold_up_the_server(tmp_path: Path) -> None:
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
