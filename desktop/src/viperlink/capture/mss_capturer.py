"""MSS-based screen capturer with macOS Screen Recording checks and Retina awareness."""

from __future__ import annotations

import ctypes
import ctypes.util
import sys
import threading
import time
from typing import Any

import mss

from .base import (
    CaptureError,
    MonitorInfo,
    RawFrame,
    ScreenCapturer,
    ScreenRecordingPermissionError,
)


def _load_core_graphics() -> ctypes.CDLL | None:
    if sys.platform != "darwin":
        return None
    path = ctypes.util.find_library("CoreGraphics")
    if not path:
        return None
    try:
        return ctypes.CDLL(path)
    except OSError:
        return None


def has_macos_screen_recording_permission() -> bool:
    """Check macOS Screen Recording permission via CGPreflightScreenCaptureAccess.

    Returns True on non-macOS platforms or if CoreGraphics cannot be queried.
    """
    if sys.platform != "darwin":
        return True
    cg = _load_core_graphics()
    if cg is None or not hasattr(cg, "CGPreflightScreenCaptureAccess"):
        return True
    fn = cg.CGPreflightScreenCaptureAccess
    fn.restype = ctypes.c_bool
    fn.argtypes = []
    return bool(fn())


def request_macos_screen_recording_permission() -> bool:
    """Trigger the macOS Screen Recording permission prompt via CoreGraphics.

    Returns True if permission is already granted or on non-macOS platforms.
    """
    if sys.platform != "darwin":
        return True
    cg = _load_core_graphics()
    if cg is None or not hasattr(cg, "CGRequestScreenCaptureAccess"):
        return True
    fn = cg.CGRequestScreenCaptureAccess
    fn.restype = ctypes.c_bool
    fn.argtypes = []
    return bool(fn())


class MssScreenCapturer(ScreenCapturer):
    """Cross-platform MSS capturer optimized for macOS (primary) and Retina displays."""

    def __init__(self) -> None:
        self._local = threading.local()
        self._instances_lock = threading.Lock()
        self._instances: list[Any] = []

    def _get_sct(self) -> Any:
        sct = getattr(self._local, "sct", None)
        if sct is None:
            sct = mss.mss()
            self._local.sct = sct
            with self._instances_lock:
                self._instances.append(sct)
        return sct

    def check_permissions(self) -> None:
        """Raise ScreenRecordingPermissionError on macOS when permission is missing."""
        if not has_macos_screen_recording_permission():
            raise ScreenRecordingPermissionError()

    def list_monitors(self) -> list[MonitorInfo]:
        """Return available displays (excluding virtual all-in-one monitor 0)."""
        sct = self._get_sct()
        monitors = sct.monitors
        result: list[MonitorInfo] = []
        for idx in range(1, len(monitors)):
            mon = monitors[idx]
            result.append(
                MonitorInfo(
                    index=idx,
                    name=f"Pantalla {idx} ({mon['width']}×{mon['height']})",
                    logical_width=int(mon["width"]),
                    logical_height=int(mon["height"]),
                    left=int(mon["left"]),
                    top=int(mon["top"]),
                )
            )
        return result

    def capture(self, monitor_index: int = 1) -> RawFrame:
        """Capture one frame from monitor_index, recording physical Retina scale."""
        self.check_permissions()

        sct = self._get_sct()
        monitors = sct.monitors
        if monitor_index < 1 or monitor_index >= len(monitors):
            if len(monitors) > 1:
                monitor_index = 1
            else:
                raise CaptureError("No se encontró ninguna pantalla disponible para capturar.")

        monitor = monitors[monitor_index]
        logical_w = max(1, int(monitor["width"]))
        logical_h = max(1, int(monitor["height"]))

        try:
            shot = sct.grab(monitor)
        except Exception as exc:
            if sys.platform == "darwin" and not has_macos_screen_recording_permission():
                raise ScreenRecordingPermissionError() from exc
            raise CaptureError(f"Error al capturar la pantalla: {exc}") from exc

        phys_w = int(shot.width)
        phys_h = int(shot.height)
        if phys_w < 1 or phys_h < 1:
            raise CaptureError("La captura devolvió una imagen vacía.")

        scale_factor = round(phys_w / logical_w, 2)
        return RawFrame(
            data=bytes(shot.bgra),
            width=phys_w,
            height=phys_h,
            logical_width=logical_w,
            logical_height=logical_h,
            scale_factor=scale_factor,
            capture_ts_ms=int(time.monotonic() * 1000),
            pixel_format="BGRX",
        )

    def close(self) -> None:
        """Close all thread-local MSS instances created by this capturer."""
        with self._instances_lock:
            instances = list(self._instances)
            self._instances.clear()
        for sct in instances:
            try:
                sct.close()
            except Exception:
                pass
        if hasattr(self._local, "sct"):
            delattr(self._local, "sct")
