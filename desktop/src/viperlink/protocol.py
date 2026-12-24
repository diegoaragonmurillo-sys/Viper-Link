"""ViperLink Protocol v1 framing, control messages, QR URI, and LAN validation."""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum
import ipaddress
import json
import struct
from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse

from .config import (
    DEFAULT_QUALITY,
    MAX_PAYLOAD_BYTES,
    PROTOCOL_VERSION,
    QUALITY_PROFILES,
    QualityName,
    QualityProfile,
)

FRAME_MAGIC: bytes = b"VL"
FRAME_HEADER_FORMAT: str = "!2sBBIQHH"
FRAME_HEADER_SIZE: int = struct.calcsize(FRAME_HEADER_FORMAT)  # 20 bytes

CODEC_JPEG: int = 1
CODEC_H264: int = 2  # reserved for future versions
CODEC_VP8: int = 3   # reserved for future versions

CODEC_NAME_TO_ID: dict[str, int] = {
    "jpeg": CODEC_JPEG,
}
CODEC_ID_TO_NAME: dict[int, str] = {
    CODEC_JPEG: "jpeg",
}

_RFC1918_NETWORKS = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
)

QR_SCHEME = "viperlink"
QR_HOST = "connect"
MIN_PORT = 1024
MAX_PORT = 65535


class CloseCode(IntEnum):
    """Custom WebSocket close codes defined in docs/protocolo.md."""

    INVALID_TOKEN = 4001
    UNSUPPORTED_VERSION = 4002
    IP_NOT_ALLOWED = 4003
    SESSION_BUSY = 4009
    HANDSHAKE_TIMEOUT = 4010


class ProtocolError(ValueError):
    """Raised when a protocol packet, control message, or QR URI is invalid."""


def is_allowed_lan_ip(ip_str: str) -> bool:
    """Return True if ip_str is RFC 1918 private IPv4 or loopback (IPv4/IPv6)."""
    if not ip_str or not isinstance(ip_str, str):
        return False
    try:
        addr = ipaddress.ip_address(ip_str.strip())
    except ValueError:
        return False

    if isinstance(addr, ipaddress.IPv6Address):
        if addr.ipv4_mapped is not None:
            addr = addr.ipv4_mapped
        else:
            return addr.is_loopback

    if addr.is_loopback:
        return True
    return any(addr in net for net in _RFC1918_NETWORKS)


@dataclass(frozen=True)
class QrConnectionConfig:
    """Parsed connection metadata carried inside the session QR code."""

    version: int
    ip: str
    port: int
    token: str


def build_qr_uri(
    ip: str,
    port: int,
    token: str,
    version: int = PROTOCOL_VERSION,
) -> str:
    """Build a compact viperlink://connect URI for QR encoding."""
    if not is_allowed_lan_ip(ip):
        raise ProtocolError(f"IP not allowed for LAN session: {ip!r}")
    if not (MIN_PORT <= port <= MAX_PORT):
        raise ProtocolError(f"Port out of allowed range ({MIN_PORT}-{MAX_PORT}): {port}")
    if not token or not token.strip():
        raise ProtocolError("Session token must not be empty.")
    query = urlencode(
        {
            "v": str(version),
            "ip": ip.strip(),
            "port": str(port),
            "token": token.strip(),
        }
    )
    return f"{QR_SCHEME}://{QR_HOST}?{query}"


def parse_qr_uri(uri: str) -> QrConnectionConfig:
    """Validate and parse a viperlink://connect QR URI."""
    if not uri or not isinstance(uri, str):
        raise ProtocolError("QR URI must be a non-empty string.")
    parsed = urlparse(uri.strip())
    if parsed.scheme != QR_SCHEME or parsed.netloc != QR_HOST:
        raise ProtocolError(f"Invalid QR URI scheme/host: {uri!r}")

    params = parse_qs(parsed.query, strict_parsing=False)
    required = ("v", "ip", "port", "token")
    missing = [key for key in required if key not in params or not params[key][0].strip()]
    if missing:
        raise ProtocolError(f"Missing required QR parameters: {', '.join(missing)}")

    try:
        version = int(params["v"][0])
    except ValueError as exc:
        raise ProtocolError("QR parameter 'v' must be an integer.") from exc
    if version != PROTOCOL_VERSION:
        raise ProtocolError(f"Unsupported protocol version in QR: {version}")

    ip = params["ip"][0].strip()
    if not is_allowed_lan_ip(ip):
        raise ProtocolError(f"QR IP is not a permitted LAN address: {ip!r}")

    try:
        port = int(params["port"][0])
    except ValueError as exc:
        raise ProtocolError("QR parameter 'port' must be an integer.") from exc
    if not (MIN_PORT <= port <= MAX_PORT):
        raise ProtocolError(f"QR port out of range ({MIN_PORT}-{MAX_PORT}): {port}")

    token = params["token"][0].strip()
    if not token:
        raise ProtocolError("QR token must not be empty.")

    return QrConnectionConfig(version=version, ip=ip, port=port, token=token)


