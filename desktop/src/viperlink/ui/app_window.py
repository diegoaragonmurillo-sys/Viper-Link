"""Main dark/neon Tkinter window for the ViperLink macOS desktop server."""

from __future__ import annotations

import subprocess
import sys
import threading
import tkinter as tk
from tkinter import messagebox, ttk

from PIL import ImageTk

from viperlink.capture.base import MonitorInfo, ScreenCapturer
from viperlink.capture.mss_capturer import (
    MssScreenCapturer,
    has_macos_screen_recording_permission,
    request_macos_screen_recording_permission,
)
from viperlink.config import (
    DEFAULT_PORT,
    DEFAULT_QUALITY,
    PROTOCOL_VERSION,
    QUALITY_PROFILES,
    QualityName,
    detect_lan_ips,
    get_preferred_lan_ip,
)
from viperlink.encoding.base import FrameEncoder
from viperlink.encoding.jpeg_encoder import JpegFrameEncoder
from viperlink.transport.base import StreamStatus

from .controller import DesktopServerController, SessionInfo
from .live_indicator import LiveIndicatorWindow
from .qr_render import generate_qr_pil_image
from .theme import (
    BG_ELEVATED,
    BG_MAIN,
    BG_SURFACE,
    BORDER_SUBTLE,
    DARK_ON_NEON,
    FONT_FAMILY,
    FONT_MONO,
    NEON_AMBER,
    NEON_CYAN,
    NEON_GREEN,
    NEON_RED,
    QR_LIGHT_BG,
    TEXT_MUTED,
    TEXT_PRIMARY,
    TEXT_SECONDARY,
    NeonButton,
)

MACOS_SCREEN_RECORDING_URL = (
    "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture"
)
QR_SIZE_PX = 220


def _format_exception(exc: BaseException) -> str:
    """Return exception type plus message when available (never blank)."""
    exc_type = type(exc).__name__
    detail = str(exc).strip()
    return f"{exc_type}: {detail}" if detail else exc_type


def open_macos_screen_recording_settings() -> None:
    """Open macOS System Settings directly on Screen Recording privacy pane."""
    if sys.platform != "darwin":
        return
    try:
        request_macos_screen_recording_permission()
    except Exception:
        pass
    try:
        subprocess.Popen(["open", MACOS_SCREEN_RECORDING_URL])
    except Exception:
        pass


