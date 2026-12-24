"""CLI entrypoint for ViperLink desktop (``python -m viperlink``)."""

from __future__ import annotations

import argparse
import sys

from viperlink.capture.mss_capturer import (
    MssScreenCapturer,
    has_macos_screen_recording_permission,
)
from viperlink.config import (
    DEFAULT_PORT,
    DEFAULT_QUALITY,
    QUALITY_PROFILES,
    QualityName,
    detect_lan_ips,
    get_preferred_lan_ip,
)


def _run_check() -> int:
    print(f"Plataforma: {sys.platform}")
    print(f"IPs LAN detectadas: {detect_lan_ips()}")
    print(f"IP preferida: {get_preferred_lan_ip()}")
    if sys.platform == "darwin":
        perm = has_macos_screen_recording_permission()
        print(f"Permiso de Grabación de pantalla (macOS): {'OK' if perm else 'FALTA'}")
        if not perm:
            print(
                "  -> Ajustes del Sistema → Privacidad y seguridad → Grabación de pantalla"
            )
    capturer = MssScreenCapturer()
    try:
        monitors = capturer.list_monitors()
        print(f"Pantallas detectadas ({len(monitors)}):")
        for mon in monitors:
            print(f"  [{mon.index}] {mon.name}")
    finally:
        capturer.close()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="viperlink",
        description="ViperLink v1 — Proyección de pantalla por WiFi local (macOS).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=DEFAULT_PORT,
        help=f"Puerto TCP del servidor WebSocket (defecto: {DEFAULT_PORT}).",
    )
    parser.add_argument(
        "--quality",
        choices=list(QUALITY_PROFILES.keys()),
        default=DEFAULT_QUALITY,
        help=f"Calidad inicial (defecto: {DEFAULT_QUALITY}).",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Muestra diagnóstico rápido (IP LAN, pantallas y permiso macOS) y sale.",
    )
    args = parser.parse_args(argv)

    if args.check:
        return _run_check()

    from viperlink.ui.app_window import run_app

    quality: QualityName = args.quality
    return run_app(port=args.port, quality=quality)


if __name__ == "__main__":
    raise SystemExit(main())
