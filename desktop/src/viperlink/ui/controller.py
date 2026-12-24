"""Thread-safe controller bridging Tkinter and the asyncio WebSocket server."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
import threading

from viperlink.capture.base import ScreenCapturer
from viperlink.config import (
    DEFAULT_PORT,
    DEFAULT_QUALITY,
    QualityName,
    generate_session_token,
)
from viperlink.encoding.base import FrameEncoder
from viperlink.protocol import build_qr_uri
from viperlink.transport.base import StreamStatus
from viperlink.transport.ws_server import WebSocketStreamServer

StatusListener = Callable[[StreamStatus], None]


@dataclass(frozen=True)
class SessionInfo:
    """Active server session metadata used to render the QR code."""

    ip: str
    port: int
    token: str
    qr_uri: str
    monitor_index: int


class DesktopServerController:
    """Runs WebSocketStreamServer inside a dedicated background asyncio thread."""

    def __init__(
        self,
        capturer: ScreenCapturer,
        encoder: FrameEncoder,
        *,
        on_status_change: StatusListener | None = None,
    ) -> None:
        self._capturer = capturer
        self._encoder = encoder
        self._on_status_change = on_status_change

        self._lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._server: WebSocketStreamServer | None = None
        self._session: SessionInfo | None = None

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._server is not None and self._server.get_status().running

    @property
    def session_info(self) -> SessionInfo | None:
        with self._lock:
            return self._session

    def _run_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        asyncio.set_event_loop(loop)
        loop.run_forever()
        try:
            pending = asyncio.all_tasks(loop)
            for task in pending:
                task.cancel()
            if pending:
                loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
        finally:
            loop.close()

    def _handle_status(self, status: StreamStatus) -> None:
        if self._on_status_change is not None:
            self._on_status_change(status)

    def start(
        self,
        *,
        ip: str,
        port: int = DEFAULT_PORT,
        quality: QualityName = DEFAULT_QUALITY,
        monitor_index: int = 1,
        bind_host: str = "0.0.0.0",
        token: str | None = None,
    ) -> SessionInfo:
        """Start the WebSocket server and return the generated session info."""
        self.stop()

        session_token = token if token is not None else generate_session_token()
        # Validate QR URI parameters up front (if port > 0; port=0 is allowed for tests).
        if port != 0:
            build_qr_uri(ip=ip, port=port, token=session_token)

        loop = asyncio.new_event_loop()
        loop_ready = threading.Event()
        loop.call_soon(loop_ready.set)
        thread = threading.Thread(
            target=self._run_loop,
            args=(loop,),
            name="viperlink-server-loop",
            daemon=True,
        )
        thread.start()
        loop_ready.wait(timeout=2.0)

        server = WebSocketStreamServer(
            capturer=self._capturer,
            encoder=self._encoder,
            host=bind_host,
            port=port,
            token=session_token,
            initial_quality=quality,
            monitor_index=monitor_index,
            on_status_change=self._handle_status,
        )

        try:
            future = asyncio.run_coroutine_threadsafe(server.start(), loop)
            future.result(timeout=5.0)
        except Exception:
            if not loop.is_closed():
                try:
                    stop_future = asyncio.run_coroutine_threadsafe(server.stop(), loop)
                    stop_future.result(timeout=2.0)
                except Exception:
                    pass
                loop.call_soon_threadsafe(loop.stop)
            thread.join(timeout=2.0)
            with self._lock:
                self._loop = None
                self._thread = None
                self._server = None
                self._session = None
            raise

        actual_port = server.actual_port
        qr_uri = build_qr_uri(ip=ip, port=actual_port, token=session_token)
        session = SessionInfo(
            ip=ip,
            port=actual_port,
            token=session_token,
            qr_uri=qr_uri,
            monitor_index=monitor_index,
        )
        with self._lock:
            self._loop = loop
            self._thread = thread
            self._server = server
            self._session = session
        return session

    def stop(self) -> None:
        """Stop the active server and join its background asyncio thread."""
        with self._lock:
            loop = self._loop
            thread = self._thread
            server = self._server
            self._loop = None
            self._thread = None
            self._server = None
            self._session = None

        if server is not None and loop is not None and not loop.is_closed():
            try:
                future = asyncio.run_coroutine_threadsafe(server.stop(), loop)
                future.result(timeout=5.0)
            except Exception:
                pass
        if loop is not None and not loop.is_closed():
            loop.call_soon_threadsafe(loop.stop)
        if thread is not None and thread.is_alive():
            thread.join(timeout=3.0)

    def set_quality(self, quality: QualityName) -> None:
        with self._lock:
            server = self._server
            loop = self._loop
        if server is not None and loop is not None and not loop.is_closed():
            loop.call_soon_threadsafe(server.set_quality, quality)

    def set_monitor_index(self, monitor_index: int) -> None:
        with self._lock:
            server = self._server
        if server is not None:
            server.set_monitor_index(monitor_index)

    def get_status(self) -> StreamStatus:
        with self._lock:
            server = self._server
        if server is None:
            return StreamStatus(
                running=False,
                client_connected=False,
                client_ip=None,
                quality=DEFAULT_QUALITY,
                fps_sent=0.0,
                frames_dropped=0,
                last_error=None,
            )
        return server.get_status()
