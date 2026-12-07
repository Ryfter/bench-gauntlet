"""Default-suite network guard.

Offline tests must not open sockets. The failure names the fix: drive the
client with ``httpx.MockTransport`` instead of a real address.
Live tests (``pytest -m live``) are unchanged.
"""
from __future__ import annotations

import socket

import pytest


@pytest.fixture(autouse=True)
def _block_real_network(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    if request.node.get_closest_marker("live"):
        return

    def guarded_connect(self: socket.socket, address: object) -> None:
        raise RuntimeError(
            "Real network I/O is forbidden in non-live tests; use httpx.MockTransport "
            f"(attempted {address!r})"
        )

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
