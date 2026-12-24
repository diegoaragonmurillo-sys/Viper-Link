"""Crisp high-contrast QR code rendering for the desktop Tkinter UI."""

from __future__ import annotations

from PIL import Image
import qrcode

from .theme import BG_MAIN, QR_LIGHT_BG


def generate_qr_pil_image(uri: str, size_px: int = 220) -> Image.Image:
    """Render a ViperLink connection URI as a sharp RGB QR PIL image."""
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=8,
        border=2,
    )
    qr.add_data(uri)
    qr.make(fit=True)
    img = qr.make_image(fill_color=BG_MAIN, back_color=QR_LIGHT_BG).convert("RGB")
    return img.resize((size_px, size_px), resample=Image.Resampling.NEAREST)
