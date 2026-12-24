"""Always-on-top floating pill indicator displayed while streaming."""

from __future__ import annotations

import tkinter as tk

from viperlink.config import QUALITY_PROFILES
from viperlink.transport.base import StreamStatus

from .theme import (
    BG_MAIN,
    FONT_FAMILY,
    FONT_MONO,
    NEON_GREEN,
    TEXT_PRIMARY,
    TEXT_SECONDARY,
)


class LiveIndicatorWindow:
    """Compact draggable floating badge visible while a client is connected."""

    def __init__(self, master: tk.Misc) -> None:
        self._master = master
        self._window = tk.Toplevel(master)
        self._window.withdraw()
        self._window.title("ViperLink EN VIVO")
        self._window.overrideredirect(True)
        self._window.attributes("-topmost", True)
        self._window.configure(bg=NEON_GREEN)

        self._drag_offset_x = 0
        self._drag_offset_y = 0
        self._pulse_on = True
        self._pulse_after_id: str | None = None
        self._visible = False
        self._destroyed = False

        card = tk.Frame(self._window, bg=BG_MAIN, padx=12, pady=7)
        card.pack(padx=2, pady=2)

        top_row = tk.Frame(card, bg=BG_MAIN)
        top_row.pack(anchor="w")

        self._dot_label = tk.Label(
            top_row,
            text="●",
            bg=BG_MAIN,
            fg=NEON_GREEN,
            font=(FONT_FAMILY, 11, "bold"),
        )
        self._dot_label.pack(side=tk.LEFT, padx=(0, 6))

        self._title_label = tk.Label(
            top_row,
            text="EN VIVO • ViperLink",
            bg=BG_MAIN,
            fg=TEXT_PRIMARY,
            font=(FONT_FAMILY, 11, "bold"),
        )
        self._title_label.pack(side=tk.LEFT)

        self._detail_label = tk.Label(
            card,
            text="0 FPS • 720p",
            bg=BG_MAIN,
            fg=TEXT_SECONDARY,
            font=(FONT_MONO, 9),
        )
        self._detail_label.pack(anchor="w", pady=(2, 0))

        # Place in top-right corner below the macOS menu bar.
        screen_w = self._window.winfo_screenwidth()
        initial_x = max(12, screen_w - 236)
        initial_y = 38
        self._window.geometry(f"+{initial_x}+{initial_y}")

        for widget in (
            self._window,
            card,
            top_row,
            self._dot_label,
            self._title_label,
            self._detail_label,
        ):
            widget.bind("<ButtonPress-1>", self._start_drag)
            widget.bind("<B1-Motion>", self._on_drag)

    @property
    def is_visible(self) -> bool:
        return self._visible and not self._destroyed

    def _start_drag(self, event: tk.Event) -> None:
        self._drag_offset_x = event.x_root - self._window.winfo_x()
        self._drag_offset_y = event.y_root - self._window.winfo_y()

    def _on_drag(self, event: tk.Event) -> None:
        if self._destroyed:
            return
        new_x = event.x_root - self._drag_offset_x
        new_y = event.y_root - self._drag_offset_y
        self._window.geometry(f"+{new_x}+{new_y}")

    def _schedule_pulse(self) -> None:
        if self._destroyed or not self._visible:
            return
        self._pulse_on = not self._pulse_on
        dot_color = NEON_GREEN if self._pulse_on else "#1B4D3A"
        self._dot_label.configure(fg=dot_color)
        self._pulse_after_id = self._window.after(650, self._schedule_pulse)

    def _cancel_pulse(self) -> None:
        if self._pulse_after_id is not None:
            try:
                self._window.after_cancel(self._pulse_after_id)
            except Exception:
                pass
            self._pulse_after_id = None

    def show(self, status: StreamStatus) -> None:
        if self._destroyed:
            return
        self.update_status(status)
        if not self._visible:
            self._visible = True
            self._window.deiconify()
            self._window.lift()
            self._window.attributes("-topmost", True)
            self._schedule_pulse()

    def update_status(self, status: StreamStatus) -> None:
        if self._destroyed:
            return
        profile = QUALITY_PROFILES.get(status.quality, QUALITY_PROFILES["medium"])
        res_label = f"{profile.max_height}p"
        ip_suffix = f" • {status.client_ip}" if status.client_ip else ""
        fps_text = f"{int(round(status.fps_sent))} FPS"
        self._detail_label.configure(text=f"{fps_text} • {res_label}{ip_suffix}")

    def hide(self) -> None:
        if self._destroyed:
            return
        self._visible = False
        self._cancel_pulse()
        self._window.withdraw()

    def destroy(self) -> None:
        if self._destroyed:
            return
        self._destroyed = True
        self._visible = False
        self._cancel_pulse()
        try:
            self._window.destroy()
        except Exception:
            pass
