"""Screen capture layer for ViperLink."""

from .base import (
    CaptureError,
    MonitorInfo,
    RawFrame,
    ScreenCapturer,
    ScreenRecordingPermissionError,
)
from .mss_capturer import (
    MssScreenCapturer,
    has_macos_screen_recording_permission,
    request_macos_screen_recording_permission,
)

__all__ = [
    "CaptureError",
    "MonitorInfo",
    "MssScreenCapturer",
    "RawFrame",
    "ScreenCapturer",
    "ScreenRecordingPermissionError",
    "has_macos_screen_recording_permission",
    "request_macos_screen_recording_permission",
]
