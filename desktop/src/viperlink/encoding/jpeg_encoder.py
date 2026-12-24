"""Pillow-based JPEG encoder with aspect-ratio-preserving Retina downscaling."""

from __future__ import annotations

from io import BytesIO

from PIL import Image

from viperlink.capture.base import RawFrame
from viperlink.config import QualityProfile
from viperlink.protocol import CODEC_JPEG

from .base import EncodedFrame, FrameEncoder


class JpegFrameEncoder(FrameEncoder):
    """Encode raw desktop frames into baseline JPEG images."""

    @property
    def codec_id(self) -> int:
        return CODEC_JPEG

    @property
    def codec_name(self) -> str:
        return "jpeg"

    def encode(self, frame: RawFrame, profile: QualityProfile) -> EncodedFrame:
        """Downscale (never upscale) to fit profile bounds and encode as JPEG."""
        if frame.pixel_format == "BGRX":
            image = Image.frombytes(
                "RGB", (frame.width, frame.height), frame.data, "raw", "BGRX"
            )
        elif frame.pixel_format == "RGB":
            image = Image.frombytes("RGB", (frame.width, frame.height), frame.data)
        elif frame.pixel_format == "RGBA":
            image = Image.frombytes(
                "RGBA", (frame.width, frame.height), frame.data
            ).convert("RGB")
        else:
            raise ValueError(f"Unsupported pixel format: {frame.pixel_format!r}")

        # thumbnail preserves aspect ratio and never upscales smaller frames.
        if image.width > profile.max_width or image.height > profile.max_height:
            image.thumbnail(
                (profile.max_width, profile.max_height),
                resample=Image.Resampling.BILINEAR,
            )

        out_w, out_h = image.size
        buf = BytesIO()
        image.save(buf, format="JPEG", quality=profile.jpeg_quality, optimize=False)

        return EncodedFrame(
            codec_id=self.codec_id,
            width=out_w,
            height=out_h,
            capture_ts_ms=frame.capture_ts_ms,
            payload=buf.getvalue(),
        )
