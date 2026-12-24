"""Unit and macOS Tkinter smoke tests for QR rendering, controller, and live indicator."""

from __future__ import annotations

import asyncio
import tkinter as tk

from websockets.asyncio.client import connect

from viperlink.capture.base import MonitorInfo, RawFrame, ScreenCapturer
from viperlink.config import STREAM_PATH, TOKEN_HEADER
from viperlink.encoding.jpeg_encoder import JpegFrameEncoder
from viperlink.protocol import (
    build_hello,
    decode_json_message,
    encode_json_message,
    parse_qr_uri,
)
from viperlink.transport.base import StreamStatus
from viperlink.ui.app_window import ViperLinkApp
from viperlink.ui.controller import DesktopServerController
from viperlink.ui.qr_render import generate_qr_pil_image


class FakeScreenCapturer(ScreenCapturer):
    """Lightweight in-memory capturer for UI/controller tests."""

    def __init__(self, width: int = 320, height: int = 180) -> None:
        self._width = width
        self._height = height
        self._data = bytes((0, 229, 255)) * (width * height)
        self._ts = 100

    def list_monitors(self) -> list[MonitorInfo]:
        return [MonitorInfo(1, "Fake Mac Display (1440×900)", 1440, 900, 0, 0)]

    def check_permissions(self) -> None:
        pass

    def capture(self, monitor_index: int = 1) -> RawFrame:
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


def test_generate_qr_pil_image_returns_crisp_square() -> None:
    uri = "viperlink://connect?v=1&ip=192.168.18.10&port=8765&token=test_token_123"
    img = generate_qr_pil_image(uri, size_px=220)
    assert img.mode == "RGB"
    assert img.size == (220, 220)


def test_controller_lifecycle_and_real_client_connection() -> None:
    seen_statuses: list[StreamStatus] = []
    controller = DesktopServerController(
        FakeScreenCapturer(),
        JpegFrameEncoder(),
        on_status_change=seen_statuses.append,
    )
    session = controller.start(
        ip="127.0.0.1",
        port=0,
        quality="medium",
        monitor_index=1,
        bind_host="127.0.0.1",
    )
    try:
        assert controller.is_running is True
        parsed_qr = parse_qr_uri(session.qr_uri)
        assert parsed_qr.port == session.port
        assert parsed_qr.token == session.token

        async def connect_once() -> None:
            url = f"ws://127.0.0.1:{session.port}{STREAM_PATH}"
            async with connect(
                url,
                additional_headers={TOKEN_HEADER: session.token},
                compression=None,
            ) as ws:
                await ws.send(encode_json_message(build_hello(quality="low")))
                welcome = decode_json_message(str(await asyncio.wait_for(ws.recv(), 2)))
                assert welcome["type"] == "welcome"
                status = controller.get_status()
                assert status.client_connected is True
                assert status.quality == "low"

        asyncio.run(connect_once())
    finally:
        controller.stop()

    assert controller.is_running is False
    assert controller.get_status().client_connected is False
    assert any(s.running for s in seen_statuses)


def test_tkinter_app_and_live_indicator_smoke_macos() -> None:
    root = tk.Tk()
    app = ViperLinkApp(
        root,
        capturer=FakeScreenCapturer(),
        encoder=JpegFrameEncoder(),
        default_port=8765,
        default_quality="medium",
    )
    try:
        root.update_idletasks()
        root.update()
        assert app._indicator.is_visible is False

        app.apply_status(
            StreamStatus(
                running=True,
                client_connected=True,
                client_ip="192.168.18.50",
                quality="medium",
                fps_sent=20.0,
                frames_dropped=1,
                last_error=None,
            )
        )
        root.update_idletasks()
        root.update()
        assert app._indicator.is_visible is True
        assert app._indicator._window.state() == "normal"

        app.apply_status(
            StreamStatus(
                running=True,
                client_connected=False,
                client_ip=None,
                quality="medium",
                fps_sent=0.0,
                frames_dropped=0,
                last_error=None,
            )
        )
        root.update_idletasks()
        assert app._indicator.is_visible is False
    finally:
        app.on_close()
