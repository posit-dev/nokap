from __future__ import annotations

import base64
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ._diagnostics import Diagnostic
from ._types import CaptureFormat

_EXTENSIONS: dict[str, CaptureFormat] = {
    ".png": "png",
    ".jpg": "jpeg",
    ".jpeg": "jpeg",
    ".webp": "webp",
    ".pdf": "pdf",
}

_MIME_TYPES: dict[CaptureFormat, str] = {
    "png": "image/png",
    "jpeg": "image/jpeg",
    "webp": "image/webp",
    "pdf": "application/pdf",
}


@dataclass(frozen=True)
class Capture:
    """
    The result of `nokap.capture()`: the encoded image or PDF and what it is.

    Attributes
    ----------
    data
        The encoded image or PDF.
    format
        `"png"`, `"jpeg"`, `"webp"` or `"pdf"`.
    width, height
        The size of the output: pixels for images, points for PDFs (the first
        page, for a multi-page PDF).
    url
        The URL that was loaded, or None when the capture came from HTML.
    path
        Where the output was written, or None if it was kept in memory only.
    timing
        Seconds spent in each step: `"launch"` (getting a browser and opening a
        tab), `"navigate"` (loading the page, as far as `wait_until`), `"wait"`
        (`wait_for`, `wait_js`, waiting for fonts and the final frame, then
        `delay`) and `"capture"`.
    diagnostics
        Problems noticed along the way, such as script errors, failed requests
        or a blank image, in the order they happened. Empty if there were none.
    """

    data: bytes = field(repr=False)
    format: CaptureFormat
    width: int
    height: int
    url: str | None = None
    path: Path | None = None
    timing: dict[str, float] = field(default_factory=dict[str, float])
    diagnostics: tuple[Diagnostic, ...] = ()

    @property
    def mime_type(self) -> str:
        """The MIME type of `data`, such as `"image/png"`."""
        return _MIME_TYPES[self.format]

    def save(self, file: str | Path) -> Path:
        """Write `data` to `file`, creating its directory, and return its path."""
        path = Path(file).resolve()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(self.data)
        return path

    def base64(self) -> str:
        """`data` as a base64 string."""
        return base64.b64encode(self.data).decode("ascii")

    def data_url(self) -> str:
        """`data` as a `data:` URL, as accepted by most LLM message formats."""
        return f"data:{self.mime_type};base64,{self.base64()}"

    def to_dict(self, *, data: bool = False) -> dict[str, Any]:
        """
        A JSON-ready description of the capture.

        `data` (as base64) is only included with `data=True`.
        """
        result: dict[str, Any] = {
            "format": self.format,
            "mime_type": self.mime_type,
            "width": self.width,
            "height": self.height,
            "bytes": len(self.data),
            "url": self.url,
            "path": None if self.path is None else str(self.path),
            "timing": dict(self.timing),
            "diagnostics": [d.to_dict() for d in self.diagnostics],
        }
        if data:
            result["data"] = self.base64()
        return result


def resolve_format(file: Path | None, format: str | None) -> CaptureFormat:
    """
    The output format, from `format` or else the extension of `file`.

    An unknown extension means PNG, unless `format` says otherwise. A `format`
    that contradicts a known extension is an error.
    """
    from_file = None if file is None else _EXTENSIONS.get(file.suffix.lower())
    if format is None:
        return from_file or "png"
    name = format.lower()
    if name == "jpg":
        name = "jpeg"
    if name not in _MIME_TYPES:
        raise ValueError(
            f"Unknown format {format!r}; use 'png', 'jpeg', 'webp' or 'pdf'."
        )
    # Narrowed to a CaptureFormat by the check above
    fmt = name
    if from_file is not None and from_file != fmt:
        raise ValueError(
            f"format={format!r} doesn't match the file extension of {file}."
        )
    return fmt


def measure(data: bytes, format: CaptureFormat) -> tuple[int, int]:
    """
    The width and height of encoded output, read from its header.

    Pixels for images; points for the first page of a PDF.
    """
    if format == "png":
        # The IHDR chunk follows the 8-byte signature
        return _u32be(data, 16), _u32be(data, 20)
    if format == "jpeg":
        return _jpeg_size(data)
    if format == "webp":
        return _webp_size(data)
    box = re.search(rb"/MediaBox\s*\[\s*([-\d.\s]+)\]", data)
    if box is None:
        raise ValueError("PDF has no page size (/MediaBox)")
    x0, y0, x1, y1 = (float(v) for v in box.group(1).split())
    return round(x1 - x0), round(y1 - y0)


def _u32be(data: bytes, at: int) -> int:
    return int.from_bytes(data[at : at + 4], "big")


def _jpeg_size(data: bytes) -> tuple[int, int]:
    # Walk the segments to the first start-of-frame marker
    at = 2
    while at + 9 <= len(data):
        if data[at] != 0xFF:
            at += 1
            continue
        marker = data[at + 1]
        if marker in (0xFF, 0x01) or 0xD0 <= marker <= 0xD9:
            at += 2 if marker != 0xFF else 1
            continue
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            height = int.from_bytes(data[at + 5 : at + 7], "big")
            width = int.from_bytes(data[at + 7 : at + 9], "big")
            return width, height
        at += 2 + int.from_bytes(data[at + 2 : at + 4], "big")
    raise ValueError("JPEG has no frame header")


def _webp_size(data: bytes) -> tuple[int, int]:
    chunk = data[12:16]
    if chunk == b"VP8X":
        width = 1 + int.from_bytes(data[24:27], "little")
        height = 1 + int.from_bytes(data[27:30], "little")
        return width, height
    if chunk == b"VP8L":
        bits = int.from_bytes(data[21:25], "little")
        return 1 + (bits & 0x3FFF), 1 + ((bits >> 14) & 0x3FFF)
    if chunk == b"VP8 ":
        width = int.from_bytes(data[26:28], "little") & 0x3FFF
        height = int.from_bytes(data[28:30], "little") & 0x3FFF
        return width, height
    raise ValueError("WebP has no image header")