@dataclass(frozen=True)
class FrameHeader:
    """Fixed 20-byte Big-Endian binary header for ViperLink v1 video frames."""

    magic: bytes
    version: int
    codec_id: int
    seq: int
    capture_ts_ms: int
    width: int
    height: int


@dataclass(frozen=True)
class FramePacket:
    """Decoded binary frame packet containing header metadata and raw payload."""

    header: FrameHeader
    payload: bytes


def pack_frame(
    *,
    codec_id: int,
    seq: int,
    capture_ts_ms: int,
    width: int,
    height: int,
    payload: bytes,
    version: int = PROTOCOL_VERSION,
) -> bytes:
    """Serialize a video frame with the fixed 20-byte Big-Endian header."""
    if version != PROTOCOL_VERSION:
        raise ProtocolError(f"Unsupported protocol version: {version}")
    if codec_id not in CODEC_ID_TO_NAME:
        raise ProtocolError(f"Unsupported codec_id: {codec_id}")
    if seq < 1 or seq > 0xFFFFFFFF:
        raise ProtocolError(f"Frame seq out of uint32 range (>= 1): {seq}")
    if capture_ts_ms < 0 or capture_ts_ms > 0xFFFFFFFFFFFFFFFF:
        raise ProtocolError(f"capture_ts_ms out of uint64 range: {capture_ts_ms}")
    if width < 1 or width > 0xFFFF or height < 1 or height > 0xFFFF:
        raise ProtocolError(f"Invalid frame dimensions: {width}x{height}")
    if not payload:
        raise ProtocolError("Frame payload must not be empty.")
    if len(payload) > MAX_PAYLOAD_BYTES:
        raise ProtocolError(
            f"Frame payload exceeds maximum allowed size ({MAX_PAYLOAD_BYTES} bytes): {len(payload)}"
        )

    header = struct.pack(
        FRAME_HEADER_FORMAT,
        FRAME_MAGIC,
        version,
        codec_id,
        seq,
        capture_ts_ms,
        width,
        height,
    )
    return header + payload


def unpack_frame(data: bytes) -> FramePacket:
    """Validate and deserialize a binary video frame packet."""
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise ProtocolError("Binary frame data must be bytes-like.")
    raw = bytes(data)
    if len(raw) <= FRAME_HEADER_SIZE:
        raise ProtocolError(
            f"Frame packet too short ({len(raw)} bytes); expected > {FRAME_HEADER_SIZE}."
        )

    magic, version, codec_id, seq, capture_ts_ms, width, height = struct.unpack(
        FRAME_HEADER_FORMAT, raw[:FRAME_HEADER_SIZE]
    )
    if magic != FRAME_MAGIC:
        raise ProtocolError(f"Invalid frame magic: {magic!r}")
    if version != PROTOCOL_VERSION:
        raise ProtocolError(f"Unsupported frame protocol version: {version}")
    if codec_id not in CODEC_ID_TO_NAME:
        raise ProtocolError(f"Unsupported frame codec_id: {codec_id}")
    if seq < 1:
        raise ProtocolError(f"Invalid frame seq (must be >= 1): {seq}")
    if width < 1 or height < 1:
        raise ProtocolError(f"Invalid frame dimensions: {width}x{height}")

    payload = raw[FRAME_HEADER_SIZE:]
    if len(payload) > MAX_PAYLOAD_BYTES:
        raise ProtocolError(
            f"Frame payload exceeds maximum allowed size ({MAX_PAYLOAD_BYTES} bytes): {len(payload)}"
        )

    return FramePacket(
        header=FrameHeader(
            magic=magic,
            version=version,
            codec_id=codec_id,
            seq=seq,
            capture_ts_ms=capture_ts_ms,
            width=width,
            height=height,
        ),
        payload=payload,
    )


# ---------------------------------------------------------------------------
# JSON control messages
# ---------------------------------------------------------------------------


def encode_json_message(message: dict[str, Any]) -> str:
    """Encode a control message dictionary as compact UTF-8 JSON."""
    if "type" not in message or not isinstance(message["type"], str):
        raise ProtocolError("Control message must include a string 'type' field.")
    return json.dumps(message, separators=(",", ":"), ensure_ascii=False)


