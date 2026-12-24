"""Unit tests for JPEG encoding, Retina downscaling, and macOS permission checks."""

from __future__ import annotations

from io import BytesIO
from unittest.mock import patch

from PIL import Image
import pytest

from viperlink.capture.base import RawFrame, ScreenRecordingPermissionError
from viperlink.capture.mss_capturer import MssScreenCapturer
from viperlink.config import QUALITY_PROFILES
from viperlink.encoding.jpeg_encoder import JpegFrameEncoder
from viperlink.protocol import CODEC_JPEG


def _make_raw_frame(width: int, height: int, pixel_format: str = "BGRX") -> RawFrame:
    if pixel_format == "BGRX":
        # Solid neon-cyan-ish pixel (B=255, G=229, R=0, X=255).
        data = bytes((255, 229, 0, 255)) * (width * height)
    elif pixel_format == "RGB":
        data = bytes((0, 229, 255)) * (width * height)
    else:
        raise AssertionError(f"Unexpected format: {pixel_format}")
    return RawFrame(
        data=data,
        width=width,
        height=height,
        logical_width=width // 2 if width >= 2000 else width,
        logical_height=height // 2 if height >= 1500 else height,
        scale_factor=2.0 if width >= 2000 else 1.0,
        capture_ts_ms=4200,
        pixel_format=pixel_format,
    )


class TestJpegFrameEncoder:
    def test_encodes_retina_2x_preserving_aspect_ratio(self) -> None:
        encoder = JpegFrameEncoder()
        # 2880x1800 (16:10 Retina) -> medium max 1280x720 => 1152x720.
        raw = _make_raw_frame(2880, 1800, "BGRX")
        encoded = encoder.encode(raw, QUALITY_PROFILES["medium"])

        assert encoded.codec_id == CODEC_JPEG
        assert encoded.width == 1152
        assert encoded.height == 720
        assert encoded.capture_ts_ms == 4200
        assert encoded.payload.startswith(b"\xff\xd8")

        with Image.open(BytesIO(encoded.payload)) as img:
            assert img.format == "JPEG"
            assert img.size == (1152, 720)

    def test_encodes_rgb_for_all_profiles(self) -> None:
        encoder = JpegFrameEncoder()
        raw = _make_raw_frame(1920, 1080, "RGB")

        low = encoder.encode(raw, QUALITY_PROFILES["low"])
        med = encoder.encode(raw, QUALITY_PROFILES["medium"])
        high = encoder.encode(raw, QUALITY_PROFILES["high"])

        assert low.width in (853, 854) and low.height == 480
        assert (med.width, med.height) == (1280, 720)
        assert (high.width, high.height) == (1920, 1080)

    def test_does_not_upscale_small_frames(self) -> None:
        encoder = JpegFrameEncoder()
        raw = _make_raw_frame(640, 360, "RGB")
        encoded = encoder.encode(raw, QUALITY_PROFILES["high"])
        assert (encoded.width, encoded.height) == (640, 360)


class TestMacosPermissionHandling:
    def test_raises_clear_error_when_screen_recording_denied(self) -> None:
        capturer = MssScreenCapturer()
        try:
            with patch(
                "viperlink.capture.mss_capturer.has_macos_screen_recording_permission",
                return_value=False,
            ):
                with pytest.raises(ScreenRecordingPermissionError) as exc_info:
                    capturer.capture(1)
            msg = str(exc_info.value)
            assert "Grabación de pantalla" in msg
            assert "Privacidad y seguridad" in msg
        finally:
            capturer.close()
