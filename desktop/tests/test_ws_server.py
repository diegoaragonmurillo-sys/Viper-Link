"""Integration tests for WebSocketStreamServer using real local sockets."""

from __future__ import annotations

import asyncio
from http import HTTPStatus

import pytest
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidStatus

from viperlink.capture.base import (
    MonitorInfo,
    RawFrame,
    ScreenCapturer,
    ScreenRecordingPermissionError,
)
from viperlink.config import STREAM_PATH, TOKEN_HEADER
from viperlink.encoding.jpeg_encoder import JpegFrameEncoder
from viperlink.protocol import (
    CODEC_JPEG,
    CloseCode,
    build_hello,
    build_ping,
    build_set_quality,
    decode_json_message,
    encode_json_message,
    unpack_frame,
)
from viperlink.transport.ws_server import LatestFrameSlot, WebSocketStreamServer


class FakeScreenCapturer(ScreenCapturer):
    """Deterministic in-memory capturer for fast server tests."""

    def __init__(
        self,
        width: int = 1280,
        height: int = 720,
        fail_with_permission: bool = False,
    ) -> None:
        self._width = width
        self._height = height
        self._fail_with_permission = fail_with_permission
        self._data = bytes((20, 200, 120)) * (width * height)
        self._ts = 1000

    def list_monitors(self) -> list[MonitorInfo]:
        return [MonitorInfo(1, "Fake Display", self._width, self._height, 0, 0)]

    def check_permissions(self) -> None:
        if self._fail_with_permission:
            raise ScreenRecordingPermissionError()

    def capture(self, monitor_index: int = 1) -> RawFrame:
        self.check_permissions()
        self._ts += 50
        return RawFrame(
            data=self._data,
            width=self._width,
            height=self._height,
            logical_width=self._width,
            logical_height=self._height,
            scale_factor=1.0,
            capture_ts_ms=self._ts,
            pixel_format="RGB",
        )

    def close(self) -> None:
        pass


def _ws_url(server: WebSocketStreamServer) -> str:
    return f"ws://127.0.0.1:{server.actual_port}{STREAM_PATH}"


def test_latest_frame_slot_drops_older_frames() -> None:
    async def scenario() -> None:
        slot = LatestFrameSlot()
        assert slot.put(b"frame-1") is False
        assert slot.put(b"frame-2") is True
        assert slot.put(b"frame-3") is True
        assert await slot.get() == b"frame-3"

    asyncio.run(scenario())


def test_rejects_missing_and_invalid_token() -> None:
    async def scenario() -> None:
        server = WebSocketStreamServer(
            capturer=FakeScreenCapturer(320, 180),
            encoder=JpegFrameEncoder(),
            host="127.0.0.1",
            port=0,
            token="secret-session-token",
        )
        await server.start()
        try:
            with pytest.raises(InvalidStatus) as exc_missing:
                async with connect(_ws_url(server), compression=None):
                    pass
            assert exc_missing.value.response.status_code == HTTPStatus.UNAUTHORIZED

            with pytest.raises(InvalidStatus) as exc_bad:
                async with connect(
                    _ws_url(server),
                    additional_headers={TOKEN_HEADER: "wrong-token"},
                    compression=None,
                ):
                    pass
            assert exc_bad.value.response.status_code == HTTPStatus.UNAUTHORIZED
        finally:
            await server.stop()

    asyncio.run(scenario())


def test_rejects_second_client_and_allows_reconnect() -> None:
    async def scenario() -> None:
        server = WebSocketStreamServer(
            capturer=FakeScreenCapturer(320, 180),
            encoder=JpegFrameEncoder(),
            host="127.0.0.1",
            port=0,
            token="tok-single",
        )
        await server.start()
        headers = {TOKEN_HEADER: "tok-single"}
        try:
            async with connect(
                _ws_url(server), additional_headers=headers, compression=None
            ) as ws1:
                await ws1.send(encode_json_message(build_hello(quality="low")))
                welcome = decode_json_message(str(await asyncio.wait_for(ws1.recv(), 2)))
                assert welcome["type"] == "welcome"

                with pytest.raises(InvalidStatus) as exc_busy:
                    async with connect(
                        _ws_url(server), additional_headers=headers, compression=None
                    ):
                        pass
                assert exc_busy.value.response.status_code == HTTPStatus.CONFLICT

            # Wait briefly for disconnect cleanup.
            await asyncio.sleep(0.1)

            async with connect(
                _ws_url(server), additional_headers=headers, compression=None
            ) as ws2:
                await ws2.send(encode_json_message(build_hello(quality="low")))
                welcome2 = decode_json_message(str(await asyncio.wait_for(ws2.recv(), 2)))
                assert welcome2["type"] == "welcome"
        finally:
            await server.stop()

    asyncio.run(scenario())