def decode_json_message(raw_text: str) -> dict[str, Any]:
    """Decode and validate a JSON control message object."""
    if not isinstance(raw_text, str):
        raise ProtocolError("Control message must be a JSON string.")
    try:
        data = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise ProtocolError(f"Invalid JSON control message: {exc}") from exc
    if not isinstance(data, dict):
        raise ProtocolError("Control message must be a JSON object.")
    msg_type = data.get("type")
    if not isinstance(msg_type, str) or not msg_type:
        raise ProtocolError("Control message missing valid 'type' field.")
    return data


@dataclass(frozen=True)
class HelloMessage:
    """Validated client hello message."""

    version: int
    codecs: tuple[str, ...]
    quality: QualityName
    device_name: str


def build_hello(
    *,
    version: int = PROTOCOL_VERSION,
    codecs: list[str] | tuple[str, ...] = ("jpeg",),
    quality: QualityName = DEFAULT_QUALITY,
    device_name: str = "Android",
) -> dict[str, Any]:
    """Build a client hello control message."""
    return {
        "type": "hello",
        "version": version,
        "codecs": list(codecs),
        "quality": quality,
        "device_name": device_name,
    }


def parse_hello(message: dict[str, Any]) -> HelloMessage:
    """Validate and parse a client hello message dictionary."""
    if message.get("type") != "hello":
        raise ProtocolError(f"Expected 'hello' message, got {message.get('type')!r}.")

    version = message.get("version")
    if isinstance(version, bool) or not isinstance(version, int):
        raise ProtocolError("'hello.version' must be an integer.")

    raw_codecs = message.get("codecs")
    if (
        not isinstance(raw_codecs, list)
        or not raw_codecs
        or not all(isinstance(c, str) and c for c in raw_codecs)
    ):
        raise ProtocolError("'hello.codecs' must be a non-empty list of strings.")

    quality = message.get("quality", DEFAULT_QUALITY)
    if not isinstance(quality, str) or quality not in QUALITY_PROFILES:
        raise ProtocolError(f"Unsupported quality profile in hello: {quality!r}")

    device_name = message.get("device_name", "Unknown")
    if not isinstance(device_name, str):
        raise ProtocolError("'hello.device_name' must be a string.")

    return HelloMessage(
        version=version,
        codecs=tuple(c.lower() for c in raw_codecs),
        quality=quality,  # type: ignore[arg-type]
        device_name=device_name[:100],
    )


def build_welcome(
    *,
    codec_name: str,
    codec_id: int,
    profile: QualityProfile,
    version: int = PROTOCOL_VERSION,
) -> dict[str, Any]:
    """Build a server welcome control message."""
    return {
        "type": "welcome",
        "version": version,
        "codec": codec_name,
        "codec_id": codec_id,
        "quality": profile.name,
        "max_width": profile.max_width,
        "max_height": profile.max_height,
        "target_fps": profile.target_fps,
    }


def build_set_quality(quality: QualityName) -> dict[str, Any]:
    """Build a client set_quality control message."""
    if quality not in QUALITY_PROFILES:
        raise ProtocolError(f"Unsupported quality profile: {quality!r}")
    return {"type": "set_quality", "quality": quality}


def parse_set_quality(message: dict[str, Any]) -> QualityName:
    """Validate and parse a set_quality control message."""
    if message.get("type") != "set_quality":
        raise ProtocolError(f"Expected 'set_quality' message, got {message.get('type')!r}.")
    quality = message.get("quality")
    if not isinstance(quality, str) or quality not in QUALITY_PROFILES:
        raise ProtocolError(f"Unsupported quality profile: {quality!r}")
    return quality  # type: ignore[return-value]


def build_ping(client_ts_ms: int) -> dict[str, Any]:
    """Build a ping control message."""
    if isinstance(client_ts_ms, bool) or not isinstance(client_ts_ms, int) or client_ts_ms < 0:
        raise ProtocolError("'ping.client_ts_ms' must be a non-negative integer.")
    return {"type": "ping", "client_ts_ms": client_ts_ms}


def parse_ping(message: dict[str, Any]) -> int:
    """Validate and parse a ping control message, returning client_ts_ms."""
    if message.get("type") != "ping":
        raise ProtocolError(f"Expected 'ping' message, got {message.get('type')!r}.")
    ts = message.get("client_ts_ms")
    if isinstance(ts, bool) or not isinstance(ts, int) or ts < 0:
        raise ProtocolError("'ping.client_ts_ms' must be a non-negative integer.")
    return ts


def build_pong(client_ts_ms: int, server_ts_ms: int) -> dict[str, Any]:
    """Build a pong control message echoing client_ts_ms."""
    return {
        "type": "pong",
        "client_ts_ms": client_ts_ms,
        "server_ts_ms": server_ts_ms,
    }


def build_error(code: str, message: str) -> dict[str, Any]:
    """Build a server error control message."""
    return {
        "type": "error",
        "code": code,
        "message": message,
    }
