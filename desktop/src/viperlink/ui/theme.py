"""Dark/neon color palette and Aqua-compatible custom widgets for macOS Tkinter."""

from __future__ import annotations

from collections.abc import Callable
import tkinter as tk

# Palette
BG_MAIN = "#0B0F14"
BG_SURFACE = "#121821"
BG_ELEVATED = "#192230"
BORDER_SUBTLE = "#253244"

TEXT_PRIMARY = "#F1F5F9"
TEXT_SECONDARY = "#94A3B8"
TEXT_MUTED = "#64748B"

NEON_GREEN = "#00FF9C"
NEON_CYAN = "#00E5FF"
NEON_RED = "#FF3B6B"
NEON_AMBER = "#FFB020"

DARK_ON_NEON = "#06110D"
QR_LIGHT_BG = "#F4F7FA"

# Fonts (macOS-friendly fallbacks)
FONT_FAMILY = "SF Pro Display"
FONT_MONO = "Menlo"


class NeonButton(tk.Frame):
    """Custom dark/neon button compatible with macOS Aqua Tk rendering.

    Standard ``tk.Button`` ignores background colors on macOS Aqua; using a
    bordered ``Frame`` + ``Label`` keeps dark/neon styling crisp and responsive.
    """

    def __init__(
        self,
        parent: tk.Misc,
        text: str,
        command: Callable[[], None] | None = None,
        *,
        bg: str = BG_ELEVATED,
        fg: str = TEXT_PRIMARY,
        border_color: str = BORDER_SUBTLE,
        hover_bg: str | None = None,
        hover_fg: str | None = None,
        hover_border: str | None = None,
        font: tuple[str, int, str] = (FONT_FAMILY, 11, "bold"),
        padx: int = 14,
        pady: int = 8,
        border_width: int = 1,
    ) -> None:
        super().__init__(
            parent,
            bg=border_color,
            highlightthickness=0,
            bd=0,
            cursor="pointinghand",
        )
        self._command = command
        self._enabled = True

        self._bg = bg
        self._fg = fg
        self._border = border_color
        self._hover_bg = hover_bg or bg
        self._hover_fg = hover_fg or fg
        self._hover_border = hover_border or border_color

        self._inner = tk.Label(
            self,
            text=text,
            bg=bg,
            fg=fg,
            font=font,
            padx=padx,
            pady=pady,
            cursor="pointinghand",
        )
        self._inner.pack(padx=border_width, pady=border_width, fill=tk.BOTH, expand=True)

        for widget in (self, self._inner):
            widget.bind("<Enter>", self._on_enter)
            widget.bind("<Leave>", self._on_leave)
            widget.bind("<Button-1>", self._on_click)

    def _on_enter(self, _event: tk.Event) -> None:
        if not self._enabled:
            return
        self.configure(bg=self._hover_border)
        self._inner.configure(bg=self._hover_bg, fg=self._hover_fg)

    def _on_leave(self, _event: tk.Event) -> None:
        if not self._enabled:
            return
        self.configure(bg=self._border)
        self._inner.configure(bg=self._bg, fg=self._fg)

    def _on_click(self, _event: tk.Event) -> None:
        if self._enabled and self._command is not None:
            self._command()

    def set_text(self, text: str) -> None:
        self._inner.configure(text=text)

    def set_colors(
        self,
        *,
        bg: str,
        fg: str,
        border_color: str,
        hover_bg: str | None = None,
        hover_fg: str | None = None,
        hover_border: str | None = None,
    ) -> None:
        self._bg = bg
        self._fg = fg
        self._border = border_color
        self._hover_bg = hover_bg or bg
        self._hover_fg = hover_fg or fg
        self._hover_border = hover_border or border_color
        if self._enabled:
            self.configure(bg=border_color)
            self._inner.configure(bg=bg, fg=fg)

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = enabled
        cursor = "pointinghand" if enabled else "arrow"
        self.configure(cursor=cursor)
        self._inner.configure(cursor=cursor)
        if enabled:
            self.configure(bg=self._border)
            self._inner.configure(bg=self._bg, fg=self._fg)
        else:
            self.configure(bg=BORDER_SUBTLE)
            self._inner.configure(bg=BG_SURFACE, fg=TEXT_MUTED)