def test_rejects_incompatible_protocol_version() -> None:
    async def scenario() -> None:
        server = WebSocketStreamServer(
            capturer=FakeScreenCapturer(320, 180),
            encoder=JpegFrameEncoder(),
            host="127.0.0.1",
            port=0,
            token="tok-ver",
        )
        await server.start()
        try:
            async with connect(
                _ws_url(server),
                additional_headers={TOKEN_HEADER: "tok-ver"},
                compression=None,
            ) as ws:
                await ws.send(encode_json_message(build_hello(version=99)))
                raw = await asyncio.wait_for(ws.recv(), 2)
                err = decode_json_message(str(raw))
                assert err["type"] == "error"
                assert err["code"] == "UNSUPPORTED_VERSION"
                with pytest.raises(ConnectionClosed) as closed:
                    await asyncio.wait_for(ws.recv(), 2)
                assert closed.value.rcvd is not None
                assert closed.value.rcvd.code == CloseCode.UNSUPPORTED_VERSION
        finally:
            await server.stop()

    asyncio.run(scenario())


def test_streaming_ping_pong_and_live_quality_switch() -> None:
    async def scenario() -> None:
        server = WebSocketStreamServer(
            capturer=FakeScreenCapturer(1280, 720),
            encoder=JpegFrameEncoder(),
            host="127.0.0.1",
            port=0,
            token="tok-stream",
        )
        await server.start()
        try:
            async with connect(
                _ws_url(server),
                additional_headers={TOKEN_HEADER: "tok-stream"},
                compression=None,
            ) as ws:
                await ws.send(
                    encode_json_message(build_hello(quality="medium", device_name="Test"))
                )
                welcome = decode_json_message(str(await asyncio.wait_for(ws.recv(), 2)))
                assert welcome["type"] == "welcome"
                assert welcome["codec"] == "jpeg"
                assert welcome["codec_id"] == CODEC_JPEG
                assert welcome["target_fps"] == 20

                # Wait for first binary frame.
                first_bin = None
                for _ in range(5):
                    msg = await asyncio.wait_for(ws.recv(), 2)
                    if isinstance(msg, bytes):
                        first_bin = msg
                        break
                assert first_bin is not None
                pkt = unpack_frame(first_bin)
                assert pkt.header.codec_id == CODEC_JPEG
                assert (pkt.header.width, pkt.header.height) == (1280, 720)
                assert pkt.header.seq == 1

                # Verify ping/pong echo.
                await ws.send(encode_json_message(build_ping(555123)))
                pong = None
                for _ in range(10):
                    msg = await asyncio.wait_for(ws.recv(), 2)
                    if isinstance(msg, str):
                        data = decode_json_message(msg)
                        if data["type"] == "pong":
                            pong = data
                            break
                assert pong is not None
                assert pong["client_ts_ms"] == 555123
                assert isinstance(pong["server_ts_ms"], int)

                # Switch quality to low and wait for a downscaled frame.
                await ws.send(encode_json_message(build_set_quality("low")))
                low_pkt = None
                for _ in range(15):
                    msg = await asyncio.wait_for(ws.recv(), 2)
                    if isinstance(msg, bytes):
                        candidate = unpack_frame(msg)
                        if candidate.header.width <= 854:
                            low_pkt = candidate
                            break
                assert low_pkt is not None
                assert low_pkt.header.width in (853, 854)
                assert low_pkt.header.height == 480
        finally:
            await server.stop()

    asyncio.run(scenario())


def test_propagates_macos_screen_recording_permission_error() -> None:
    async def scenario() -> None:
        server = WebSocketStreamServer(
            capturer=FakeScreenCapturer(320, 180, fail_with_permission=True),
            encoder=JpegFrameEncoder(),
            host="127.0.0.1",
            port=0,
            token="tok-perm",
        )
        await server.start()
        try:
            async with connect(
                _ws_url(server),
                additional_headers={TOKEN_HEADER: "tok-perm"},
                compression=None,
            ) as ws:
                await ws.send(encode_json_message(build_hello(quality="low")))
                welcome = decode_json_message(str(await asyncio.wait_for(ws.recv(), 2)))
                assert welcome["type"] == "welcome"

                err = decode_json_message(str(await asyncio.wait_for(ws.recv(), 2)))
                assert err["type"] == "error"
                assert err["code"] == "SCREEN_RECORDING_PERMISSION"
                assert "Grabación de pantalla" in err["message"]

            status = server.get_status()
            assert status.last_error is not None
            assert "Grabación de pantalla" in status.last_error
        finally:
            await server.stop()

    asyncio.run(scenario())
