"""Abstract frame encoder interfaces and encoded frame models."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

from viperlink.capture.base import RawFrame
from viperlink.config import QualityProfile


@dataclass(frozen=True)
class EncodedFrame:
    """Encoded video frame ready for transport framing."""

    codec_id: int
    width: int
    height: int
    capture_ts_ms: int
    payload: bytes


class FrameEncoder(ABC):
    """Interface for interchangeable video codecs (JPEG in v1, H.264/WebRTC later)."""

    @property
    @abstractmethod
    def codec_id(self) -> int:
        """Numeric codec identifier defined in docs/protocolo.md."""

    @property
    @abstractmethod
    def codec_name(self) -> str:
        """Canonical lowercase codec name (e.g. 'jpeg')."""

    @abstractmethod
    def encode(self, frame: RawFrame, profile: QualityProfile) -> EncodedFrame:
        """Resize/normalize if needed and encode raw frame bytes."""
