"""Unit tests for meshcore.hub.HubServer with one token and plain clients.

- the default frame budget
- constructor validation (non-empty host and token, valid port and frame sizes)
- server lifecycle (start, stop idempotency, context manager, port conflict OSError)
- handshake authentication (valid Bearer token; missing or wrong token gets HTTP 403)
- verbatim payload forwarding without echo (raw bytes, non-JSON data, text)
- frame size enforcement (offender closed with 1009, bystander unaffected)
- client disconnection on server shutdown (close code 1001)

Until 2026-12-25 these ran against clipsync's HubServer, a subclass (B6).
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from typing import Callable

import pytest
import websockets
from websockets.exceptions import ConnectionClosed

from meshcore import link
from meshcore.link import ws_is_closed, ws_is_open
from meshcore.hub import DEFAULT_MAX_FRAME_BYTES, HubServer

TOKEN = "unit-test-relay-token"
LOOPBACK = "127.0.0.1"
_HEADER_KWARG = "additional_headers" if link._NEW_API else "extra_headers"
_REFUSED = websockets.exceptions.InvalidStatus if link._NEW_API else websockets.exceptions.InvalidStatusCode


def _connect(url: str, headers: dict[str, str] | None = None, **kwargs):
    """websockets.connect with the header keyword of the installed release."""
    if headers is not None:
        kwargs[_HEADER_KWARG] = headers
    return websockets.connect(url, **kwargs)


def _status(exc: Exception) -> int:
    return exc.response.status_code if link._NEW_API else exc.status_code


def _ws_url(port: int) -> str:
    """Format a loopback WebSocket URL for the given port."""
    return f"ws://{LOOPBACK}:{port}/"


def _auth_headers(token: str = TOKEN) -> dict[str, str]:
    """Return standard Bearer authorization headers."""
    return {"Authorization": f"Bearer {token}"}


async def _wait_until(predicate: Callable[[], bool], timeout: float = 2.0) -> bool:
    """Wait asynchronously until predicate returns True or timeout expires."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        await asyncio.sleep(0.005)
    return bool(predicate())


# -- Constant and Constructor Validation ------------------------------------