class ViperLinkApp:
    """Desktop GUI managing the QR session, quality selector, and live indicator."""

    def __init__(
        self,
        root: tk.Tk,
        *,
        capturer: ScreenCapturer | None = None,
        encoder: FrameEncoder | None = None,
        default_port: int = DEFAULT_PORT,
        default_quality: QualityName = DEFAULT_QUALITY,
    ) -> None:
        self.root = root
        self._owns_capturer = capturer is None
        self._capturer: ScreenCapturer = capturer or MssScreenCapturer()
        self._encoder: FrameEncoder = encoder or JpegFrameEncoder()

        self._controller = DesktopServerController(
            self._capturer,
            self._encoder,
            on_status_change=self._on_status_from_bg,
        )
        self._indicator = LiveIndicatorWindow(self.root)

        self._selected_quality: QualityName = default_quality
        self._show_token = False
        self._current_session: SessionInfo | None = None
        self._qr_photo: ImageTk.PhotoImage | None = None
        self._monitors: list[MonitorInfo] = []
        self._poll_after_id: str | None = None
        self._closed = False
        self._status_lock = threading.Lock()
        self._pending_status: StreamStatus | None = None

        self._ip_var = tk.StringVar(value=get_preferred_lan_ip())
        self._port_var = tk.StringVar(value=str(default_port))
        self._monitor_var = tk.StringVar(value="")
        self._token_var = tk.StringVar(value="—")
        self._error_var = tk.StringVar(value="")
        self._status_badge_var = tk.StringVar(value="DETENIDO")
        self._client_var = tk.StringVar(value="Ninguno")
        self._fps_var = tk.StringVar(value="0 FPS")
        self._dropped_var = tk.StringVar(value="0")

        self._configure_window()
        self._configure_ttk_styles()
        self._build_layout()
        self._refresh_monitors()
        self._refresh_lan_ips()
        self._update_permission_banner()
        self._update_quality_buttons()

        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self._schedule_poll()

    def _configure_window(self) -> None:
        self.root.title("ViperLink — Proyección LAN (macOS)")
        self.root.geometry("800x610")
        self.root.minsize(740, 560)
        self.root.configure(bg=BG_MAIN)

    def _configure_ttk_styles(self) -> None:
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure(
            "Viper.TCombobox",
            fieldbackground=BG_ELEVATED,
            background=BG_ELEVATED,
            foreground=TEXT_PRIMARY,
            bordercolor=BORDER_SUBTLE,
            lightcolor=BG_ELEVATED,
            darkcolor=BG_ELEVATED,
            arrowcolor=NEON_CYAN,
            selectbackground=BG_ELEVATED,
            selectforeground=TEXT_PRIMARY,
            padding=4,
        )
        style.map(
            "Viper.TCombobox",
            fieldbackground=[
                ("disabled", BG_SURFACE),
                ("readonly", BG_ELEVATED),
                ("!disabled", BG_ELEVATED),
            ],
            background=[
                ("disabled", BG_SURFACE),
                ("active", "#212C3C"),
                ("readonly", BG_ELEVATED),
            ],
            foreground=[
                ("disabled", TEXT_SECONDARY),
                ("readonly", TEXT_PRIMARY),
                ("!disabled", TEXT_PRIMARY),
            ],
            selectbackground=[
                ("readonly", BG_ELEVATED),
                ("!disabled", BG_ELEVATED),
            ],
            selectforeground=[
                ("readonly", TEXT_PRIMARY),
                ("!disabled", TEXT_PRIMARY),
            ],
            arrowcolor=[
                ("disabled", TEXT_MUTED),
                ("!disabled", NEON_CYAN),
            ],
        )
        self.root.option_add("*TCombobox*Listbox.background", BG_ELEVATED)
        self.root.option_add("*TCombobox*Listbox.foreground", TEXT_PRIMARY)
        self.root.option_add("*TCombobox*Listbox.selectBackground", "#0D2C24")
        self.root.option_add("*TCombobox*Listbox.selectForeground", NEON_GREEN)

    def _build_layout(self) -> None:
        container = tk.Frame(self.root, bg=BG_MAIN, padx=22, pady=18)
        container.pack(fill=tk.BOTH, expand=True)

        # Header
        header = tk.Frame(container, bg=BG_MAIN)
        header.pack(fill=tk.X, pady=(0, 12))

        brand_frame = tk.Frame(header, bg=BG_MAIN)
        brand_frame.pack(side=tk.LEFT)

        tk.Label(
            brand_frame,
            text="VIPERLINK",
            bg=BG_MAIN,
            fg=NEON_GREEN,
            font=(FONT_FAMILY, 20, "bold"),
        ).pack(side=tk.LEFT)

        tk.Label(
            brand_frame,
            text=f"  Protocolo v{PROTOCOL_VERSION}",
            bg=BG_MAIN,
            fg=TEXT_SECONDARY,
            font=(FONT_FAMILY, 11),
        ).pack(side=tk.LEFT, pady=(4, 0))

        self._status_pill_frame = tk.Frame(
            header,
            bg=BORDER_SUBTLE,
            padx=1,
            pady=1,
        )
        self._status_pill_frame.pack(side=tk.RIGHT)

        self._status_pill = tk.Label(
            self._status_pill_frame,
            textvariable=self._status_badge_var,
            bg=BG_SURFACE,
            fg=TEXT_SECONDARY,
            font=(FONT_FAMILY, 10, "bold"),
            padx=12,
            pady=5,
        )
        self._status_pill.pack()

        # macOS Screen Recording permission banner
        self._perm_banner = tk.Frame(
            container,
            bg=NEON_AMBER,
            padx=1,
            pady=1,
        )
        perm_inner = tk.Frame(self._perm_banner, bg="#1F1A10", padx=14, pady=10)
        perm_inner.pack(fill=tk.X)

        perm_text_frame = tk.Frame(perm_inner, bg="#1F1A10")
        perm_text_frame.pack(side=tk.LEFT, fill=tk.X, expand=True)

        tk.Label(
            perm_text_frame,
            text="Permiso de Grabación de pantalla requerido en macOS",
            bg="#1F1A10",
            fg=NEON_AMBER,
            font=(FONT_FAMILY, 11, "bold"),
            anchor="w",
        ).pack(anchor="w")

        tk.Label(
            perm_text_frame,
            text=(
                "Ajustes del Sistema → Privacidad y seguridad → Grabación de pantalla "
                "(activa Terminal/Python y reinicia si es necesario)."
            ),
            bg="#1F1A10",
            fg=TEXT_PRIMARY,
            font=(FONT_FAMILY, 10),
            anchor="w",
            wraplength=460,
            justify=tk.LEFT,
        ).pack(anchor="w", pady=(2, 0))

        perm_actions = tk.Frame(perm_inner, bg="#1F1A10")
        perm_actions.pack(side=tk.RIGHT, padx=(10, 0))

        NeonButton(
            perm_actions,
            "Abrir Ajustes",
            command=self._handle_open_settings,
            bg=NEON_AMBER,
            fg=DARK_ON_NEON,
            border_color=NEON_AMBER,
            hover_bg="#FFC247",
            font=(FONT_FAMILY, 10, "bold"),
            padx=10,
            pady=5,
        ).pack(side=tk.LEFT, padx=(0, 6))

        NeonButton(
            perm_actions,
            "Comprobar",
            command=self._update_permission_banner,
            bg=BG_ELEVATED,
            fg=TEXT_PRIMARY,
            border_color=BORDER_SUBTLE,
            hover_border=NEON_CYAN,
            font=(FONT_FAMILY, 10, "bold"),
            padx=10,
            pady=5,
        ).pack(side=tk.LEFT)

        # Two-column body
        body = tk.Frame(container, bg=BG_MAIN)
        body.pack(fill=tk.BOTH, expand=True, pady=(8, 10))
        body.columnconfigure(0, weight=5)
        body.columnconfigure(1, weight=6)
        body.rowconfigure(0, weight=1)

        # Left column: QR & network metadata
        left_border = tk.Frame(body, bg=BORDER_SUBTLE, padx=1, pady=1)
        left_border.grid(row=0, column=0, sticky="nsew", padx=(0, 10))
        left_card = tk.Frame(left_border, bg=BG_SURFACE, padx=18, pady=16)
        left_card.pack(fill=tk.BOTH, expand=True)

        tk.Label(
            left_card,
            text="CONEXIÓN QR",
            bg=BG_SURFACE,
            fg=NEON_CYAN,
            font=(FONT_FAMILY, 10, "bold"),
        ).pack(anchor="w")

        qr_holder = tk.Frame(
            left_card,
            bg=QR_LIGHT_BG,
            width=QR_SIZE_PX + 12,
            height=QR_SIZE_PX + 12,
        )
        qr_holder.pack(pady=(12, 12))
        qr_holder.pack_propagate(False)

        self._qr_label = tk.Label(
            qr_holder,
            text="Inicia el servidor\npara generar el código QR",
            bg=BG_ELEVATED,
            fg=TEXT_SECONDARY,
            font=(FONT_FAMILY, 10),
            justify=tk.CENTER,
        )
        self._qr_label.pack(fill=tk.BOTH, expand=True, padx=6, pady=6)

        net_row = tk.Frame(left_card, bg=BG_SURFACE)
        net_row.pack(fill=tk.X, pady=(4, 6))

        ip_col = tk.Frame(net_row, bg=BG_SURFACE)
        ip_col.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 8))
        tk.Label(
            ip_col,
            text="IP local (WiFi)",
            bg=BG_SURFACE,
            fg=TEXT_SECONDARY,
            font=(FONT_FAMILY, 9),
        ).pack(anchor="w")
        self._ip_combo = ttk.Combobox(
            ip_col,
            textvariable=self._ip_var,
            state="readonly",
            style="Viper.TCombobox",
            font=(FONT_MONO, 10),
        )
        self._ip_combo.pack(fill=tk.X, pady=(2, 0))

        port_col = tk.Frame(net_row, bg=BG_SURFACE, width=82)
        port_col.pack(side=tk.RIGHT)
        tk.Label(
            port_col,
            text="Puerto",
            bg=BG_SURFACE,
            fg=TEXT_SECONDARY,
            font=(FONT_FAMILY, 9),
        ).pack(anchor="w")
        self._port_entry = tk.Entry(
            port_col,
            textvariable=self._port_var,
            bg=BG_ELEVATED,
            fg=TEXT_PRIMARY,
            insertbackground=NEON_GREEN,
            relief=tk.FLAT,
            highlightthickness=1,
            highlightbackground=BORDER_SUBTLE,
            highlightcolor=NEON_CYAN,
            font=(FONT_MONO, 10),
            width=8,
        )
        self._port_entry.pack(fill=tk.X, pady=(2, 0), ipady=3)

        # Token row (masked by default)
        tk.Label(
            left_card,
            text="Token de sesión",
            bg=BG_SURFACE,
            fg=TEXT_SECONDARY,
            font=(FONT_FAMILY, 9),
        ).pack(anchor="w", pady=(6, 2))

        token_row = tk.Frame(left_card, bg=BG_SURFACE)
        token_row.pack(fill=tk.X)

        token_box = tk.Label(
            token_row,
            textvariable=self._token_var,
            bg=BG_ELEVATED,
            fg=TEXT_PRIMARY,
            font=(FONT_MONO, 9),
            anchor="w",
            padx=8,
            pady=5,
        )
        token_box.pack(side=tk.LEFT, fill=tk.X, expand=True)

        self._toggle_token_btn = NeonButton(
            token_row,
            "Ver",
            command=self._toggle_token_visibility,
            bg=BG_ELEVATED,
            fg=TEXT_PRIMARY,
            border_color=BORDER_SUBTLE,
            hover_border=NEON_CYAN,
            font=(FONT_FAMILY, 9, "bold"),
            padx=8,
            pady=4,
        )
        self._toggle_token_btn.pack(side=tk.LEFT, padx=(6, 0))

        self._copy_token_btn = NeonButton(
            token_row,
            "Copiar",
            command=self._copy_token,
            bg=BG_ELEVATED,
            fg=TEXT_PRIMARY,
            border_color=BORDER_SUBTLE,
            hover_border=NEON_GREEN,
            font=(FONT_FAMILY, 9, "bold"),
            padx=8,
            pady=4,
        )
        self._copy_token_btn.pack(side=tk.LEFT, padx=(6, 0))

        # Right column: controls & telemetry
        right_border = tk.Frame(body, bg=BORDER_SUBTLE, padx=1, pady=1)
        right_border.grid(row=0, column=1, sticky="nsew", padx=(10, 0))
        right_card = tk.Frame(right_border, bg=BG_SURFACE, padx=18, pady=16)
        right_card.pack(fill=tk.BOTH, expand=True)

        tk.Label(
            right_card,
            text="CONTROLES",
            bg=BG_SURFACE,
            fg=NEON_CYAN,
            font=(FONT_FAMILY, 10, "bold"),
        ).pack(anchor="w")

        # Monitor selector
        tk.Label(
            right_card,
            text="Pantalla a proyectar",
            bg=BG_SURFACE,
            fg=TEXT_SECONDARY,
            font=(FONT_FAMILY, 9),
        ).pack(anchor="w", pady=(12, 2))

        self._monitor_combo = ttk.Combobox(
            right_card,
            textvariable=self._monitor_var,
            state="readonly",
            style="Viper.TCombobox",
            font=(FONT_FAMILY, 10),
        )
        self._monitor_combo.pack(fill=tk.X)
        self._monitor_combo.bind("<<ComboboxSelected>>", self._on_monitor_changed)

        # Quality selector
        tk.Label(
            right_card,
            text="Calidad de video",
            bg=BG_SURFACE,
            fg=TEXT_SECONDARY,
            font=(FONT_FAMILY, 9),
        ).pack(anchor="w", pady=(14, 4))

        q_row = tk.Frame(right_card, bg=BG_SURFACE)
        q_row.pack(fill=tk.X)
        q_row.columnconfigure((0, 1, 2), weight=1)

        self._quality_buttons: dict[QualityName, NeonButton] = {}
        labels: list[tuple[QualityName, str]] = [
            ("low", "Baja\n480p • 15 FPS"),
            ("medium", "Media\n720p • 20 FPS"),
            ("high", "Alta\n1080p • 20 FPS"),
        ]
        for col_idx, (q_name, label_text) in enumerate(labels):
            btn = NeonButton(
                q_row,
                label_text,
                command=lambda q=q_name: self._select_quality(q),
                font=(FONT_FAMILY, 9, "bold"),
                padx=6,
                pady=8,
            )
            pad_left = 0 if col_idx == 0 else 4
            pad_right = 0 if col_idx == 2 else 4
            btn.grid(row=0, column=col_idx, sticky="ew", padx=(pad_left, pad_right))
            self._quality_buttons[q_name] = btn

        # Primary Start / Stop CTA
        self._start_stop_btn = NeonButton(
            right_card,
            "▶  Iniciar servidor",
            command=self._toggle_server,
            bg=NEON_GREEN,
            fg=DARK_ON_NEON,
            border_color=NEON_GREEN,
            hover_bg="#2DFFAC",
            font=(FONT_FAMILY, 12, "bold"),
            padx=16,
            pady=11,
        )
        self._start_stop_btn.pack(fill=tk.X, pady=(18, 16))

        # Telemetry panel
        tk.Label(
            right_card,
            text="TELEMETRÍA EN VIVO",
            bg=BG_SURFACE,
            fg=NEON_CYAN,
            font=(FONT_FAMILY, 10, "bold"),
        ).pack(anchor="w", pady=(2, 8))

        stats_frame = tk.Frame(right_card, bg=BG_ELEVATED, padx=14, pady=12)
        stats_frame.pack(fill=tk.X)

        self._add_stat_row(stats_frame, "Cliente conectado:", self._client_var, 0)
        self._add_stat_row(stats_frame, "FPS enviados:", self._fps_var, 1)
        self._add_stat_row(stats_frame, "Cuadros descartados:", self._dropped_var, 2)

        self._error_label = tk.Label(
            right_card,
            textvariable=self._error_var,
            bg=BG_SURFACE,
            fg=NEON_RED,
            font=(FONT_FAMILY, 9),
            wraplength=320,
            justify=tk.LEFT,
            anchor="w",
        )
        self._error_label.pack(fill=tk.X, pady=(10, 0))

        # Footer security notice
        tk.Label(
            container,
            text=(
                "Red local ws:// sin cifrado • Solo 1 cliente simultáneo • "
                "Token aleatorio nuevo en cada sesión"
            ),
            bg=BG_MAIN,
            fg=TEXT_MUTED,
            font=(FONT_FAMILY, 9),
        ).pack(anchor="center")

    def _add_stat_row(
        self, parent: tk.Frame, title: str, variable: tk.StringVar, row: int
    ) -> None:
        tk.Label(
            parent,
            text=title,
            bg=BG_ELEVATED,
            fg=TEXT_SECONDARY,
            font=(FONT_FAMILY, 10),
        ).grid(row=row, column=0, sticky="w", pady=3)
        tk.Label(
            parent,
            textvariable=variable,
            bg=BG_ELEVATED,
            fg=TEXT_PRIMARY,
            font=(FONT_MONO, 10, "bold"),
        ).grid(row=row, column=1, sticky="e", pady=3)
        parent.columnconfigure(1, weight=1)

    def _refresh_lan_ips(self) -> None:
        ips = detect_lan_ips()
        if not ips:
            ips = ["127.0.0.1"]
        self._ip_combo["values"] = ips
        if self._ip_var.get() not in ips:
            self._ip_var.set(ips[0])

    def _refresh_monitors(self) -> None:
        try:
            self._monitors = self._capturer.list_monitors()
        except Exception:
            self._monitors = [
                MonitorInfo(1, "Pantalla principal", 1280, 720, 0, 0)
            ]
        names = [m.name for m in self._monitors]
        self._monitor_combo["values"] = names
        if names:
            self._monitor_var.set(names[0])

    def _selected_monitor_index(self) -> int:
        current = self._monitor_var.get()
        for mon in self._monitors:
            if mon.name == current:
                return mon.index
        return 1

    def _handle_open_settings(self) -> None:
        open_macos_screen_recording_settings()

    def _update_permission_banner(self) -> None:
        if sys.platform == "darwin" and not has_macos_screen_recording_permission():
            self._perm_banner.pack(fill=tk.X, pady=(0, 8), after=self._status_pill_frame.master)
        else:
            self._perm_banner.pack_forget()

    def _update_quality_buttons(self) -> None:
        for q_name, btn in self._quality_buttons.items():
            if q_name == self._selected_quality:
                btn.set_colors(
                    bg="#0D2C24",
                    fg=NEON_GREEN,
                    border_color=NEON_GREEN,
                    hover_bg="#123A30",
                    hover_fg=NEON_GREEN,
                    hover_border=NEON_GREEN,
                )
            else:
                btn.set_colors(
                    bg=BG_ELEVATED,
                    fg=TEXT_SECONDARY,
                    border_color=BORDER_SUBTLE,
                    hover_bg="#212C3C",
                    hover_fg=TEXT_PRIMARY,
                    hover_border=NEON_CYAN,
                )

    def _select_quality(self, quality: QualityName) -> None:
        self._selected_quality = quality
        self._update_quality_buttons()
        self._controller.set_quality(quality)

    def _on_monitor_changed(self, _event: tk.Event) -> None:
        self._controller.set_monitor_index(self._selected_monitor_index())

    def _render_token(self) -> None:
        if self._current_session is None:
            self._token_var.set("—")
            return
        if self._show_token:
            self._token_var.set(self._current_session.token)
        else:
            self._token_var.set("•" * 18)

    def _toggle_token_visibility(self) -> None:
        self._show_token = not self._show_token
        self._toggle_token_btn.set_text("Ocultar" if self._show_token else "Ver")
        self._render_token()

    def _copy_token(self) -> None:
        if self._current_session is None:
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(self._current_session.token)
        self._copy_token_btn.set_text("Copiado")
        self.root.after(
            1200,
            lambda: self._copy_token_btn.set_text("Copiar")
            if not self._closed
            else None,
        )

    def _render_qr(self, uri: str | None) -> None:
        if not uri:
            self._qr_photo = None
            self._qr_label.configure(
                image="",
                text="Inicia el servidor\npara generar el código QR",
                bg=BG_ELEVATED,
                fg=TEXT_SECONDARY,
            )
            return
        pil_img = generate_qr_pil_image(uri, size_px=QR_SIZE_PX)
        self._qr_photo = ImageTk.PhotoImage(pil_img)
        self._qr_label.configure(image=self._qr_photo, text="", bg=QR_LIGHT_BG)

    def _toggle_server(self) -> None:
        if self._controller.is_running:
            self._stop_server()
        else:
            self._start_server()

    def _start_server(self) -> None:
        self._error_var.set("")
        if sys.platform == "darwin" and not has_macos_screen_recording_permission():
            self._update_permission_banner()
            open_settings = messagebox.askyesno(
                "Permiso requerido en macOS",
                "Falta el permiso de Grabación de pantalla en macOS.\n\n"
                "Ve a Ajustes del Sistema → Privacidad y seguridad → "
                "Grabación de pantalla, activa Terminal/Python y reinicia la app.\n\n"
                "¿Quieres abrir Ajustes del Sistema ahora?",
                parent=self.root,
            )
            if open_settings:
                open_macos_screen_recording_settings()
            return

        ip = self._ip_var.get().strip()
        try:
            port = int(self._port_var.get().strip())
        except ValueError:
            self._error_var.set("Puerto inválido. Usa un número entre 1024 y 65535.")
            return

        try:
            session = self._controller.start(
                ip=ip,
                port=port,
                quality=self._selected_quality,
                monitor_index=self._selected_monitor_index(),
            )
        except Exception as exc:
            with self._status_lock:
                self._pending_status = None
            self._controller.stop()
            self._reset_stopped_ui()
            self._error_var.set(f"No se pudo iniciar el servidor ({_format_exception(exc)})")
            return

        self._current_session = session
        self._port_var.set(str(session.port))
        self._render_token()
        self._render_qr(session.qr_uri)
        self._start_stop_btn.set_text("■  Detener servidor")
        self._start_stop_btn.set_colors(
            bg=NEON_RED,
            fg=TEXT_PRIMARY,
            border_color=NEON_RED,
            hover_bg="#FF5B83",
        )
        self._ip_combo.configure(state="disabled")
        self._port_entry.configure(state="disabled")
        self.apply_status(self._controller.get_status())

    def _reset_stopped_ui(self) -> None:
        """Reset all visual controls and status badge to the stopped state."""
        self._current_session = None
        self._render_token()
        self._render_qr(None)
        self._indicator.hide()
        self._start_stop_btn.set_text("▶  Iniciar servidor")
        self._start_stop_btn.set_colors(
            bg=NEON_GREEN,
            fg=DARK_ON_NEON,
            border_color=NEON_GREEN,
            hover_bg="#2DFFAC",
        )
        self._ip_combo.configure(state="readonly")
        self._port_entry.configure(state="normal")
        self.apply_status(self._controller.get_status())

    def _stop_server(self) -> None:
        with self._status_lock:
            self._pending_status = None
        self._controller.stop()
        self._reset_stopped_ui()

    def _on_status_from_bg(self, status: StreamStatus) -> None:
        """Store background status without touching Tk widgets from another thread.

        On macOS Aqua, calling ``root.after`` from a worker thread can deadlock
        when the main thread is waiting on ``controller.start()``.
        """
        if self._closed:
            return
        with self._status_lock:
            self._pending_status = status

    def apply_status(self, status: StreamStatus) -> None:
        """Update UI labels, quality highlight, and floating indicator safely."""
        if self._closed:
            return

        if status.quality in QUALITY_PROFILES and status.quality != self._selected_quality:
            self._selected_quality = status.quality
            self._update_quality_buttons()

        if status.client_connected:
            self._status_badge_var.set("● TRANSMITIENDO EN VIVO")
            self._status_pill.configure(fg=NEON_GREEN, bg="#0D2C24")
            self._status_pill_frame.configure(bg=NEON_GREEN)
            self._client_var.set(status.client_ip or "Conectado")
            self._indicator.show(status)
        elif status.running:
            self._status_badge_var.set("ESPERANDO CELULAR")
            self._status_pill.configure(fg=NEON_CYAN, bg="#0D2230")
            self._status_pill_frame.configure(bg=NEON_CYAN)
            self._client_var.set("Ninguno")
            self._indicator.hide()
        else:
            self._status_badge_var.set("DETENIDO")
            self._status_pill.configure(fg=TEXT_SECONDARY, bg=BG_SURFACE)
            self._status_pill_frame.configure(bg=BORDER_SUBTLE)
            self._client_var.set("Ninguno")
            self._indicator.hide()

        self._fps_var.set(f"{int(round(status.fps_sent))} FPS")
        self._dropped_var.set(str(status.frames_dropped))
        if status.last_error:
            self._error_var.set(status.last_error)

    def _schedule_poll(self) -> None:
        if self._closed:
            return
        with self._status_lock:
            pending = self._pending_status
            self._pending_status = None
        if pending is not None:
            self.apply_status(pending)
        elif self._controller.is_running:
            self.apply_status(self._controller.get_status())
        self._poll_after_id = self.root.after(150, self._schedule_poll)

    def on_close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._poll_after_id is not None:
            try:
                self.root.after_cancel(self._poll_after_id)
            except Exception:
                pass
            self._poll_after_id = None
        self._controller.stop()
        self._indicator.destroy()
        if self._owns_capturer:
            self._capturer.close()
        try:
            self.root.destroy()
        except Exception:
            pass


def run_app(
    *,
    port: int = DEFAULT_PORT,
    quality: QualityName = DEFAULT_QUALITY,
) -> int:
    """Launch the ViperLink Tkinter desktop application."""
    root = tk.Tk()
    ViperLinkApp(root, default_port=port, default_quality=quality)
    root.mainloop()
    return 0
