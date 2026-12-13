"""What a capture may load: the checks behind block_network, allow_urls and
the MCP server's limits."""

from __future__ import annotations

import socket
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from nokap import _policy
from nokap._policy import Policy, is_metadata_host

NETWORK = "the network is blocked"
UNMATCHED = "it doesn't match the allowed URLs"
METADATA = "it's a cloud metadata or link-local address"

# Names and the addresses they resolve to, in place of DNS
NAMES = {
    "example.com": "93.184.215.14",
    "rebound.example": "169.254.169.254",
    "mapped.example": "::ffff:169.254.169.254",
}


@pytest.fixture(autouse=True)
def dns(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """Resolve the names in `NAMES` (and no others), and record the lookups."""
    looked_up: list[str] = []

    def getaddrinfo(name: str, *_: Any) -> list[Any]:
        looked_up.append(name)
        if name not in NAMES:
            raise socket.gaierror(socket.EAI_NONAME, "not known")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (NAMES[name], 0))]

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    _policy._resolved.clear()
    yield looked_up
    _policy._resolved.clear()


class TestMetadata:
    @pytest.mark.parametrize(
        "host",
        [
            "169.254.169.254",
            "169.254.170.2",
            "[fe80::1]",
            "fd00:ec2::254",
            "100.100.100.200",
            "metadata.google.internal",
            "METADATA.Google.Internal.",
            "metadata.goog",
            # IPv4 in IPv6: mapped, 6to4 and NAT64
            "::ffff:169.254.169.254",
            "[::ffff:a9fe:a9fe]",
            "2002:a9fe:a9fe::1",
            "64:ff9b::a9fe:a9fe",
            # Names that resolve to them
            "rebound.example",
            "mapped.example",
        ],
    )
    def test_blocked(self, host: str) -> None:
        assert is_metadata_host(host)

    @pytest.mark.parametrize(
        "host",
        ["", "example.com", "127.0.0.1", "10.0.0.1", "::1", "unknown.invalid"],
    )
    def test_not_blocked(self, host: str) -> None:
        assert not is_metadata_host(host)

    def test_lookups_are_remembered(self, dns: list[str]) -> None:
        for _ in range(3):
            assert is_metadata_host("rebound.example")
        assert dns == ["rebound.example"]

    def test_in_a_url(self) -> None:
        policy = Policy(block_metadata=True)
        for url in (
            "http://169.254.169.254/latest/meta-data/",
            "https://[::ffff:169.254.169.254]:8443/",
            "ws://rebound.example/socket",
            "http://metadata.google.internal/computeMetadata/v1/",
        ):
            assert policy.check(url) == METADATA, url
        assert policy.check("https://example.com/") is None

    def test_even_for_the_page_asked_for(self) -> None:
        url = "http://169.254.169.254/"
        assert Policy(block_metadata=True).check(url, url) == METADATA

    def test_only_when_asked(self) -> None:
        assert Policy().check("http://169.254.169.254/") is None


class TestBlockNetwork:
    policy = Policy(block_network=True)

    @pytest.mark.parametrize(
        "url",
        [
            "https://example.com/a.png",
            "http://127.0.0.1:8000/",
            "ws://localhost/",
            "file:///etc/passwd",
        ],
    )
    def test_blocks(self, url: str) -> None:
        assert self.policy.check(url) == NETWORK

    @pytest.mark.parametrize(
        "url",
        ["data:image/png;base64,AAAA", "blob:https://example.com/1234", "about:blank"],
    )
    def test_allows_what_doesnt_leave_the_page(self, url: str) -> None:
        assert self.policy.check(url) is None

    def test_allows_the_page_asked_for(self) -> None:
        url = "https://example.com/report.html"
        assert self.policy.check(url, url) is None
        # But not another page it leads to
        assert self.policy.check("https://example.com/other.html", url) == NETWORK

    def test_offline_only_without_allow_urls(self) -> None:
        assert self.policy.offline
        assert not Policy(block_network=True, allow_urls=("x",)).offline
        assert not Policy(block_metadata=True).offline


