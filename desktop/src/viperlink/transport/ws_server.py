"""WebSocket stream server with LAN filtering, token auth, single client, and frame drop."""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Callable
import hmac
from http import HTTPStatus
import time
from typing import Any
from urllib.parse import urlsplit

from websockets.asyncio.server import Server, ServerConnection, serve
from websockets.exceptions import ConnectionClosed
from websockets.http11 import Request, Response

from viperlink.capture.base import (
    CaptureError,
    ScreenCapturer,
    ScreenRecordingPermissionError,
)
from viperlink.config import (
    DEFAULT_PORT,
    DEFAULT_QUALITY,
    HANDSHAKE_TIMEOUT_SEC,
    MAX_PAYLOAD_BYTES,
    PROTOCOL_VERSION,
    QUALITY_PROFILES,
    STREAM_PATH,
    TOKEN_HEADER,
    QualityName,
    generate_session_token,
)
from viperlink.encoding.base import FrameEncoder
from viperlink.protocol import (
    FRAME_HEADER_SIZE,
    CloseCode,
    ProtocolError,
    build_error,
    build_pong,
    build_welcome,
    decode_json_message,
    encode_json_message,
    is_allowed_lan_ip,
    pack_frame,
    parse_hello,
    parse_ping,
    parse_set_quality,
)

from .base import StreamStatus, StreamTransport

StatusCallback = Callable[[StreamStatus], None]


class LatestFrameSlot:
    """Single-slot async buffer implementing latest-frame-only backpressure."""

    def __init__(self) -> None:
        self._item: bytes | None = None
        self._event = asyncio.Event()
        self._closed = False

    def put(self, item: bytes) -> bool:
        """Store the newest frame, overwriting any unsent frame.

        Returns True if an older unsent frame was dropped.
        """
        dropped = self._item is not None
        self._item = item
        self._event.set()
        return dropped

    async def get(self) -> bytes | None:
        """Wait for and consume the newest frame, or return None if closed."""
        while True:
            if self._item is not None:
                item = self._item
                self._item = None
                self._event.clear()
                return item
            if self._closed:
                return None
            await self._event.wait()

    def clear(self) -> None:
        """Discard any pending frame."""
        self._item = None
        self._event.clear()

    def close(self) -> None:
        """Wake any waiting consumer so it can exit cleanly."""
        self._closed = True
        self._event.set()

    def reopen(self) -> None:
        """Reset closed flag for a new client session."""
        self._closed = False
        self._item = None
        self._event.clear()