def test_default_frame_budget_holds_an_8_mib_payload() -> None:
    """meshcore's default budget is 8 MiB of payload in base64, plus slack.

    clipsync raises it for its own nodes (clipsync/imagefit.py).
    """
    assert DEFAULT_MAX_FRAME_BYTES == 4 * ((8 * 1024 * 1024 + 2) // 3) + 8192


def test_constructor_defaults_and_validation() -> None:
    """HubServer validates host, token, port, and size parameters on init."""
    # Valid defaults
    server = HubServer(token=TOKEN)
    assert server.host == LOOPBACK
    assert server.port == 0
    assert server.running is False
    assert server._max_frame_bytes == DEFAULT_MAX_FRAME_BYTES

    with pytest.raises(ValueError, match="host must be a non-empty string"):
        HubServer(token=TOKEN, host="")

    # Token must be a non-empty string
    with pytest.raises(ValueError, match="token must be a non-empty string"):
        HubServer(token="")
    with pytest.raises(ValueError, match="token must be a non-empty string"):
        HubServer(token=None)  # type: ignore[arg-type]

    # Port range validation
    with pytest.raises(ValueError, match="port must be an int"):
        HubServer(token=TOKEN, port=-1)
    with pytest.raises(ValueError, match="port must be an int"):
        HubServer(token=TOKEN, port=65536)

    # Frame size limit validation
    with pytest.raises(ValueError, match="max_frame_bytes must be a positive int"):
        HubServer(token=TOKEN, max_frame_bytes=0)
    with pytest.raises(ValueError, match="max_frame_bytes must be a positive int"):
        HubServer(token=TOKEN, max_frame_bytes=-1)


# -- Lifecycle & Port Binding -----------------------------------------------


def test_lifecycle_start_stop_idempotent() -> None:
    """Server starts in background thread, binds a port, and stop is idempotent."""
    server = HubServer(token=TOKEN, port=0)
    assert server.running is False
    assert server.port == 0

    server.start()
    try:
        assert server.running is True
        assert server.port > 0
        bound_port = server.port

        # Calling start() while already running is a no-op
        server.start()
        assert server.running is True
        assert server.port == bound_port
    finally:
        server.stop()

    assert server.running is False

    # Second stop() is a safe no-op
    server.stop()
    assert server.running is False


def test_context_manager() -> None:
    """HubServer context manager starts on enter and stops on exit."""
    server = HubServer(token=TOKEN, port=0)
    assert server.running is False
    with server as s:
        assert s is server
        assert server.running is True
        assert server.port > 0
    assert server.running is False


def test_port_conflict_raises_oserror() -> None:
    """Starting a second server on an already-bound port raises OSError."""
    with HubServer(token=TOKEN, port=0) as server1:
        bound_port = server1.port
        server2 = HubServer(token=TOKEN, port=bound_port)
        with pytest.raises(OSError):
            server2.start()
        assert server2.running is False
        server2.stop()


# -- Handshake Authentication ----------------------------------------------


def test_handshake_auth_valid_token() -> None:
    """A client presenting the valid Bearer token connects and registers."""
    with HubServer(token=TOKEN) as server:
        async def _test() -> None:
            url = _ws_url(server.port)
            async with _connect(url, _auth_headers()) as ws:
                assert ws_is_open(ws)
                assert await _wait_until(lambda: len(server._clients) == 1)

        asyncio.run(_test())


def test_handshake_auth_missing_token_refused() -> None:
    """A connection without Authorization header is rejected during handshake (403)."""
    with HubServer(token=TOKEN) as server:
        async def _test() -> None:
            url = _ws_url(server.port)
            with pytest.raises(_REFUSED) as exc_info:
                async with _connect(url):
                    pass
            assert _status(exc_info.value) == 403
            assert len(server._clients) == 0

        asyncio.run(_test())


def test_handshake_auth_wrong_token_refused() -> None:
    """A connection with an incorrect token is rejected during handshake (403)."""
    with HubServer(token=TOKEN) as server:
        async def _test() -> None:
            url = _ws_url(server.port)
            bad_headers = [
                {"Authorization": "Bearer wrong-token"},
                {"Authorization": "Basic dXNlcjpwYXNz"},
                {"Authorization": TOKEN},
            ]
            for headers in bad_headers:
                with pytest.raises(_REFUSED) as exc_info:
                    async with _connect(url, headers):
                        pass
                assert _status(exc_info.value) == 403
                assert len(server._clients) == 0

        asyncio.run(_test())


# -- Message Forwarding & Echo Prevention -----------------------------------


def test_forwarding_verbatim_and_no_echo() -> None:
    """Server forwards raw bytes and text verbatim to peers without echoing to sender."""
    with HubServer(token=TOKEN) as server:
        async def _test() -> None:
            url = _ws_url(server.port)
            headers = _auth_headers()
            async with _connect(url, headers) as ws_a:
                async with _connect(url, headers) as ws_b:
                    assert await _wait_until(lambda: len(server._clients) == 2)

                    # Non-JSON byte frame with nulls and high bytes
                    binary_payload = bytes(range(256)) + b"\x00\xff\r\n{'not': 'json'}"
                    await ws_a.send(binary_payload)

                    # B receives payload verbatim
                    received_b = await asyncio.wait_for(ws_b.recv(), timeout=2.0)
                    assert received_b == binary_payload
                    assert isinstance(received_b, bytes)

                    # Echo check: A does not receive its own binary_payload.
                    # Send a distinct reply from B; A's first message is B's reply.
                    reply_payload = b"verbatim-reply-from-b"
                    await ws_b.send(reply_payload)
                    received_a = await asyncio.wait_for(ws_a.recv(), timeout=2.0)
                    assert received_a == reply_payload

                    # Text payload forwarding
                    text_payload = "plain text message without formatting"
                    await ws_a.send(text_payload)
                    received_text = await asyncio.wait_for(ws_b.recv(), timeout=2.0)
                    assert received_text == text_payload
                    assert isinstance(received_text, str)

        asyncio.run(_test())


# -- Size Limit Enforcement -------------------------------------------------


def test_oversize_frame_closes_offender_with_1009() -> None:
    """Oversize frame closes offender with code 1009; bystander receives nothing."""
    limit = 256
    with HubServer(token=TOKEN, max_frame_bytes=limit) as server:
        async def _test() -> None:
            url = _ws_url(server.port)
            headers = _auth_headers()

            async with _connect(url, headers, max_size=None) as ws_bystander:
                async with _connect(url, headers, max_size=None) as ws_offender:
                    assert await _wait_until(lambda: len(server._clients) == 2)

                    oversize_data = b"M" * (limit + 64)
                    try:
                        await ws_offender.send(oversize_data)
                        with pytest.raises(ConnectionClosed) as exc_info:
                            await asyncio.wait_for(ws_offender.recv(), timeout=2.0)
                        assert exc_info.value.code == 1009
                    except ConnectionClosed as exc:
                        assert exc.code == 1009

                    # Offender is closed with 1009
                    await asyncio.wait_for(ws_offender.wait_closed(), timeout=2.0)
                    assert ws_is_closed(ws_offender)
                    assert ws_offender.close_code == 1009

                # Bystander was not dropped and received nothing from the offender
                assert ws_is_open(ws_bystander)
                assert ws_bystander.close_code is None

                # Server remains operational; legal frame forwards successfully
                async with _connect(url, headers, max_size=None) as ws_legal:
                    assert await _wait_until(lambda: len(server._clients) == 2)

                    legal_data = b"legal frame within 256 bytes"
                    assert len(legal_data) <= limit
                    await ws_legal.send(legal_data)

                    received = await asyncio.wait_for(ws_bystander.recv(), timeout=2.0)
                    assert received == legal_data

        asyncio.run(_test())


# -- Shutdown Behavior ------------------------------------------------------


def test_stop_drops_connected_clients() -> None:
    """HubServer.stop() closes all active client connections with code 1001."""
    server = HubServer(token=TOKEN)
    server.start()
    try:
        async def _test() -> None:
            url = _ws_url(server.port)
            ws = await _connect(url, _auth_headers())
            try:
                assert ws_is_open(ws)
                assert await _wait_until(lambda: len(server._clients) == 1)

                # Stop server in a worker thread so client event loop can process close frame
                await asyncio.to_thread(server.stop)

                # Client is closed promptly with 1001 (Server shutdown)
                await asyncio.wait_for(ws.wait_closed(), timeout=2.0)
                assert ws_is_closed(ws)
                assert ws.close_code == 1001
            finally:
                with contextlib.suppress(Exception):
                    await ws.close()

        asyncio.run(_test())
    finally:
        server.stop()
