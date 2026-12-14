from __future__ import annotations

import ipaddress
import socket
import threading
import time
from collections.abc import Sequence
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path
from typing import cast
from urllib.parse import urlsplit
from urllib.request import url2pathname

# Cloud metadata services, and the link-local ranges they live in. Alibaba's
# is the one outside them.
_METADATA_NETWORKS = tuple(
    ipaddress.ip_network(network)
    for network in (
        "169.254.0.0/16",
        "fe80::/10",
        "fd00:ec2::254/128",
        "100.100.100.200/32",
    )
)
_METADATA_NAMES = frozenset({"metadata.google.internal", "metadata.goog"})

# IPv6 addresses that carry an IPv4 one in their last 32 bits (NAT64)
_NAT64 = ipaddress.ip_network("64:ff9b::/96")

# Schemes that never reach the network or the disk
_INERT = ("data", "blob", "about")

# Seconds a host's addresses are remembered for
_DNS_TTL = 30.0
_resolved: dict[str, tuple[float, tuple[str, ...]]] = {}
_resolved_lock = threading.Lock()


@dataclass(frozen=True)
class Policy:
    """
    What a capture may load.

    Attributes
    ----------
    block_network
        Fail every request but those for `data:` and `blob:` URLs, and the
        page itself.
    allow_urls
        Glob patterns for what else may load: a pattern with `://` is matched
        against the whole URL, and any other against the host (or host:port).
        Everything else fails, as with `block_network`.
    allow_files
        Directories (resolved) that `file:` URLs must be inside, or None for
        any.
    block_metadata
        Fail requests for cloud metadata services and link-local addresses.
    """

    block_network: bool = False
    allow_urls: tuple[str, ...] | None = None
    allow_files: tuple[Path, ...] | None = None
    block_metadata: bool = False

    @classmethod
    def of(
        cls,
        *,
        block_network: bool = False,
        allow_urls: str | Sequence[str] | None = None,
        allow_files: Sequence[str | Path] | None = None,
        block_metadata: bool = False,
    ) -> Policy:
        """A policy from options as a caller gives them."""
        if isinstance(allow_urls, str):
            allow_urls = (allow_urls,)
        if allow_urls is not None:
            patterns = cast(Sequence[object], allow_urls)
            if not all(isinstance(pattern, str) for pattern in patterns):
                raise ValueError("'allow_urls' must be a list of glob patterns.")
            allow_urls = tuple(allow_urls)
        files = None
        if allow_files is not None:
            files = tuple(Path(path).expanduser().resolve() for path in allow_files)
        return cls(bool(block_network), allow_urls, files, block_metadata)

    @property
    def restricts(self) -> bool:
        """Whether anything is blocked at all."""
        return (
            self.block_network
            or self.allow_urls is not None
            or self.allow_files is not None
            or self.block_metadata
        )

    @property
    def offline(self) -> bool:
        """Whether no network request may be made, besides the page's own."""
        return self.block_network and self.allow_urls is None

    def check(self, url: str, document: str | None = None) -> str | None:
        """
        Why `url` may not be loaded, as a clause such as "the network is
        blocked", or None if it may.

        `document` is the page that was asked for, which only the file and
        metadata limits apply to: it's the caller's choice.
        """
        parts = urlsplit(url)
        scheme = parts.scheme.lower()
        if scheme in _INERT:
            return None
        if scheme == "file":
            if self.allow_files is not None and not self._file_allowed(url):
                return self._outside()
        elif self.block_metadata and is_metadata_host(parts.hostname or ""):
            return "it's a cloud metadata or link-local address"
        if url == document:
            return None
        if self.allow_urls is not None:
            if not any(_matches(pattern, url) for pattern in self.allow_urls):
                return "it doesn't match the allowed URLs"
        elif self.block_network:
            return "the network is blocked"
        return None

    def check_path(self, path: str | Path) -> str | None:
        """Why the local file `path` may not be read or written, or None."""
        if self.allow_files is None:
            return None
        return None if inside(Path(path), self.allow_files) else self._outside()

    def _outside(self) -> str:
        assert self.allow_files is not None
        directories = ", ".join(str(path) for path in self.allow_files)
        return f"it's outside the directories allowed ({directories})"

    def _file_allowed(self, url: str) -> bool:
        assert self.allow_files is not None
        parts = urlsplit(url)
        # A file on another machine (a Windows share) is never inside
        if parts.netloc not in ("", "localhost"):
            return False
        return inside(Path(url2pathname(parts.path)), self.allow_files)


def inside(path: Path, directories: Sequence[Path]) -> bool:
    """Whether `path`, with its links followed, is in one of `directories`."""
    try:
        resolved = path.expanduser().resolve()
    except (OSError, RuntimeError):
        return False
    return any(resolved.is_relative_to(directory) for directory in directories)


def is_metadata_host(host: str) -> bool:
    """
    Whether `host` is a cloud metadata service or a link-local address, by its
    name or the addresses it resolves to.

    Chrome resolves the name again when it connects, so a name whose
    addresses change in between (DNS rebinding) can still get through.
    """
    name = host.lower().strip("[]").rstrip(".")
    if not name:
        return False
    if name in _METADATA_NAMES:
        return True
    return any(_is_metadata_address(address) for address in _addresses(name))


def _is_metadata_address(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        elif ip.sixtofour is not None:
            ip = ip.sixtofour
        elif ip in _NAT64:
            ip = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    return any(ip in network for network in _METADATA_NETWORKS)


def _addresses(name: str) -> tuple[str, ...]:
    """The addresses `name` resolves to (itself, if it's one), or none."""
    try:
        return (str(ipaddress.ip_address(name.split("%", 1)[0])),)
    except ValueError:
        pass
    now = time.monotonic()
    with _resolved_lock:
        known = _resolved.get(name)
    if known is not None and known[0] > now:
        return known[1]
    try:
        found = tuple(str(info[4][0]) for info in socket.getaddrinfo(name, None))
    except (OSError, UnicodeError):
        # Chrome won't find it either
        found = ()
    with _resolved_lock:
        _resolved[name] = (now + _DNS_TTL, found)
    return found


def _matches(pattern: str, url: str) -> bool:
    """Whether `url` matches an `allow_urls` pattern."""
    if "://" in pattern:
        return fnmatchcase(url, pattern)
    parts = urlsplit(url)
    host = parts.hostname or ""
    pattern = pattern.lower()
    if fnmatchcase(host, pattern):
        return True
    try:
        port = parts.port
    except ValueError:
        return False
    if port is None:
        # The scheme's own port, so "localhost:443" matches https://localhost/
        port = {"http": 80, "ws": 80, "https": 443, "wss": 443}.get(parts.scheme)
    return port is not None and fnmatchcase(f"{host}:{port}", pattern)