class WebSocketStreamServer(StreamTransport):
    """ViperLink v1 WebSocket server over LAN (ws://)."""

    def __init__(
        self,
        capturer: ScreenCapturer,
        encoder: FrameEncoder,
        *,
        host: str = "0.0.0.0",
        port: int = DEFAULT_PORT,
        token: str | None = None,
        initial_quality: QualityName = DEFAULT_QUALITY,
        monitor_index: int = 1,
        on_status_change: StatusCallback | None = None,
    ) -> None:
        if initial_quality not in QUALITY_PROFILES:
            raise ValueError(f"Unsupported quality profile: {initial_quality!r}")

        self._capturer = capturer
        self._encoder = encoder
        self._host = host
        self._requested_port = port
        self._actual_port = port
        self._token = token if token is not None else generate_session_token()
        self._quality: QualityName = initial_quality
        self._monitor_index = monitor_index
        self._on_status_change = on_status_change

        self._server: Server | None = None
        self._running = False
        self._active_client: ServerConnection | None = None
        self._client_ip: str | None = None
        self._client_lock = asyncio.Lock()
        self._frame_slot = LatestFrameSlot()
        self._sent_timestamps: deque[float] = deque()
        self._frames_dropped = 0
        self._last_error: str | None = None

    @property
    def token(self) -> str:
        """Return the active session token."""
        return self._token

    @property
    def actual_port(self) -> int:
        """Return the bound TCP port (useful when port=0)."""
        return self._actual_port

    def set_monitor_index(self, monitor_index: int) -> None:
        """Select which monitor index to capture for subsequent frames."""
        self._monitor_index = max(1, monitor_index)

    def set_quality(self, quality: QualityName) -> None:
        """Update the active streaming quality profile."""
        if quality not in QUALITY_PROFILES:
            raise ValueError(f"Unsupported quality profile: {quality!r}")
        self._quality = quality
        self._notify_status()

    def get_status(self) -> StreamStatus:
        """Return a thread-safe snapshot of current server state."""
        now = time.monotonic()
        cutoff = now - 1.0
        while self._sent_timestamps and self._sent_timestamps[0] < cutoff:
            self._sent_timestamps.popleft()
        fps_sent = float(len(self._sent_timestamps))
        return StreamStatus(
            running=self._running,
            client_connected=self._active_client is not None,
            client_ip=self._client_ip,
            quality=self._quality,
            fps_sent=fps_sent,
            frames_dropped=self._frames_dropped,
            last_error=self._last_error,
        )

    def _notify_status(self) -> None:
        if self._on_status_change is not None:
            try:
                self._on_status_change(self.get_status())
            except Exception:
                pass

    def _extract_remote_ip(self, connection: ServerConnection) -> str:
        remote = connection.remote_address
        if isinstance(remote, tuple) and remote:
            return str(remote[0])
        return ""

    def _process_request(
        self, connection: ServerConnection, request: Request
    ) -> Response | None:
        """Validate path, LAN origin, session token, and single-client policy."""
        path = urlsplit(request.path).path
        if path != STREAM_PATH:
            return connection.respond(
                HTTPStatus.NOT_FOUND, f"Not found: expected {STREAM_PATH}\n"
            )

        remote_ip = self._extract_remote_ip(connection)
        if not is_allowed_lan_ip(remote_ip):
            return connection.respond(
                HTTPStatus.FORBIDDEN,
                "Acceso rechazado: solo se permiten conexiones de la red local.\n",
            )

        provided_token = request.headers.get(TOKEN_HEADER, "")
        if not provided_token or not hmac.compare_digest(provided_token, self._token):
            return connection.respond(
                HTTPStatus.UNAUTHORIZED,
                "Token inválido o ausente. Vuelve a escanear el código QR.\n",
            )

        if self._active_client is not None or self._client_lock.locked():
            return connection.respond(
                HTTPStatus.CONFLICT,
                "Sesión ocupada: ya hay un celular conectado.\n",
            )

        return None

    async def start(self) -> None:
        """Bind and start accepting WebSocket clients."""
        if self._running:
            return
        self._last_error = None
        self._server = await serve(
            self._handle_client,
            self._host,
            self._requested_port,
            process_request=self._process_request,
            compression=None,
            max_size=FRAME_HEADER_SIZE + MAX_PAYLOAD_BYTES,
            ping_interval=None,
            ping_timeout=None,
        )
        sockets = self._server.sockets
        if sockets:
            self._actual_port = int(sockets[0].getsockname()[1])
        self._running = True
        self._notify_status()

    async def stop(self) -> None:
        """Disconnect any active client and shut down the listening socket."""
        self._running = False
        self._frame_slot.close()
        active = self._active_client
        if active is not None:
            try:
                await active.close(code=1000, reason="Server stopping")
            except Exception:
                pass
        if self._server is not None:
            self._server.close()
            try:
                await self._server.wait_closed()
            except Exception:
                pass
            self._server = None
        self._sent_timestamps.clear()
        self._active_client = None
        self._client_ip = None
        self._notify_status()

    async def _send_json_safe(
        self, websocket: ServerConnection, payload: dict[str, Any]
    ) -> None:
        try:
            await websocket.send(encode_json_message(payload))
        except ConnectionClosed:
            pass

    async def _handle_client(self, websocket: ServerConnection) -> None:
        if self._active_client is not None or self._client_lock.locked():
            await websocket.close(
                code=CloseCode.SESSION_BUSY,
                reason="Session already has an active client",
            )
            return

        async with self._client_lock:
            self._active_client = websocket
            self._client_ip = self._extract_remote_ip(websocket)
            self._frames_dropped = 0
            self._sent_timestamps.clear()
            self._last_error = None
            self._frame_slot.reopen()
            self._notify_status()

            tasks: list[asyncio.Task[None]] = []
            try:
                # 1. Wait for client 'hello' within HANDSHAKE_TIMEOUT_SEC.
                try:
                    raw_hello = await asyncio.wait_for(
                        websocket.recv(), timeout=HANDSHAKE_TIMEOUT_SEC
                    )
                except asyncio.TimeoutError:
                    await self._send_json_safe(
                        websocket,
                        build_error(
                            "HANDSHAKE_TIMEOUT",
                            "El cliente no envió el mensaje 'hello' a tiempo.",
                        ),
                    )
                    await websocket.close(
                        code=CloseCode.HANDSHAKE_TIMEOUT,
                        reason="Handshake timeout",
                    )
                    return

                if not isinstance(raw_hello, str):
                    await self._send_json_safe(
                        websocket,
                        build_error(
                            "INVALID_HANDSHAKE",
                            "Se esperaba un mensaje JSON 'hello' de texto.",
                        ),
                    )
                    await websocket.close(
                        code=CloseCode.UNSUPPORTED_VERSION,
                        reason="Expected JSON hello",
                    )
                    return

                try:
                    hello = parse_hello(decode_json_message(raw_hello))
                except ProtocolError as exc:
                    await self._send_json_safe(
                        websocket, build_error("INVALID_HELLO", str(exc))
                    )
                    await websocket.close(
                        code=CloseCode.UNSUPPORTED_VERSION, reason="Invalid hello"
                    )
                    return

                if hello.version != PROTOCOL_VERSION:
                    await self._send_json_safe(
                        websocket,
                        build_error(
                            "UNSUPPORTED_VERSION",
                            "El cliente usa una versión del protocolo no compatible "
                            f"(cliente v{hello.version}, servidor v{PROTOCOL_VERSION}).",
                        ),
                    )
                    await websocket.close(
                        code=CloseCode.UNSUPPORTED_VERSION,
                        reason="Unsupported protocol version",
                    )
                    return

                if self._encoder.codec_name not in hello.codecs:
                    await self._send_json_safe(
                        websocket,
                        build_error(
                            "UNSUPPORTED_CODEC",
                            f"El cliente no soporta el códec '{self._encoder.codec_name}'.",
                        ),
                    )
                    await websocket.close(
                        code=CloseCode.UNSUPPORTED_VERSION,
                        reason="Unsupported codec",
                    )
                    return

                self._quality = hello.quality
                profile = QUALITY_PROFILES[self._quality]
                await self._send_json_safe(
                    websocket,
                    build_welcome(
                        codec_name=self._encoder.codec_name,
                        codec_id=self._encoder.codec_id,
                        profile=profile,
                    ),
                )
                self._notify_status()

                # 2. Run control, capture/encode, and sender loops concurrently.
                stop_event = asyncio.Event()
                tasks = [
                    asyncio.create_task(
                        self._receive_control_loop(websocket, stop_event),
                        name="vl-control",
                    ),
                    asyncio.create_task(
                        self._capture_and_encode_loop(websocket, stop_event),
                        name="vl-capture",
                    ),
                    asyncio.create_task(
                        self._send_frame_loop(websocket, stop_event),
                        name="vl-sender",
                    ),
                ]
                done, pending = await asyncio.wait(
                    tasks, return_when=asyncio.FIRST_COMPLETED
                )
                stop_event.set()
                self._frame_slot.close()
                for task in pending:
                    task.cancel()
                for task in pending:
                    try:
                        await task
                    except asyncio.CancelledError:
                        pass
                for task in done:
                    try:
                        task.result()
                    except (asyncio.CancelledError, ConnectionClosed):
                        pass
            except ConnectionClosed:
                pass
            finally:
                for task in tasks:
                    if not task.done():
                        task.cancel()
                self._frame_slot.clear()
                self._active_client = None
                self._client_ip = None
                self._sent_timestamps.clear()
                self._notify_status()

    async def _receive_control_loop(
        self, websocket: ServerConnection, stop_event: asyncio.Event
    ) -> None:
        try:
            async for raw in websocket:
                if stop_event.is_set():
                    break
                if not isinstance(raw, str):
                    continue
                try:
                    msg = decode_json_message(raw)
                except ProtocolError as exc:
                    await self._send_json_safe(
                        websocket, build_error("INVALID_MESSAGE", str(exc))
                    )
                    continue

                msg_type = msg.get("type")
                if msg_type == "ping":
                    try:
                        client_ts = parse_ping(msg)
                    except ProtocolError as exc:
                        await self._send_json_safe(
                            websocket, build_error("INVALID_PING", str(exc))
                        )
                        continue
                    server_ts = int(time.monotonic() * 1000)
                    await self._send_json_safe(
                        websocket, build_pong(client_ts, server_ts)
                    )
                elif msg_type == "set_quality":
                    try:
                        new_quality = parse_set_quality(msg)
                    except ProtocolError as exc:
                        await self._send_json_safe(
                            websocket, build_error("INVALID_QUALITY", str(exc))
                        )
                        continue
                    self.set_quality(new_quality)
                else:
                    await self._send_json_safe(
                        websocket,
                        build_error(
                            "UNKNOWN_MESSAGE",
                            f"Tipo de mensaje desconocido: {msg_type!r}",
                        ),
                    )
        except ConnectionClosed:
            pass
        finally:
            stop_event.set()

    async def _capture_and_encode_loop(
        self, websocket: ServerConnection, stop_event: asyncio.Event
    ) -> None:
        seq = 0
        try:
            while not stop_event.is_set() and self._running:
                loop_start = time.monotonic()
                profile = QUALITY_PROFILES[self._quality]
                frame_interval = 1.0 / profile.target_fps

                try:
                    raw_frame = await asyncio.to_thread(
                        self._capturer.capture, self._monitor_index
                    )
                except ScreenRecordingPermissionError as exc:
                    self._last_error = str(exc)
                    self._notify_status()
                    await self._send_json_safe(
                        websocket,
                        build_error("SCREEN_RECORDING_PERMISSION", str(exc)),
                    )
                    await websocket.close(code=1011, reason="Missing screen recording permission")
                    break
                except CaptureError as exc:
                    self._last_error = str(exc)
                    self._notify_status()
                    await self._send_json_safe(
                        websocket, build_error("CAPTURE_ERROR", str(exc))
                    )
                    await websocket.close(code=1011, reason="Capture error")
                    break

                encoded = await asyncio.to_thread(
                    self._encoder.encode, raw_frame, profile
                )
                seq += 1
                packet = pack_frame(
                    codec_id=encoded.codec_id,
                    seq=seq,
                    capture_ts_ms=encoded.capture_ts_ms,
                    width=encoded.width,
                    height=encoded.height,
                    payload=encoded.payload,
                )
                if self._frame_slot.put(packet):
                    self._frames_dropped += 1

                elapsed = time.monotonic() - loop_start
                sleep_time = frame_interval - elapsed
                if sleep_time > 0:
                    try:
                        await asyncio.wait_for(stop_event.wait(), timeout=sleep_time)
                    except asyncio.TimeoutError:
                        pass
        except ConnectionClosed:
            pass
        finally:
            stop_event.set()
            self._frame_slot.close()

    async def _send_frame_loop(
        self, websocket: ServerConnection, stop_event: asyncio.Event
    ) -> None:
        last_notify = time.monotonic()
        try:
            while not stop_event.is_set() and self._running:
                packet = await self._frame_slot.get()
                if packet is None:
                    break
                await websocket.send(packet)
                now = time.monotonic()
                self._sent_timestamps.append(now)
                cutoff = now - 1.0
                while self._sent_timestamps and self._sent_timestamps[0] < cutoff:
                    self._sent_timestamps.popleft()
                if now - last_notify >= 0.5:
                    last_notify = now
                    self._notify_status()
        except ConnectionClosed:
            pass
        finally:
            stop_event.set()
