"""Abstract screen capture interfaces and raw frame models."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass


class CaptureError(RuntimeError):
    """Base error raised when screen capture fails."""


class ScreenRecordingPermissionError(CaptureError):
    """Raised on macOS when Screen Recording permission has not been granted."""

    DEFAULT_MESSAGE = (
        "Falta el permiso de Grabación de pantalla en macOS.\n"
        "Abre Ajustes del Sistema → Privacidad y seguridad → Grabación de pantalla, "
        "activa ViperLink (o Terminal/Python) y vuelve a intentarlo."
    )

    def __init__(self, message: str = DEFAULT_MESSAGE) -> None:
        super().__init__(message)


@dataclass(frozen=True)
class MonitorInfo:
    """Logical geometry metadata for an available display."""

    index: int
    name: str
    logical_width: int
    logical_height: int
    left: int
    top: int


@dataclass(frozen=True)
class RawFrame:
    """Captured raw frame buffer with logical and physical dimensions."""

    data: bytes
    width: int
    height: int
    logical_width: int
    logical_height: int
    scale_factor: float
    capture_ts_ms: int
    pixel_format: str = "BGRX"


class ScreenCapturer(ABC):
    """Interface for desktop screen capture backends."""

    @abstractmethod
    def list_monitors(self) -> list[MonitorInfo]:
        """Return the list of capturable monitors (1-indexed like MSS)."""

    @abstractmethod
    def check_permissions(self) -> None:
        """Verify platform capture permissions, raising if missing."""

    @abstractmethod
    def capture(self, monitor_index: int = 1) -> RawFrame:
        """Capture one raw frame from the requested monitor."""

    @abstractmethod
    def close(self) -> None:
        """Release underlying native capture resources."""
