"""Abstract stream transport interfaces and runtime status models."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

from viperlink.config import QualityName


@dataclass(frozen=True)
class StreamStatus:
    """Observable runtime snapshot of the desktop stream server."""

    running: bool
    client_connected: bool
    client_ip: str | None
    quality: QualityName
    fps_sent: float
    frames_dropped: int
    last_error: str | None


class StreamTransport(ABC):
    """Interface for network transport backends (WebSocket in v1, WebRTC later)."""

    @abstractmethod
    async def start(self) -> None:
        """Start accepting client connections."""

    @abstractmethod
    async def stop(self) -> None:
        """Stop streaming and close active resources."""

    @abstractmethod
    def set_quality(self, quality: QualityName) -> None:
        """Update the active streaming quality profile."""

    @abstractmethod
    def get_status(self) -> StreamStatus:
        """Return a snapshot of the server runtime state."""
