import json
import threading
from collections.abc import Iterator
from typing import Any

import pytest
from websockets.sync.server import ServerConnection, serve

from nokap._cdp import SyncCDP


@pytest.fixture
def connection() -> Iterator[SyncCDP]:
    """A `SyncCDP` whose server answers each command after three events."""

    def handle(socket: ServerConnection) -> None:
        for raw in socket:
            message = json.loads(raw)
            for session in ("A", "B", None):
                event: dict[str, Any] = {
                    "method": "Test.event",
                    "params": {"from": session or "browser"},
                }
                if session:
                    event["sessionId"] = session
                socket.send(json.dumps(event))
            socket.send(json.dumps({"id": message["id"], "result": {}}))

    with serve(handle, "127.0.0.1", 0) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        cdp = SyncCDP(f"ws://127.0.0.1:{server.socket.getsockname()[1]}", timeout=5)
        cdp.connect()
        try:
            yield cdp
        finally:
            cdp.close()
            server.shutdown()
            thread.join(timeout=5)


def test_session_listeners_get_only_their_session_events(
    connection: SyncCDP,
) -> None:
    a: list[dict[str, Any]] = []
    b: list[dict[str, Any]] = []
    every: list[dict[str, Any]] = []
    connection.on("Test.event", a.append, session_id="A")
    connection.on("Test.event", b.append, session_id="B")
    connection.on("Test.event", every.append)
    connection.send("Test.emit")
    assert a == [{"from": "A"}]
    assert b == [{"from": "B"}]
    assert every == [{"from": "A"}, {"from": "B"}, {"from": "browser"}]

    # Removing needs the same session; the other registrations stay
    connection.off("Test.event", a.append)
    connection.off("Test.event", b.append, session_id="B")
    connection.send("Test.emit")
    assert len(a) == 2 and len(b) == 1 and len(every) == 6


def test_listener_can_remove_itself_during_dispatch(connection: SyncCDP) -> None:
    seen: list[str] = []

    def first(params: dict[str, Any]) -> None:
        seen.append(f"first {params['from']}")
        connection.off("Test.event", first)

    connection.on("Test.event", first)
    connection.on("Test.event", lambda params: seen.append(f"second {params['from']}"))
    connection.send("Test.emit")
    assert seen == ["first A", "second A", "second B", "second browser"]
