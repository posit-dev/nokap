import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("mcp")

import nokap  # noqa: E402
from nokap import mcp  # noqa: E402

PROBLEM = nokap.Diagnostic("console", "warning", "console.warn: x", line=2)
WAIT_OPTIONS = {"wait_for", "wait_until", "wait_js", "timeout"}


@pytest.fixture()
def calls(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[tuple[Any, ...]]:
    """Record the calls to `nokap.capture()`, which returns a stand-in."""
    recorded: list[tuple[Any, ...]] = []

    def capture(url: Any = None, **kwargs: Any) -> nokap.Capture:
        recorded.append((url, kwargs))
        return nokap.Capture(
            data=b"",
            format="png",
            width=1,
            height=1,
            path=tmp_path / "out.png",
            diagnostics=(PROBLEM,),
        )

    monkeypatch.setattr(nokap, "capture", capture)
    return recorded


def call(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    (content,) = asyncio.run(mcp.call_tool(name, arguments))
    return json.loads(content.text)


def test_capture_tools_take_the_wait_options() -> None:
    tools = {tool.name: tool for tool in asyncio.run(mcp.list_tools())}
    for name in ("screenshot_url", "screenshot_html", "generate_pdf"):
        assert set(tools[name].inputSchema["properties"]) >= WAIT_OPTIONS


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
    calls: list[tuple[Any, ...]], tool: str, arguments: dict[str, Any]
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
    (_, kwargs) = calls[0]
    assert {name: kwargs[name] for name in WAIT_OPTIONS} == waits


def test_wait_options_are_optional(calls: list[tuple[Any, ...]]) -> None:
    call("screenshot_url", {"url": "https://example.com"})
    (_, kwargs) = calls[0]
    assert not WAIT_OPTIONS & set(kwargs)
