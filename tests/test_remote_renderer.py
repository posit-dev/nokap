import logging
import traceback
from unittest.mock import Mock

import pytest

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
