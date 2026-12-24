"""Configuration, quality profiles, and LAN IP discovery for ViperLink."""

from __future__ import annotations

from dataclasses import dataclass
import ipaddress
import secrets
import socket
from typing import Literal

PROTOCOL_VERSION: int = 1
DEFAULT_PORT: int = 8765
STREAM_PATH: str = "/stream"
TOKEN_HEADER: str = "X-ViperLink-Token"
HANDSHAKE_TIMEOUT_SEC: float = 3.0
MAX_PAYLOAD_BYTES: int = 2 * 1024 * 1024  # 2 MiB safety cap

QualityName = Literal["low", "medium", "high"]
DEFAULT_QUALITY: QualityName = "medium"


@dataclass(frozen=True)
class QualityProfile:
    """Target resolution, JPEG quality, and frame rate for a stream profile."""

    name: QualityName
    max_width: int
    max_height: int
    jpeg_quality: int
    target_fps: int


QUALITY_PROFILES: dict[QualityName, QualityProfile] = {
    "low": QualityProfile(
        name="low",
        max_width=854,
        max_height=480,
        jpeg_quality=50,
        target_fps=15,
    ),
    "medium": QualityProfile(
        name="medium",
        max_width=1280,
        max_height=720,
        jpeg_quality=68,
        target_fps=20,
    ),
    "high": QualityProfile(
        name="high",
        max_width=1920,
        max_height=1080,
        jpeg_quality=78,
        target_fps=20,
    ),
}


def generate_session_token() -> str:
    """Generate a cryptographically secure 192-bit URL-safe session token."""
    return secrets.token_urlsafe(24)


def _is_private_rfc1918_ipv4(ip_str: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    if not isinstance(addr, ipaddress.IPv4Address):
        return False
    return (
        addr in ipaddress.ip_network("10.0.0.0/8")
        or addr in ipaddress.ip_network("172.16.0.0/12")
        or addr in ipaddress.ip_network("192.168.0.0/16")
    )


def detect_lan_ips() -> list[str]:
    """Return discovered private RFC 1918 IPv4 addresses for this host."""
    found: list[str] = []

    # 1. Preferred route IP via UDP socket (no packets are transmitted).
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("192.0.2.1", 80))
            ip = sock.getsockname()[0]
            if _is_private_rfc1918_ipv4(ip) and ip not in found:
                found.append(ip)
    except OSError:
        pass

    # 2. Additional addresses resolved from hostname.
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            ip = str(info[4][0])
            if _is_private_rfc1918_ipv4(ip) and ip not in found:
                found.append(ip)
    except OSError:
        pass

    return found


def get_preferred_lan_ip() -> str:
    """Return the primary LAN IPv4 address, falling back to loopback."""
    ips = detect_lan_ips()
    return ips[0] if ips else "127.0.0.1"
