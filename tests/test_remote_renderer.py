import logging
import socket
import ssl
import traceback
from unittest.mock import Mock

import pytest
from websockets.datastructures import Headers
from websockets.exceptions import InvalidStatus
from websockets.http11 import Response

import nokap
from nokap._errors import ConnectionError_
from nokap._session import Session


def test_invalid_cdp_url_does_not_reveal_secret() -> None:
    with pytest.raises(ValueError, match="browser-level") as error:
        nokap.Renderer(cdp_url="https://example.invalid/?token=fixture-secret")
    assert "fixture-secret" not in str(error.value)


def test_remote_endpoint_cannot_be_combined_with_local_launch() -> None:
    with pytest.raises(ValueError, match="launch options"):
        nokap.Renderer("/path/to/chrome", cdp_url="wss://example.invalid/")


def test_failed_remote_connection_cleans_up_and_redacts(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    cdp_url = "wss://example.invalid/connect?token=fixture-secret"
    connect = Mock(side_effect=RuntimeError(f"Failed to connect to {cdp_url}"))
    close = Mock()

    def fake_cdp(
        ws_url: str, *, logger: logging.Logger, connect_timeout: float
    ) -> Mock:
        assert ws_url == cdp_url
        assert connect_timeout == 3
        logger.debug("Upgrade %s", ws_url)
        return Mock(connect=connect, close=close)

    monkeypatch.setattr("nokap._api.SyncCDP", fake_cdp)
    with (
        caplog.at_level(logging.DEBUG),
        pytest.raises(ConnectionError_, match="remote browser") as error,
    ):
        nokap.Renderer(cdp_url=cdp_url, timeout=3)
    connect.assert_called_once_with()
    close.assert_called_once_with()
    assert "fixture-secret" not in "".join(traceback.format_exception(error.value))
    assert "fixture-secret" not in caplog.text


def test_page_endpoint_is_rejected_with_guidance() -> None:
    with pytest.raises(ValueError, match="/json/version"):
        nokap.Renderer(cdp_url="ws://127.0.0.1:9222/devtools/page/ABC123")


@pytest.mark.parametrize(
    ("raised", "reason"),
    [
        (
            InvalidStatus(Response(403, "Forbidden", Headers())),
            "the server answered HTTP 403",
        ),
        (TimeoutError(), "no answer within 3s"),
        (ConnectionRefusedError(), "the connection was refused"),
        (socket.gaierror(), "the host wasn't found"),
        (ssl.SSLError(), "the TLS handshake failed"),
        (OSError("fixture-secret"), "OSError"),
    ],
)
def test_failed_connection_says_why_and_where(
    monkeypatch: pytest.MonkeyPatch, raised: Exception, reason: str
) -> None:
    def fake_cdp(ws_url: str, **_: object) -> Mock:
        return Mock(connect=Mock(side_effect=raised))

    monkeypatch.setattr("nokap._api.SyncCDP", fake_cdp)
    with pytest.raises(ConnectionError_) as error:
        nokap.Renderer(
            cdp_url="wss://user:fixture-secret@example.invalid:9/x?token=fixture-secret",
            timeout=3,
        )
    assert str(error.value) == (
        f"Could not connect to the remote browser at example.invalid:9: {reason}"
    )


def test_partial_session_creation_disposes_remote_context() -> None:
    cdp = Mock()
    cdp.send.side_effect = [
        {"browserContextId": "capture-context"},
        RuntimeError("create target failed"),
        {},
    ]
    with pytest.raises(RuntimeError, match="create target failed"):
        Session(cdp, isolated=True)
    cdp.send.assert_called_with(
        "Target.disposeBrowserContext", {"browserContextId": "capture-context"}
    )