class TestAllowUrls:
    @pytest.mark.parametrize(
        ("pattern", "url"),
        [
            ("example.com", "https://example.com/a.png"),
            ("Example.COM", "https://example.com/"),
            ("*.example.com", "https://cdn.example.com/a.js"),
            ("127.0.0.1:*", "http://127.0.0.1:8000/"),
            ("127.0.0.1:8000", "http://127.0.0.1:8000/x"),
            ("localhost:443", "https://localhost/"),
            ("localhost:80", "http://localhost/"),
            ("https://cdn.example.com/lib/*", "https://cdn.example.com/lib/a.js"),
        ],
    )
    def test_matches(self, pattern: str, url: str) -> None:
        assert Policy(allow_urls=(pattern,)).check(url) is None

    @pytest.mark.parametrize(
        ("pattern", "url"),
        [
            ("example.com", "https://cdn.example.com/"),
            ("example.com", "https://example.com.evil.test/"),
            ("*.example.com", "https://example.com/"),
            ("127.0.0.1:8000", "http://127.0.0.1:9000/"),
            ("localhost:443", "http://localhost/"),
            ("https://cdn.example.com/lib/*", "http://cdn.example.com/lib/a.js"),
            ("https://cdn.example.com/lib/*", "https://cdn.example.com/other/a.js"),
        ],
    )
    def test_doesnt_match(self, pattern: str, url: str) -> None:
        assert Policy(allow_urls=(pattern,)).check(url) == UNMATCHED

    def test_everything_else_is_blocked(self) -> None:
        # Without block_network, too
        policy = Policy(allow_urls=())
        assert policy.check("https://example.com/") == UNMATCHED
        assert policy.check("data:text/plain,x") is None
        assert policy.check("https://example.com/", "https://example.com/") is None

    def test_one_pattern_as_a_string(self) -> None:
        assert Policy.of(allow_urls="example.com").allow_urls == ("example.com",)

    def test_patterns_must_be_strings(self) -> None:
        with pytest.raises(ValueError, match="must be a list of glob patterns"):
            Policy.of(allow_urls=[1])  # type: ignore[list-item]


class TestFiles:
    @pytest.fixture
    def root(self, tmp_path: Path) -> Path:
        root = tmp_path / "root"
        (root / "sub").mkdir(parents=True)
        (root / "sub" / "page.html").write_text("<p>x</p>")
        (tmp_path / "secret.html").write_text("secret")
        return root

    def test_inside(self, root: Path) -> None:
        policy = Policy.of(allow_files=[root])
        assert policy.check((root / "sub" / "page.html").as_uri()) is None
        assert policy.check_path(root / "out.png") is None
        assert policy.check_path(root / "new" / "dir" / "out.png") is None

    def test_outside(self, root: Path, tmp_path: Path) -> None:
        policy = Policy.of(allow_files=[root])
        reason = f"it's outside the directories allowed ({root.resolve()})"
        secret = tmp_path / "secret.html"
        assert policy.check(secret.as_uri()) == reason
        # The page asked for isn't exempt from it
        assert policy.check(secret.as_uri(), secret.as_uri()) == reason
        assert policy.check_path(secret) == reason
        assert policy.check_path(root / ".." / "secret.html") == reason
        assert policy.check((root / "sub" / ".." / ".." / "x").as_uri()) == reason

    def test_a_link_out_is_outside(self, root: Path, tmp_path: Path) -> None:
        try:
            (root / "link").symlink_to(tmp_path, target_is_directory=True)
        except OSError:
            pytest.skip("Can't make symbolic links here")
        policy = Policy.of(allow_files=[root])
        assert policy.check_path(root / "link" / "secret.html") is not None
        assert policy.check((root / "link" / "secret.html").as_uri()) is not None

    def test_another_machine_is_outside(self, root: Path) -> None:
        policy = Policy.of(allow_files=[root])
        assert policy.check("file://server/share/page.html") is not None
        path = root.resolve().as_posix().lstrip("/")
        assert policy.check(f"file://localhost/{path}/a") is None

    def test_any_without_a_limit(self, tmp_path: Path) -> None:
        assert Policy().check((tmp_path / "x").as_uri()) is None
        assert Policy().check_path(tmp_path / "x") is None

    def test_directories_are_resolved(
        self, root: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(root)
        assert Policy.of(allow_files=["sub"]).allow_files == ((root / "sub").resolve(),)

    def test_block_network_includes_files(self, root: Path) -> None:
        policy = Policy.of(block_network=True, allow_files=[root])
        page = (root / "sub" / "page.html").as_uri()
        assert policy.check(page) == NETWORK
        assert policy.check(page, page) is None


def test_restricts() -> None:
    assert not Policy().restricts
    assert Policy(block_network=True).restricts
    assert Policy(allow_urls=()).restricts
    assert Policy(allow_files=()).restricts
    assert Policy(block_metadata=True).restricts
