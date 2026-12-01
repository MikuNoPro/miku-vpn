"""Miku VPN (ROG x Hatsune Miku Edition) — Optimized English Glassmorphism Gaming UI."""

from __future__ import annotations

import atexit
import datetime
import queue
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext, ttk
import webbrowser
from collections import deque
from typing import Deque, Dict, List, Optional, Tuple

try:
    import pystray
    HAS_TRAY = True
except Exception:
    HAS_TRAY = False

from core.auto_features import (
    AutoGameMonitor,
    GlobalHotkeyListener,
    SpeedtestResult,
    UpdateCheckResult,
    check_github_update,
    get_startup_enabled,
    run_quick_speedtest,
    set_startup_enabled,
)
from core.config import (
    APP_NAME,
    APP_VERSION,
    DEFAULT_GAMING_NODES,
    DOH_PROVIDERS,
    AppConfig,
)
from core.country_servers import (
    COUNTRIES,
    COUNTRY_MAP,
    CountryRelay,
    PublicIPInfo,
    check_public_ip,
    fetch_verified_country_relays,
    parse_proxy_uri,
)
from core.dpi_proxy import DPIBypassProxy
from core.full_tunnel import FullTunnelEngine
from core.game_optimizer import (
    apply_low_latency_tcp_tweaks,
    boost_running_game_processes,
    check_optimization_status,
    enable_high_performance_power,
    is_admin,
    relaunch_as_admin,
    restore_network_defaults,
    set_fast_gaming_dns,
)
from core.ping_monitor import (
    NodePingResult,
    SteamCheckResult,
    benchmark_all_nodes,
    measure_node,
    pick_fastest_under_target,
    verify_steam_access,
)
from core.win_proxy import (
    enable_global_proxy,
    enable_pac_proxy,
    flush_windows_dns,
    restore_proxy,
)
from ui.bg_helper import BackgroundRenderer, create_tray_icon_image
from ui.widgets import (
    ACCENT_AMBER,
    ACCENT_BLUE,
    ACCENT_BLUE_HOVER,
    ACCENT_GREEN,
    ACCENT_GREEN_HOVER,
    ACCENT_RED,
    BG_CARD,
    BG_CARD_ALT,
    BG_INPUT,
    BG_MAIN,
    BG_SIDEBAR,
    BORDER_GLOW,
    BORDER_SUBTLE,
    MIKU_TEAL,
    MIKU_TEAL_DARK,
    MIKU_TEAL_HOVER,
    ROG_PINK,
    ROG_PINK_HOVER,
    TEXT_MUTED,
    TEXT_PRIMARY,
    TEXT_SECONDARY,
    RoundedButton,
)


def format_speed(bps: float) -> str:
    if bps < 1024:
        return f"{bps:.0f} B/s"
    if bps < 1024 * 1024:
        return f"{bps / 1024:.1f} KB/s"
    return f"{bps / (1024 * 1024):.2f} MB/s"


class GeiVpnApp:
    """Miku VPN (ROG x Hatsune Miku Edition) — Ultra-lightweight English Desktop UI."""

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title(f"{APP_NAME} v{APP_VERSION} — ROG Edition • Steam Unblock & Gaming <75ms")
        self.root.geometry("1120x720")
        self.root.minsize(1000, 650)
        self.root.configure(bg=BG_MAIN)

        self.config = AppConfig.load()
        self.log_queue: queue.Queue[tuple[str, str, str]] = queue.Queue()

        self.proxy = DPIBypassProxy(self.config, log_callback=self.enqueue_log)
        self.full_tunnel = FullTunnelEngine(self.config, log_callback=self.enqueue_log)

        self.connected = False
        self.connecting = False
        self.connected_since: Optional[float] = None
        self.ping_history: Deque[Optional[float]] = deque(maxlen=42)
        self.current_node: Dict = DEFAULT_GAMING_NODES[0]
        self.node_results: List[NodePingResult] = []
        self.country_relays_cache: Dict[str, List[CountryRelay]] = {}
        self._stop_monitors = threading.Event()

        # Frosted glass wallpaper renderer (supports custom wallpaper + blur/darkness sliders)
        self.bg_renderer = BackgroundRenderer(
            self.config.custom_wallpaper_path or "bg_miku.jpg",
            blur_radius=self.config.bg_blur_radius,
            card_blur_radius=10.0,
            overlay_alpha=self.config.bg_overlay_alpha,
            card_overlay_alpha=0.74,
        )
        self._tray_icon = None
        self.auto_game_monitor = AutoGameMonitor(
            on_game_detected=self._on_game_launched_bg,
            is_enabled=lambda: self.config.auto_game_detect,
        )
        self.hotkey_listener = GlobalHotkeyListener(
            on_trigger=lambda: self._ui_call(self._on_global_hotkey),
            is_enabled=lambda: self.config.global_hotkey_enabled,
        )
        self._bg_labels: Dict[
            str,
            Tuple[
                tk.Label,
                tk.Widget,
                bool,
                Optional[Tuple[int, int, int]],
                Optional[Tuple[int, int, int]],
            ],
        ] = {}
        self._last_slice_geom: Dict[str, Tuple[int, int, int, int]] = {}
        self._resize_job: Optional[str] = None
        self._power_bg_photo = None
        self._ping_bg_photo = None
        self._power_hover = False
        self._ring_angle = 0
        self._arc1_id: Optional[int] = None
        self._arc2_id: Optional[int] = None

        atexit.register(restore_proxy)
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

        self._setup_styles()
        self._build_layout()
        self._show_tab("dashboard")
        self.root.bind("<Configure>", self._on_root_configure)
        self.root.after(45, self._update_backgrounds)

        self.enqueue_log(f"{APP_NAME} v{APP_VERSION} (ROG x Hatsune Miku Edition) ready.", "SUCCESS")
        self._start_ping_thread()
        self._tick_ui()
        self._animate_power_ring()
        self.root.after(150, self._start_initial_workers)

    def _start_initial_workers(self) -> None:
        self.auto_game_monitor.start()
        self.hotkey_listener.start()
        self._start_tray_icon()
        threading.Thread(target=self._run_node_benchmark_bg, daemon=True).start()
        threading.Thread(target=self._check_public_ip_bg, daemon=True).start()
        threading.Thread(target=self._prewarm_popular_countries_bg, daemon=True).start()
        threading.Thread(target=self._check_updates_bg, args=(True,), daemon=True).start()

    def _ui_call(self, fn) -> None:
        if self._stop_monitors.is_set():
            return
        try:
            self.root.after(0, fn)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # STYLES & LAYOUT
    # ------------------------------------------------------------------
    def _setup_styles(self) -> None:
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass

        style.configure(
            "Dark.Treeview",
            background=BG_CARD,
            foreground=TEXT_PRIMARY,
            fieldbackground=BG_CARD,
            borderwidth=0,
            rowheight=32,
            font=("Segoe UI", 9),
        )
        style.configure(
            "Dark.Treeview.Heading",
            background="#121E33",
            foreground=MIKU_TEAL,
            borderwidth=0,
            relief="flat",
            font=("Segoe UI Semibold", 9),
        )
        style.map(
            "Dark.Treeview",
            background=[("selected", MIKU_TEAL_DARK)],
            foreground=[("selected", TEXT_PRIMARY)],
        )

        style.configure(
            "Miku.TCombobox",
            fieldbackground=BG_INPUT,
            background="#16243D",
            foreground=TEXT_PRIMARY,
            arrowcolor=MIKU_TEAL,
            bordercolor=BORDER_SUBTLE,
            lightcolor=BORDER_SUBTLE,
            darkcolor=BORDER_SUBTLE,
            padding=5,
        )
        style.map(
            "Miku.TCombobox",
            fieldbackground=[("readonly", BG_INPUT)],
            foreground=[("readonly", TEXT_PRIMARY)],
            selectbackground=[("readonly", BG_INPUT)],
            selectforeground=[("readonly", TEXT_PRIMARY)],
        )

    def _build_layout(self) -> None:
        # Left Glass Sidebar
        self.sidebar = tk.Frame(self.root, bg=BG_SIDEBAR, width=228)
        self.sidebar.pack(side=tk.LEFT, fill=tk.Y)
        self.sidebar.pack_propagate(False)

        # ROG x Miku Brand Header
        brand = tk.Frame(self.sidebar, bg=BG_SIDEBAR, pady=22, padx=18)
        brand.pack(fill=tk.X)

        top_brand = tk.Frame(brand, bg=BG_SIDEBAR)
        top_brand.pack(fill=tk.X)
        tk.Label(
            top_brand,
            text="⚡ MIKU VPN",
            font=("Segoe UI Black", 17),
            fg=MIKU_TEAL,
            bg=BG_SIDEBAR,
        ).pack(side=tk.LEFT)
        tk.Label(
            top_brand,
            text="01",
            font=("Segoe UI Black", 9),
            fg=TEXT_PRIMARY,
            bg=ROG_PINK,
            padx=6,
            pady=1,
        ).pack(side=tk.LEFT, padx=(8, 0), pady=(4, 0))

        tk.Label(
            brand,
            text=f"ROG EDITION  •  v{APP_VERSION}",
            font=("Segoe UI Semibold", 8),
            fg=TEXT_MUTED,
            bg=BG_SIDEBAR,
        ).pack(anchor="w", pady=(3, 0))

        # Dual neon divider line (Miku Teal + ROG Pink)
        div = tk.Frame(self.sidebar, bg=BG_SIDEBAR, height=2)
        div.pack(fill=tk.X, padx=16, pady=(0, 14))
        tk.Frame(div, bg=MIKU_TEAL, height=2).pack(side=tk.LEFT, fill=tk.X, expand=True)
        tk.Frame(div, bg=ROG_PINK, height=2, width=48).pack(side=tk.RIGHT)

        # Navigation items
        self.nav_rows: Dict[str, Tuple[tk.Frame, tk.Frame, tk.Button]] = {}
        nav_items = [
            ("dashboard", "⚡   Dashboard"),
            ("nodes", "🌍   Regions & Ping"),
            ("optimize", "🚀   Game Optimizer"),
            ("steam", "🎮   Steam & Bypass"),
            ("settings", "⚙   Settings"),
            ("logs", "📜   System Logs"),
        ]
        for key, label in nav_items:
            row = tk.Frame(self.sidebar, bg=BG_SIDEBAR)
            row.pack(fill=tk.X, padx=12, pady=4)
            bar = tk.Frame(row, bg=BG_SIDEBAR, width=4)
            bar.pack(side=tk.LEFT, fill=tk.Y)
            btn = tk.Button(
                row,
                text=label,
                anchor="w",
                font=("Segoe UI Semibold", 10),
                fg=TEXT_MUTED,
                bg=BG_SIDEBAR,
                activebackground=BG_CARD_ALT,
                activeforeground=TEXT_PRIMARY,
                bd=0,
                padx=14,
                pady=11,
                cursor="hand2",
                command=lambda k=key: self._show_tab(k),
            )
            btn.pack(side=tk.LEFT, fill=tk.X, expand=True)
            btn.bind("<Enter>", lambda _e, b=btn, k=key: self._on_nav_hover(k, b, True))
            btn.bind("<Leave>", lambda _e, b=btn, k=key: self._on_nav_hover(k, b, False))
            self.nav_rows[key] = (row, bar, btn)

        self._active_tab = "dashboard"

        # Bottom Live Status Card
        bottom_box = tk.Frame(
            self.sidebar, bg=BG_CARD, padx=14, pady=12,
            highlightthickness=1, highlightbackground=BORDER_GLOW
        )
        bottom_box.pack(side=tk.BOTTOM, fill=tk.X, padx=14, pady=16)

        self.lbl_side_status = tk.Label(
            bottom_box,
            text="●  DISCONNECTED",
            font=("Segoe UI Bold", 9),
            fg=TEXT_MUTED,
            bg=BG_CARD,
        )
        self.lbl_side_status.pack(anchor="w")
        self.lbl_side_mode = tk.Label(
            bottom_box,
            text="Mode: DPI Bypass + DoH",
            font=("Segoe UI", 8),
            fg=MIKU_TEAL,
            bg=BG_CARD,
        )
        self.lbl_side_mode.pack(anchor="w", pady=(3, 0))
        self.lbl_side_ping = tk.Label(
            bottom_box,
            text="Gaming Target: < 75 ms",
            font=("Segoe UI", 8),
            fg=TEXT_SECONDARY,
            bg=BG_CARD,
        )
        self.lbl_side_ping.pack(anchor="w", pady=(2, 0))

        # Main Content Area
        self.content = tk.Frame(self.root, bg=BG_MAIN)
        self.content.pack(side=tk.RIGHT, fill=tk.BOTH, expand=True, padx=22, pady=18)

        self.frames: Dict[str, tk.Frame] = {}
        self._build_dashboard_tab()
        self._build_nodes_tab()
        self._build_optimize_tab()
        self._build_steam_tab()
        self._build_settings_tab()
        self._build_logs_tab()

        # Attach wallpaper ONLY to outer layout backdrops (never inside cards with opaque labels)
        self._attach_bg("root", self.root, darker=False)
        self._attach_bg("content", self.content, darker=False)
        for key, frm in self.frames.items():
            self._attach_bg(f"tab_{key}", frm, darker=False)

    def _make_card(
        self,
        parent: tk.Widget,
        accent_color: Optional[str] = None,
        padx: int = 16,
        pady: int = 14,
        border_color: str = BORDER_GLOW,
        width: Optional[int] = None,
    ) -> Tuple[tk.Frame, tk.Frame]:
        """Create a razor-sharp uniform dark card with optional 2px neon top accent strip."""
        kw = dict(bg=BG_CARD, highlightthickness=1, highlightbackground=border_color)
        if width is not None:
            kw["width"] = width
        outer = tk.Frame(parent, **kw)
        if accent_color:
            tk.Frame(outer, bg=accent_color, height=2).pack(fill=tk.X, side=tk.TOP)
        body = tk.Frame(outer, bg=BG_CARD, padx=padx, pady=pady)
        body.pack(fill=tk.BOTH, expand=True)
        return outer, body

    def _on_nav_hover(self, key: str, btn: tk.Button, entering: bool) -> None:
        if key == self._active_tab:
            return
        btn.configure(
            bg="#132038" if entering else BG_SIDEBAR,
            fg=TEXT_PRIMARY if entering else TEXT_MUTED,
        )

    def _attach_bg(
        self,
        key: str,
        widget: tk.Widget,
        darker: bool = False,
        border_rgb: Optional[Tuple[int, int, int]] = None,
        accent_top_rgb: Optional[Tuple[int, int, int]] = None,
    ) -> None:
        if not self.bg_renderer.available:
            return
        lbl = tk.Label(widget, bd=0, highlightthickness=0, bg=BG_MAIN)
        lbl.place(x=0, y=0, relwidth=1.0, relheight=1.0)
        lbl.lower()
        self._bg_labels[key] = (lbl, widget, darker, border_rgb, accent_top_rgb)

    def _on_root_configure(self, event) -> None:
        if event.widget is not self.root:
            return
        if self._resize_job is not None:
            try:
                self.root.after_cancel(self._resize_job)
            except Exception:
                pass
        self._resize_job = self.root.after(100, self._update_backgrounds)

    def _update_backgrounds(self) -> None:
        self._resize_job = None
        if not self.bg_renderer.available:
            return
        try:
            self.root.update_idletasks()
            rw = self.root.winfo_width()
            rh = self.root.winfo_height()
            if rw < 100 or rh < 100:
                return
            size_changed = (rw, rh) != self.bg_renderer._size
            if not self.bg_renderer.prepare(rw, rh):
                return
            if size_changed:
                self._last_slice_geom.clear()

            rx = self.root.winfo_rootx()
            ry = self.root.winfo_rooty()

            for key, (lbl, widget, darker, brgb, trgb) in self._bg_labels.items():
                if not widget.winfo_ismapped() and key != "root":
                    continue
                wx = 0 if key == "root" else widget.winfo_rootx() - rx
                wy = 0 if key == "root" else widget.winfo_rooty() - ry
                ww = rw if key == "root" else widget.winfo_width()
                wh = rh if key == "root" else widget.winfo_height()
                geom = (wx, wy, ww, wh)
                if not size_changed and self._last_slice_geom.get(key) == geom:
                    continue
                photo = self.bg_renderer.get_slice(
                    key, wx, wy, ww, wh, darker=darker, border_color=brgb, accent_top_color=trgb
                )
                if photo is not None:
                    self._last_slice_geom[key] = geom
                    lbl.configure(image=photo)
                    lbl.lower()

            if self.ping_canvas.winfo_ismapped():
                gx = self.ping_canvas.winfo_rootx() - rx
                gy = self.ping_canvas.winfo_rooty() - ry
                gw = max(200, self.ping_canvas.winfo_width())
                gh = max(100, self.ping_canvas.winfo_height())
                ggeom = (gx, gy, gw, gh)
                if size_changed or self._last_slice_geom.get("ping_canvas") != ggeom:
                    self._last_slice_geom["ping_canvas"] = ggeom
                    self._ping_bg_photo = self.bg_renderer.get_slice(
                        "ping_canvas", gx, gy, gw, gh, darker=True
                    )
                    self._draw_ping_chart()
        except Exception:
            pass

    def _show_tab(self, tab_key: str) -> None:
        self._active_tab = tab_key
        for k, frame in self.frames.items():
            frame.pack_forget()
        self.frames[tab_key].pack(fill=tk.BOTH, expand=True)
        for k, (_row, bar, btn) in self.nav_rows.items():
            if k == tab_key:
                bar.configure(bg=MIKU_TEAL)
                btn.configure(bg=MIKU_TEAL_DARK, fg=TEXT_PRIMARY)
            else:
                bar.configure(bg=BG_SIDEBAR)
                btn.configure(bg=BG_SIDEBAR, fg=TEXT_MUTED)
        self.root.after(15, self._update_backgrounds)

    # ------------------------------------------------------------------
    # TAB 1: DASHBOARD
    # ------------------------------------------------------------------
    def _build_dashboard_tab(self) -> None:
        f = tk.Frame(self.content, bg=BG_MAIN)
        self.frames["dashboard"] = f

        # Header Row
        hdr = tk.Frame(f, bg=BG_MAIN)
        hdr.pack(fill=tk.X, pady=(0, 14))
        self._attach_bg("dash_hdr", hdr, darker=False)

        tk.Label(
            hdr,
            text="Connection Hub",
            font=("Segoe UI Bold", 16),
            fg=TEXT_PRIMARY,
            bg=BG_MAIN,
        ).pack(side=tk.LEFT)

        # Quick Boost Shortcut + Mode Switcher Pill
        RoundedButton(
            hdr,
            text="🚀 Quick Boost",
            command=self._boost_games_now,
            bg_color=ROG_PINK,
            hover_color=ROG_PINK_HOVER,
            fg_color=TEXT_PRIMARY,
            height=34,
            width=116,
            radius=9,
            font=("Segoe UI Bold", 9),
            canvas_bg=BG_MAIN,
        ).pack(side=tk.RIGHT, padx=(10, 0))

        mode_frame = tk.Frame(
            hdr, bg=BG_CARD, padx=5, pady=4,
            highlightthickness=1, highlightbackground=BORDER_SUBTLE
        )
        mode_frame.pack(side=tk.RIGHT)

        self.btn_mode_dpi = RoundedButton(
            mode_frame,
            text="⚡ DPI Bypass (0ms)",
            command=lambda: self._switch_mode("dpi_bypass"),
            height=28,
            width=152,
            radius=8,
            canvas_bg=BG_CARD,
        )
        self.btn_mode_dpi.pack(side=tk.LEFT, padx=2)

        self.btn_mode_full = RoundedButton(
            mode_frame,
            text="🌐 Full-Tunnel (<75ms)",
            command=lambda: self._switch_mode("full_tunnel"),
            height=28,
            width=164,
            radius=8,
            canvas_bg=BG_CARD,
        )
        self.btn_mode_full.pack(side=tk.LEFT, padx=2)
        self._refresh_mode_buttons()

        # Main 2-Column Grid
        top_row = tk.Frame(f, bg=BG_MAIN)
        top_row.pack(fill=tk.BOTH, expand=True)
        self._attach_bg("dash_top_row", top_row, darker=False)

        # LEFT HERO CARD
        left_outer, left_card = self._make_card(
            top_row, accent_color=MIKU_TEAL, padx=20, pady=16, width=322
        )
        left_outer.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 16))
        left_outer.pack_propagate(False)

        self.lbl_conn_status = tk.Label(
            left_card,
            text="READY TO CONNECT",
            font=("Segoe UI Bold", 12),
            fg=MIKU_TEAL,
            bg=BG_CARD,
        )
        self.lbl_conn_status.pack(pady=(6, 2))

        self.lbl_conn_sub = tk.Label(
            left_card,
            text="Unblock Steam & keep game ping <75ms",
            font=("Segoe UI", 9),
            fg=TEXT_MUTED,
            bg=BG_CARD,
            wraplength=275,
            justify="center",
        )
        self.lbl_conn_sub.pack(pady=(0, 8))

        self.power_canvas = tk.Canvas(
            left_card, width=176, height=176, bg=BG_CARD, highlightthickness=0, cursor="hand2"
        )
        self.power_canvas.pack(pady=6)
        self.power_canvas.bind("<Button-1>", lambda _e: self.toggle_connection())
        self.power_canvas.bind("<Enter>", lambda _e: self._set_power_hover(True))
        self.power_canvas.bind("<Leave>", lambda _e: self._set_power_hover(False))
        self._draw_power_button()

        self.lbl_timer = tk.Label(
            left_card,
            text="00:00:00",
            font=("Consolas", 15, "bold"),
            fg=TEXT_PRIMARY,
            bg=BG_CARD,
        )
        self.lbl_timer.pack(pady=(4, 2))

        self.lbl_active_node = tk.Label(
            left_card,
            text="Node: Vietnam Edge (CF Anycast)",
            font=("Segoe UI", 8),
            fg=MIKU_TEAL,
            bg=BG_CARD,
        )
        self.lbl_active_node.pack(pady=(0, 10))

        # Country Selector Box
        ctry_box = tk.Frame(
            left_card, bg=BG_CARD_ALT, padx=12, pady=10,
            highlightthickness=1, highlightbackground=BORDER_SUBTLE
        )
        ctry_box.pack(fill=tk.X, pady=(0, 8))

        tk.Label(
            ctry_box,
            text="🌍 IP REGION",
            font=("Segoe UI Bold", 8),
            fg=MIKU_TEAL,
            bg=BG_CARD_ALT,
        ).pack(anchor="w")

        self._country_display_list = [f"{c['flag']} {c['code']} — {c['name']}" for c in COUNTRIES]
        init_code = self.config.selected_country if self.config.selected_country in COUNTRY_MAP else "VN"
        init_c = COUNTRY_MAP[init_code]
        self.country_var = tk.StringVar(value=f"{init_c['flag']} {init_c['code']} — {init_c['name']}")
        self.cmb_country = ttk.Combobox(
            ctry_box,
            textvariable=self.country_var,
            values=self._country_display_list,
            state="readonly",
            style="Miku.TCombobox",
            font=("Segoe UI", 9),
        )
        self.cmb_country.pack(fill=tk.X, pady=(5, 6))
        self.cmb_country.bind("<<ComboboxSelected>>", self._on_country_selected)

        ip_row = tk.Frame(ctry_box, bg=BG_CARD_ALT)
        ip_row.pack(fill=tk.X)
        self.lbl_public_ip = tk.Label(
            ip_row,
            text="IP: Checking...",
            font=("Consolas", 8, "bold"),
            fg=TEXT_PRIMARY,
            bg=BG_CARD_ALT,
            anchor="w",
        )
        self.lbl_public_ip.pack(side=tk.LEFT, fill=tk.X, expand=True)
        RoundedButton(
            ip_row,
            text="↻ IP",
            command=lambda: threading.Thread(target=self._check_public_ip_bg, daemon=True).start(),
            bg_color=MIKU_TEAL,
            hover_color=MIKU_TEAL_HOVER,
            fg_color="#061018",
            height=22,
            width=46,
            radius=6,
            font=("Segoe UI Bold", 8),
            canvas_bg=BG_CARD_ALT,
        ).pack(side=tk.RIGHT)

        # Routing Scope Box
        scope_box = tk.Frame(
            left_card, bg=BG_CARD_ALT, padx=12, pady=8,
            highlightthickness=1, highlightbackground=BORDER_SUBTLE
        )
        scope_box.pack(fill=tk.X, side=tk.BOTTOM)
        tk.Label(
            scope_box,
            text="ROUTING SCOPE",
            font=("Segoe UI Bold", 8),
            fg=TEXT_MUTED,
            bg=BG_CARD_ALT,
        ).pack(anchor="w")
        self.scope_var = tk.StringVar(value=self.config.proxy_scope)
        tk.Radiobutton(
            scope_box,
            text="Smart Split (Steam Bypass, Games Direct)",
            variable=self.scope_var,
            value="pac_smart",
            font=("Segoe UI", 8),
            fg=TEXT_PRIMARY,
            bg=BG_CARD_ALT,
            selectcolor=BG_MAIN,
            activebackground=BG_CARD_ALT,
            activeforeground=MIKU_TEAL,
            command=self._on_scope_change,
        ).pack(anchor="w", pady=(2, 0))
        tk.Radiobutton(
            scope_box,
            text="System Global (All Apps + DoH)",
            variable=self.scope_var,
            value="global_proxy",
            font=("Segoe UI", 8),
            fg=TEXT_PRIMARY,
            bg=BG_CARD_ALT,
            selectcolor=BG_MAIN,
            activebackground=BG_CARD_ALT,
            activeforeground=MIKU_TEAL,
            command=self._on_scope_change,
        ).pack(anchor="w")

        # RIGHT COLUMN
        right_col = tk.Frame(top_row, bg=BG_MAIN)
        right_col.pack(side=tk.RIGHT, fill=tk.BOTH, expand=True)
        self._attach_bg("dash_right_col", right_col, darker=False)

        # Card 1: Real-Time Gaming Ping Chart
        ping_outer, ping_card = self._make_card(
            right_col, accent_color=ACCENT_GREEN, padx=18, pady=14
        )
        ping_outer.pack(fill=tk.BOTH, expand=True, pady=(0, 14))

        ping_hdr = tk.Frame(ping_card, bg=BG_CARD)
        ping_hdr.pack(fill=tk.X)
        tk.Label(
            ping_hdr,
            text="⚡ LIVE GAMING LATENCY (TARGET < 75MS)",
            font=("Segoe UI Bold", 9),
            fg=TEXT_SECONDARY,
            bg=BG_CARD,
        ).pack(side=tk.LEFT)
        self.lbl_ping_badge = tk.Label(
            ping_hdr,
            text="MEASURING...",
            font=("Segoe UI Bold", 8),
            fg="#061018",
            bg=MIKU_TEAL,
            padx=10,
            pady=3,
        )
        self.lbl_ping_badge.pack(side=tk.RIGHT)

        metrics_row = tk.Frame(ping_card, bg=BG_CARD)
        metrics_row.pack(fill=tk.X, pady=(8, 8))
        self.lbl_ping_big = tk.Label(
            metrics_row,
            text="-- ms",
            font=("Segoe UI Black", 28),
            fg=ACCENT_GREEN,
            bg=BG_CARD,
        )
        self.lbl_ping_big.pack(side=tk.LEFT)
        self.lbl_jitter = tk.Label(
            metrics_row,
            text="Jitter: -- ms   •   Packet Loss: 0%",
            font=("Segoe UI", 9),
            fg=TEXT_MUTED,
            bg=BG_CARD,
        )
        self.lbl_jitter.pack(side=tk.LEFT, padx=(20, 0), pady=(10, 0))

        self.ping_canvas = tk.Canvas(
            ping_card, height=150, bg="#09101E", highlightthickness=1, highlightbackground=BORDER_SUBTLE
        )
        self.ping_canvas.pack(fill=tk.BOTH, expand=True, pady=(2, 0))

        # Card 2: Steam Store Live Card
        steam_outer, steam_card = self._make_card(
            right_col, accent_color=ROG_PINK, padx=18, pady=12
        )
        steam_outer.pack(fill=tk.X, pady=(0, 14))

        st_hdr = tk.Frame(steam_card, bg=BG_CARD)
        st_hdr.pack(fill=tk.X)
        tk.Label(
            st_hdr,
            text="🎮 STEAM STORE & COMMUNITY STATUS",
            font=("Segoe UI Bold", 9),
            fg=TEXT_SECONDARY,
            bg=BG_CARD,
        ).pack(side=tk.LEFT)

        RoundedButton(
            st_hdr,
            text="Open Steam ↗",
            command=lambda: webbrowser.open("https://store.steampowered.com"),
            bg_color=ROG_PINK,
            hover_color=ROG_PINK_HOVER,
            fg_color=TEXT_PRIMARY,
            height=28,
            width=112,
            radius=8,
            font=("Segoe UI Semibold", 8),
            canvas_bg=BG_CARD,
        ).pack(side=tk.RIGHT, padx=(8, 0))

        RoundedButton(
            st_hdr,
            text="Test Now",
            command=self.run_steam_test,
            bg_color=BG_CARD_ALT,
            hover_color="#233454",
            fg_color=TEXT_PRIMARY,
            border_color=BORDER_GLOW,
            height=28,
            width=88,
            radius=8,
            font=("Segoe UI Semibold", 8),
            canvas_bg=BG_CARD,
        ).pack(side=tk.RIGHT)

        st_body = tk.Frame(steam_card, bg=BG_CARD)
        st_body.pack(fill=tk.X, pady=(10, 0))
        self.lbl_steam_store = tk.Label(
            st_body,
            text="•  store.steampowered.com: Not tested yet",
            font=("Segoe UI", 9),
            fg=TEXT_MUTED,
            bg=BG_CARD,
        )
        self.lbl_steam_store.pack(anchor="w")
        self.lbl_steam_comm = tk.Label(
            st_body,
            text="•  steamcommunity.com: Not tested yet",
            font=("Segoe UI", 9),
            fg=TEXT_MUTED,
            bg=BG_CARD,
        )
        self.lbl_steam_comm.pack(anchor="w", pady=(3, 0))

        # Card 3: 3 Frosted Traffic Tiles
        stats_row = tk.Frame(right_col, bg=BG_MAIN)
        stats_row.pack(fill=tk.X)
        self._attach_bg("dash_stats_row", stats_row, darker=False)

        self.lbl_stat_down = self._make_stat_tile(
            stats_row, "tile_down", "DOWNLOAD", "0 B/s", MIKU_TEAL, (57, 197, 187), pad_right=10
        )
        self.lbl_stat_up = self._make_stat_tile(
            stats_row, "tile_up", "UPLOAD", "0 B/s", ROG_PINK, (255, 46, 136), pad_right=10
        )
        self.lbl_stat_bypass = self._make_stat_tile(
            stats_row, "tile_bypass", "DPI BYPASSED", "0", ACCENT_GREEN, (0, 245, 160), pad_right=0
        )

    def _make_stat_tile(
        self,
        parent: tk.Frame,
        bg_key: str,
        title: str,
        val: str,
        color: str,
        top_rgb: Tuple[int, int, int],
        pad_right: int = 8,
    ) -> tk.Label:
        outer, tile = self._make_card(
            parent, accent_color=color, padx=14, pady=10, border_color=BORDER_SUBTLE
        )
        outer.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, pad_right))
        tk.Label(tile, text=title, font=("Segoe UI Bold", 8), fg=TEXT_MUTED, bg=BG_CARD).pack(
            anchor="w"
        )
        lbl = tk.Label(tile, text=val, font=("Segoe UI Black", 13), fg=color, bg=BG_CARD)
        lbl.pack(anchor="w", pady=(3, 0))
        return lbl

    # ------------------------------------------------------------------
    # TAB 2: REGIONS & PING
    # ------------------------------------------------------------------
    def _build_nodes_tab(self) -> None:
        f = tk.Frame(self.content, bg=BG_MAIN)
        self.frames["nodes"] = f

        hdr = tk.Frame(f, bg=BG_MAIN)
        hdr.pack(fill=tk.X, pady=(0, 12))
        self._attach_bg("nodes_hdr", hdr, darker=False)

        tk.Label(
            hdr,
            text="🌍 Global IP Regions & Gaming Relays (<75ms)",
            font=("Segoe UI Bold", 15),
            fg=TEXT_PRIMARY,
            bg=BG_MAIN,
        ).pack(side=tk.LEFT)

        RoundedButton(
            hdr,
            text="🔄 Ping All Nodes",
            command=lambda: threading.Thread(target=self._run_node_benchmark_bg, daemon=True).start(),
            bg_color=ACCENT_BLUE,
            hover_color=ACCENT_BLUE_HOVER,
            fg_color=TEXT_PRIMARY,
            height=32,
            width=140,
            radius=8,
            canvas_bg=BG_MAIN,
        ).pack(side=tk.RIGHT)

        # Country Servers Card
        ctry_outer, ctry_card = self._make_card(f, accent_color=MIKU_TEAL, padx=14, pady=10)
        ctry_outer.pack(fill=tk.BOTH, expand=True, pady=(0, 12))

        chdr = tk.Frame(ctry_card, bg=BG_CARD)
        chdr.pack(fill=tk.X, pady=(0, 8))
        tk.Label(
            chdr,
            text="Select a country to switch your public IP (double-click or press Connect):",
            font=("Segoe UI Semibold", 9),
            fg=MIKU_TEAL,
            bg=BG_CARD,
        ).pack(side=tk.LEFT)

        RoundedButton(
            chdr,
            text="⚡ Connect Region",
            command=self._connect_selected_country_from_table,
            bg_color=ACCENT_GREEN,
            hover_color=ACCENT_GREEN_HOVER,
            fg_color="#061018",
            height=30,
            width=136,
            radius=8,
            font=("Segoe UI Bold", 9),
            canvas_bg=BG_CARD,
        ).pack(side=tk.RIGHT)

        RoundedButton(
            chdr,
            text="🔄 Rescan Fast Nodes",
            command=self._force_rescan_selected_country,
            bg_color=BG_CARD_ALT,
            hover_color="#233454",
            fg_color=TEXT_PRIMARY,
            border_color=BORDER_GLOW,
            height=30,
            width=150,
            radius=8,
            canvas_bg=BG_CARD,
        ).pack(side=tk.RIGHT, padx=(0, 8))

        ccols = ("country", "code", "region", "mode_desc")
        self.country_tree = ttk.Treeview(
            ctry_card, columns=ccols, show="headings", style="Dark.Treeview", height=7
        )
        self.country_tree.heading("country", text="Country")
        self.country_tree.heading("code", text="Code")
        self.country_tree.heading("region", text="Region")
        self.country_tree.heading("mode_desc", text="Routing Engine")
        self.country_tree.column("country", width=260)
        self.country_tree.column("code", width=65, anchor="center")
        self.country_tree.column("region", width=105, anchor="center")
        self.country_tree.column("mode_desc", width=320)
        self.country_tree.pack(fill=tk.BOTH, expand=True)
        for c in COUNTRIES:
            desc = (
                "DPI Bypass + DoH (Native VN IP, 0ms Game Overhead)"
                if c["code"] == "VN"
                else f"2-Stage Fast Scan + Hedged Relay Racing ({c['code']} IP)"
            )
            self.country_tree.insert(
                "", tk.END, iid=c["code"],
                values=(f"{c['flag']}  {c['name']}", c["code"], c["region"], desc),
            )
        self.country_tree.bind("<Double-1>", lambda _e: self._connect_selected_country_from_table())

        # Gaming Ping Benchmark Card
        table_outer, table_card = self._make_card(f, border_color=BORDER_SUBTLE, padx=14, pady=10)
        table_outer.pack(fill=tk.X, pady=(0, 12))

        tk.Label(
            table_card,
            text="SEA/VN Gaming Server Latency Monitor (Target < 75ms):",
            font=("Segoe UI Semibold", 9),
            fg=TEXT_MUTED,
            bg=BG_CARD,
        ).pack(anchor="w", pady=(0, 5))

        cols = ("name", "region", "ping", "jitter", "status", "note")
        self.node_tree = ttk.Treeview(
            table_card, columns=cols, show="headings", style="Dark.Treeview", height=4
        )
        for col_id, col_txt, w, anc in (
            ("name", "Gaming Relay", 215, "w"),
            ("region", "Region", 70, "center"),
            ("ping", "Ping (ms)", 85, "center"),
            ("jitter", "Jitter", 75, "center"),
            ("status", "<75ms Goal", 110, "center"),
            ("note", "Notes", 220, "w"),
        ):
            self.node_tree.heading(col_id, text=col_txt)
            self.node_tree.column(col_id, width=w, anchor=anc)
        self.node_tree.pack(fill=tk.X)
        self.node_tree.bind("<<TreeviewSelect>>", self._on_select_node)

        # Custom Server Card
        ft_outer, ft_card = self._make_card(f, accent_color=ROG_PINK, padx=14, pady=10)
        ft_outer.pack(fill=tk.X)

        tk.Label(
            ft_card,
            text="🚀 Custom Dedicated Server (vless://, wireguard://, ss://, socks5://, http://):",
            font=("Segoe UI Semibold", 9),
            fg=TEXT_PRIMARY,
            bg=BG_CARD,
        ).pack(anchor="w", pady=(0, 6))

        uri_row = tk.Frame(ft_card, bg=BG_CARD)
        uri_row.pack(fill=tk.X)
        self.ent_server_uri = tk.Entry(
            uri_row,
            font=("Consolas", 9),
            bg=BG_INPUT,
            fg=TEXT_PRIMARY,
            insertbackground=MIKU_TEAL,
            bd=1,
            relief="solid",
        )
        self.ent_server_uri.pack(side=tk.LEFT, fill=tk.X, expand=True, ipady=6, padx=(0, 10))
        self.ent_server_uri.insert(0, self.config.custom_server_uri)

        RoundedButton(
            uri_row,
            text="Save URI",
            command=self._save_server_uri,
            bg_color=MIKU_TEAL,
            hover_color=MIKU_TEAL_HOVER,
            fg_color="#061018",
            height=32,
            width=90,
            radius=8,
            font=("Segoe UI Bold", 9),
            canvas_bg=BG_CARD,
        ).pack(side=tk.LEFT, padx=(0, 8))

        self.btn_dl_singbox = RoundedButton(
            uri_row,
            text="sing-box Ready ✓" if self.full_tunnel.has_singbox else "Get sing-box",
            command=self._download_singbox_bg,
            bg_color=BG_CARD_ALT,
            hover_color="#233454",
            fg_color=TEXT_PRIMARY,
            border_color=BORDER_GLOW,
            height=32,
            width=126,
            radius=8,
            canvas_bg=BG_CARD,
        )
        self.btn_dl_singbox.pack(side=tk.LEFT)

    # ------------------------------------------------------------------
    # TAB 3: GAME OPTIMIZER
    # ------------------------------------------------------------------
    def _build_optimize_tab(self) -> None:
        f = tk.Frame(self.content, bg=BG_MAIN)
        self.frames["optimize"] = f

        hdr = tk.Frame(f, bg=BG_MAIN)
        hdr.pack(fill=tk.X, pady=(0, 12))
        self._attach_bg("opt_hdr", hdr, darker=False)

        tk.Label(
            hdr,
            text="🚀 Game Loading & Low-Latency Optimizer",
            font=("Segoe UI Bold", 15),
            fg=TEXT_PRIMARY,
            bg=BG_MAIN,
        ).pack(side=tk.LEFT)

        self.btn_admin_elevate = RoundedButton(
            hdr,
            text="✓ Running as Admin" if is_admin() else "🛡 Run as Admin",
            command=self._elevate_admin,
            bg_color=ACCENT_GREEN if is_admin() else ACCENT_AMBER,
            hover_color=ACCENT_GREEN_HOVER if is_admin() else "#FCD34D",
            fg_color="#061018",
            height=32,
            width=155,
            radius=8,
            font=("Segoe UI Bold", 9),
            canvas_bg=BG_MAIN,
        )
        self.btn_admin_elevate.pack(side=tk.RIGHT)

        # Status Card
        st_outer, st_card = self._make_card(f, accent_color=MIKU_TEAL, padx=18, pady=14)
        st_outer.pack(fill=tk.X, pady=(0, 14))

        tk.Label(
            st_card,
            text="CURRENT SYSTEM NETWORK & POWER STATUS",
            font=("Segoe UI Bold", 9),
            fg=MIKU_TEAL,
            bg=BG_CARD,
        ).pack(anchor="w", pady=(0, 8))

        self.lbl_opt_adapter = tk.Label(
            st_card, text="• Active Adapter: Checking...", font=("Segoe UI", 9), fg=TEXT_MUTED, bg=BG_CARD
        )
        self.lbl_opt_adapter.pack(anchor="w")
        self.lbl_opt_dns = tk.Label(
            st_card, text="• Windows DNS: Checking...", font=("Segoe UI", 9), fg=TEXT_MUTED, bg=BG_CARD
        )
        self.lbl_opt_dns.pack(anchor="w", pady=(3, 0))
        self.lbl_opt_nagle = tk.Label(
            st_card, text="• Nagle's Algorithm (TCPNoDelay): Checking...", font=("Segoe UI", 9), fg=TEXT_MUTED, bg=BG_CARD
        )
        self.lbl_opt_nagle.pack(anchor="w", pady=(3, 0))
        self.lbl_opt_throttle = tk.Label(
            st_card, text="• Network Throttling Index: Checking...", font=("Segoe UI", 9), fg=TEXT_MUTED, bg=BG_CARD
        )
        self.lbl_opt_throttle.pack(anchor="w", pady=(3, 0))
        self.lbl_opt_power = tk.Label(
            st_card, text="• CPU Power Plan: Checking...", font=("Segoe UI", 9), fg=TEXT_MUTED, bg=BG_CARD
        )
        self.lbl_opt_power.pack(anchor="w", pady=(3, 0))

        # Actions Card
        act_outer, act_card = self._make_card(f, accent_color=ACCENT_GREEN, padx=18, pady=14)
        act_outer.pack(fill=tk.X, pady=(0, 14))

        RoundedButton(
            act_card,
            text="⚡ 1-CLICK FULL GAMING OPTIMIZATION (LOWER PING + FASTER LOADING)",
            command=self._run_full_game_optimize_bg,
            bg_color=ACCENT_GREEN,
            hover_color=ACCENT_GREEN_HOVER,
            fg_color="#061018",
            height=42,
            width=600,
            radius=10,
            font=("Segoe UI Bold", 10),
            canvas_bg=BG_CARD,
        ).pack(fill=tk.X, pady=(0, 12))

        grid_row = tk.Frame(act_card, bg=BG_CARD)
        grid_row.pack(fill=tk.X)

        RoundedButton(
            grid_row,
            text="🎯 Boost Running Game CPU",
            command=self._boost_games_now,
            bg_color=MIKU_TEAL,
            hover_color=MIKU_TEAL_HOVER,
            fg_color="#061018",
            height=36,
            width=215,
            radius=9,
            font=("Segoe UI Bold", 9),
            canvas_bg=BG_CARD,
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 8))

        RoundedButton(
            grid_row,
            text="🌐 Set Gaming DNS 1.1.1.1",
            command=self._apply_gaming_dns_bg,
            bg_color=ROG_PINK,
            hover_color=ROG_PINK_HOVER,
            fg_color=TEXT_PRIMARY,
            height=36,
            width=205,
            radius=9,
            font=("Segoe UI Bold", 9),
            canvas_bg=BG_CARD,
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 8))

        RoundedButton(
            grid_row,
            text="↩ Restore Defaults",
            command=self._revert_game_optimize_bg,
            bg_color=BG_CARD_ALT,
            hover_color="#233454",
            fg_color=TEXT_PRIMARY,
            border_color=BORDER_GLOW,
            height=36,
            width=175,
            radius=9,
            canvas_bg=BG_CARD,
        ).pack(side=tk.LEFT, fill=tk.X, expand=True)

        # Built-in Engine Highlights
        info_outer, info_card = self._make_card(f, border_color=BORDER_SUBTLE, padx=18, pady=12)
        info_outer.pack(fill=tk.BOTH, expand=True)

        tk.Label(
            info_card,
            text="BUILT-IN MIKU VPN ENGINE OPTIMIZATIONS (ALWAYS ACTIVE)",
            font=("Segoe UI Bold", 9),
            fg=MIKU_TEAL,
            bg=BG_CARD,
        ).pack(anchor="w")
        tk.Label(
            info_card,
            text=(
                "•  Pre-warmed DoH Cache: Resolves Steam & CDN domains on connect for 0ms DNS lookup delay.\n"
                "•  Multi-IP Racing (Happy Eyeballs): Connects to multiple CDN IPs in parallel and caches the fastest edge.\n"
                "•  Hedged Relay Racing: Automatically races backup country relays after 300ms if the primary relay stalls.\n"
                "•  Precision 2-Record SNI Split (0ms delay) + 256KB socket buffers + TCP_NODELAY on every tunnel."
            ),
            font=("Segoe UI", 9),
            fg=TEXT_SECONDARY,
            bg=BG_CARD,
            justify="left",
        ).pack(anchor="w", pady=(8, 0))

        self.root.after(300, lambda: threading.Thread(target=self._refresh_opt_status_bg, daemon=True).start())

    # ------------------------------------------------------------------
    # TAB 4: STEAM & DPI BYPASS
    # ------------------------------------------------------------------
    def _build_steam_tab(self) -> None:
        f = tk.Frame(self.content, bg=BG_MAIN)
        self.frames["steam"] = f

        tk.Label(
            f,
            text="🎮 Steam Unblock, DoH & DPI Bypass Settings",
            font=("Segoe UI Bold", 15),
            fg=TEXT_PRIMARY,
            bg=BG_MAIN,
        ).pack(anchor="w", pady=(0, 12))

        cfg_outer, cfg_card = self._make_card(f, accent_color=MIKU_TEAL, padx=18, pady=14)
        cfg_outer.pack(fill=tk.X, pady=(0, 14))

        row1 = tk.Frame(cfg_card, bg=BG_CARD)
        row1.pack(fill=tk.X, pady=(0, 10))
        tk.Label(
            row1,
            text="DNS-over-HTTPS (DoH) Provider:",
            font=("Segoe UI Semibold", 10),
            fg=TEXT_PRIMARY,
            bg=BG_CARD,
        ).pack(side=tk.LEFT)

        self.doh_var = tk.StringVar(value=self.config.doh_provider)
        doh_menu = ttk.Combobox(
            row1,
            textvariable=self.doh_var,
            values=list(DOH_PROVIDERS.keys()),
            state="readonly",
            style="Miku.TCombobox",
            width=18,
        )
        doh_menu.pack(side=tk.LEFT, padx=12)
        doh_menu.bind("<<ComboboxSelected>>", lambda _e: self._save_dpi_settings())

        RoundedButton(
            row1,
            text="⚡ Benchmark & Pick Fastest DoH",
            command=self._benchmark_doh_bg,
            bg_color=MIKU_TEAL,
            hover_color=MIKU_TEAL_HOVER,
            fg_color="#061018",
            height=30,
            width=225,
            radius=8,
            font=("Segoe UI Bold", 9),
            canvas_bg=BG_CARD,
        ).pack(side=tk.LEFT, padx=6)

        row2 = tk.Frame(cfg_card, bg=BG_CARD)
        row2.pack(fill=tk.X, pady=(4, 0))
        self.dpi_frag_var = tk.BooleanVar(value=self.config.dpi_fragment_enabled)
        tk.Checkbutton(
            row2,
            text="Enable Precision 2-Record TLS ClientHello Split (bypasses ISP SNI DPI blocks)",
            variable=self.dpi_frag_var,
            font=("Segoe UI", 10),
            fg=TEXT_PRIMARY,
            bg=BG_CARD,
            selectcolor=BG_MAIN,
            activebackground=BG_CARD,
            activeforeground=MIKU_TEAL,
            command=self._save_dpi_settings,
        ).pack(side=tk.LEFT)

        tools_row = tk.Frame(cfg_card, bg=BG_CARD)
        tools_row.pack(fill=tk.X, pady=(14, 0))
        RoundedButton(
            tools_row,
            text="🧹 Flush Windows DNS",
            command=self._do_flush_dns,
            bg_color=BG_CARD_ALT,
            hover_color="#233454",
            fg_color=TEXT_PRIMARY,
            border_color=BORDER_GLOW,
            height=32,
            width=170,
            radius=8,
            canvas_bg=BG_CARD,
        ).pack(side=tk.LEFT, padx=(0, 10))

        RoundedButton(
            tools_row,
            text="🔧 Reset Windows Proxy",
            command=self._do_restore_proxy,
            bg_color=BG_CARD_ALT,
            hover_color="#233454",
            fg_color=TEXT_PRIMARY,
            border_color=BORDER_GLOW,
            height=32,
            width=185,
            radius=8,
            canvas_bg=BG_CARD,
        ).pack(side=tk.LEFT)

        dom_outer, dom_card = self._make_card(f, border_color=BORDER_SUBTLE, padx=18, pady=14)
        dom_outer.pack(fill=tk.BOTH, expand=True)

        dom_hdr = tk.Frame(dom_card, bg=BG_CARD)
        dom_hdr.pack(fill=tk.X, pady=(0, 8))
        tk.Label(
            dom_hdr,
            text="Bypass Domain List (one domain per line):",
            font=("Segoe UI Semibold", 10),
            fg=TEXT_PRIMARY,
            bg=BG_CARD,
        ).pack(side=tk.LEFT)
        RoundedButton(
            dom_hdr,
            text="💾 Save Domains",
            command=self._save_domains,
            bg_color=ACCENT_GREEN,
            hover_color=ACCENT_GREEN_HOVER,
            fg_color="#061018",
            height=30,
            width=130,
            radius=8,
            font=("Segoe UI Bold", 9),
            canvas_bg=BG_CARD,
        ).pack(side=tk.RIGHT)

        self.txt_domains = scrolledtext.ScrolledText(
            dom_card,
            font=("Consolas", 10),
            bg=BG_INPUT,
            fg=TEXT_PRIMARY,
            insertbackground=MIKU_TEAL,
            bd=1,
            relief="solid",
        )
        self.txt_domains.pack(fill=tk.BOTH, expand=True)
        self.txt_domains.insert("1.0", "\n".join(self.config.bypass_domains))

    # ------------------------------------------------------------------
    # TAB 5: SETTINGS (AUTOMATION, WALLPAPER, SPEEDTEST & AUTO-UPDATE)
    # ------------------------------------------------------------------
    def _build_settings_tab(self) -> None:
        f = tk.Frame(self.content, bg=BG_MAIN)
        self.frames["settings"] = f

        hdr = tk.Frame(f, bg=BG_MAIN)
        hdr.pack(fill=tk.X, pady=(0, 12))
        self._attach_bg("set_hdr", hdr, darker=False)

        tk.Label(
            hdr,
            text="⚙ Settings, Automation & Personalization",
            font=("Segoe UI Bold", 15),
            fg=TEXT_PRIMARY,
            bg=BG_MAIN,
        ).pack(side=tk.LEFT)

        RoundedButton(
            hdr,
            text="⏻ Quit Miku VPN",
            command=self.quit_app,
            bg_color=ACCENT_RED,
            hover_color="#FB7185",
            fg_color=TEXT_PRIMARY,
            height=30,
            width=132,
            radius=8,
            font=("Segoe UI Bold", 9),
            canvas_bg=BG_MAIN,
        ).pack(side=tk.RIGHT)

        # Card 1: Automation & Gaming Safeguards
        auto_outer, auto_card = self._make_card(f, accent_color=MIKU_TEAL, padx=18, pady=12)
        auto_outer.pack(fill=tk.X, pady=(0, 12))

        tk.Label(
            auto_card,
            text="AUTOMATION & SYSTEM SAFEGUARDS",
            font=("Segoe UI Bold", 9),
            fg=MIKU_TEAL,
            bg=BG_CARD,
        ).pack(anchor="w", pady=(0, 6))

        self.var_auto_game = tk.BooleanVar(value=self.config.auto_game_detect)
        self.var_auto_game_vn = tk.BooleanVar(value=self.config.auto_game_switch_vn)
        self.var_tray = tk.BooleanVar(value=self.config.minimize_to_tray)
        self.var_startup = tk.BooleanVar(value=get_startup_enabled())
        self.var_hotkey = tk.BooleanVar(value=self.config.global_hotkey_enabled)
        self.var_adblock = tk.BooleanVar(value=self.config.adblock_doh_enabled)

        chk_grid = tk.Frame(auto_card, bg=BG_CARD)
        chk_grid.pack(fill=tk.X)
        left_c = tk.Frame(chk_grid, bg=BG_CARD)
        left_c.pack(side=tk.LEFT, fill=tk.X, expand=True)
        right_c = tk.Frame(chk_grid, bg=BG_CARD)
        right_c.pack(side=tk.RIGHT, fill=tk.X, expand=True)

        def _mk_chk(parent, text, var, cmd):
            tk.Checkbutton(
                parent,
                text=text,
                variable=var,
                font=("Segoe UI", 9),
                fg=TEXT_PRIMARY,
                bg=BG_CARD,
                selectcolor=BG_MAIN,
                activebackground=BG_CARD,
                activeforeground=MIKU_TEAL,
                command=cmd,
            ).pack(anchor="w", pady=2)

        _mk_chk(left_c, "Auto-Detect Games & Boost CPU Priority", self.var_auto_game, self._save_settings_toggles)
        _mk_chk(left_c, "Auto-Switch to 0ms VN Mode when launching a game", self.var_auto_game_vn, self._save_settings_toggles)
        _mk_chk(left_c, "Enable DNS Ad & Tracker Blocker (AdGuard DoH)", self.var_adblock, self._toggle_adblock_doh)

        _mk_chk(right_c, "Minimize to System Tray on Close (X)", self.var_tray, self._save_settings_toggles)
        _mk_chk(right_c, "Start Miku VPN automatically with Windows", self.var_startup, self._toggle_startup)
        _mk_chk(right_c, "Global In-Game Hotkey (Ctrl + Shift + M)", self.var_hotkey, self._save_settings_toggles)

        # Card 2: Appearance & Custom Wallpaper
        wall_outer, wall_card = self._make_card(f, accent_color=ROG_PINK, padx=18, pady=12)
        wall_outer.pack(fill=tk.X, pady=(0, 12))

        whdr = tk.Frame(wall_card, bg=BG_CARD)
        whdr.pack(fill=tk.X, pady=(0, 8))
        tk.Label(
            whdr,
            text="APPEARANCE & CUSTOM WALLPAPER",
            font=("Segoe UI Bold", 9),
            fg=ROG_PINK,
            bg=BG_CARD,
        ).pack(side=tk.LEFT)

        RoundedButton(
            whdr,
            text="Reset to ROG x Miku",
            command=self._reset_default_wallpaper,
            bg_color=BG_CARD_ALT,
            hover_color="#233454",
            fg_color=TEXT_PRIMARY,
            border_color=BORDER_GLOW,
            height=28,
            width=145,
            radius=8,
            font=("Segoe UI Semibold", 8),
            canvas_bg=BG_CARD,
        ).pack(side=tk.RIGHT, padx=(8, 0))

        RoundedButton(
            whdr,
            text="🖼 Choose Custom Image",
            command=self._choose_custom_wallpaper,
            bg_color=ROG_PINK,
            hover_color=ROG_PINK_HOVER,
            fg_color=TEXT_PRIMARY,
            height=28,
            width=165,
            radius=8,
            font=("Segoe UI Bold", 8),
            canvas_bg=BG_CARD,
        ).pack(side=tk.RIGHT)

        sl_row = tk.Frame(wall_card, bg=BG_CARD)
        sl_row.pack(fill=tk.X)

        tk.Label(sl_row, text="Blur:", font=("Segoe UI Semibold", 9), fg=TEXT_SECONDARY, bg=BG_CARD).pack(side=tk.LEFT)
        self.scl_blur = tk.Scale(
            sl_row,
            from_=0.0,
            to=8.0,
            resolution=0.2,
            orient=tk.HORIZONTAL,
            bg=BG_CARD,
            fg=TEXT_PRIMARY,
            troughcolor=BG_INPUT,
            highlightthickness=0,
            length=180,
            command=lambda _v: self._on_wallpaper_slider_change(),
        )
        self.scl_blur.set(self.config.bg_blur_radius)
        self.scl_blur.pack(side=tk.LEFT, padx=(6, 24))

        tk.Label(sl_row, text="Darkness:", font=("Segoe UI Semibold", 9), fg=TEXT_SECONDARY, bg=BG_CARD).pack(side=tk.LEFT)
        self.scl_dark = tk.Scale(
            sl_row,
            from_=0.20,
            to=0.80,
            resolution=0.02,
            orient=tk.HORIZONTAL,
            bg=BG_CARD,
            fg=TEXT_PRIMARY,
            troughcolor=BG_INPUT,
            highlightthickness=0,
            length=180,
            command=lambda _v: self._on_wallpaper_slider_change(),
        )
        self.scl_dark.set(self.config.bg_overlay_alpha)
        self.scl_dark.pack(side=tk.LEFT, padx=(6, 0))

        # Card 3: Built-in Speedtest & GitHub Auto-Updater
        util_outer, util_card = self._make_card(f, accent_color=ACCENT_GREEN, padx=18, pady=12)
        util_outer.pack(fill=tk.BOTH, expand=True)

        tk.Label(
            util_card,
            text="SPEEDTEST & GITHUB AUTO-UPDATER",
            font=("Segoe UI Bold", 9),
            fg=ACCENT_GREEN,
            bg=BG_CARD,
        ).pack(anchor="w", pady=(0, 8))

        sp_row = tk.Frame(util_card, bg=BG_CARD)
        sp_row.pack(fill=tk.X, pady=(0, 10))
        self.btn_speedtest = RoundedButton(
            sp_row,
            text="⚡ Run Download Speedtest",
            command=self._run_speedtest_bg,
            bg_color=MIKU_TEAL,
            hover_color=MIKU_TEAL_HOVER,
            fg_color="#061018",
            height=34,
            width=195,
            radius=8,
            font=("Segoe UI Bold", 9),
            canvas_bg=BG_CARD,
        )
        self.btn_speedtest.pack(side=tk.LEFT, padx=(0, 14))

        self.lbl_speedtest_res = tk.Label(
            sp_row,
            text="Click to measure real download throughput (Mbps) & TTFB latency.",
            font=("Segoe UI", 9),
            fg=TEXT_MUTED,
            bg=BG_CARD,
        )
        self.lbl_speedtest_res.pack(side=tk.LEFT)

        up_row = tk.Frame(util_card, bg=BG_CARD)
        up_row.pack(fill=tk.X)
        RoundedButton(
            up_row,
            text="🔄 Check GitHub Updates",
            command=lambda: threading.Thread(target=self._check_updates_bg, args=(False,), daemon=True).start(),
            bg_color=BG_CARD_ALT,
            hover_color="#233454",
            fg_color=TEXT_PRIMARY,
            border_color=BORDER_GLOW,
            height=34,
            width=195,
            radius=8,
            font=("Segoe UI Semibold", 9),
            canvas_bg=BG_CARD,
        ).pack(side=tk.LEFT, padx=(0, 14))

        self.lbl_update_status = tk.Label(
            up_row,
            text=f"Current Version: v{APP_VERSION} (MikuNoPro/miku-vpn)",
            font=("Segoe UI", 9),
            fg=TEXT_SECONDARY,
            bg=BG_CARD,
        )
        self.lbl_update_status.pack(side=tk.LEFT)

    # ------------------------------------------------------------------
    # TAB 6: SYSTEM LOGS
    # ------------------------------------------------------------------
    def _build_logs_tab(self) -> None:
        f = tk.Frame(self.content, bg=BG_MAIN)
        self.frames["logs"] = f

        hdr = tk.Frame(f, bg=BG_MAIN)
        hdr.pack(fill=tk.X, pady=(0, 10))
        self._attach_bg("logs_hdr", hdr, darker=False)

        tk.Label(
            hdr,
            text="📜 Connection & DPI Bypass Logs",
            font=("Segoe UI Bold", 15),
            fg=TEXT_PRIMARY,
            bg=BG_MAIN,
        ).pack(side=tk.LEFT)
        RoundedButton(
            hdr,
            text="Clear Logs",
            command=lambda: self.txt_logs.delete("1.0", tk.END),
            bg_color=BG_CARD_ALT,
            hover_color="#233454",
            fg_color=TEXT_PRIMARY,
            border_color=BORDER_GLOW,
            height=30,
            width=105,
            radius=8,
            canvas_bg=BG_MAIN,
        ).pack(side=tk.RIGHT)

        self.txt_logs = scrolledtext.ScrolledText(
            f,
            font=("Consolas", 9),
            bg="#060A14",
            fg=TEXT_PRIMARY,
            bd=1,
            relief="solid",
            state="normal",
        )
        self.txt_logs.pack(fill=tk.BOTH, expand=True)
        self.txt_logs.tag_config("INFO", foreground=TEXT_MUTED)
        self.txt_logs.tag_config("SUCCESS", foreground=ACCENT_GREEN)
        self.txt_logs.tag_config("BYPASS", foreground=MIKU_TEAL)
        self.txt_logs.tag_config("WARN", foreground=ACCENT_AMBER)
        self.txt_logs.tag_config("ERROR", foreground=ACCENT_RED)

    # ------------------------------------------------------------------
    # ZERO-CPU POWER RING ANIMATION & NEON AREA PING CHART
    # ------------------------------------------------------------------
    def _set_power_hover(self, hovered: bool) -> None:
        self._power_hover = hovered
        self._draw_power_button()

    def _animate_power_ring(self) -> None:
        """Ultra-low-CPU rotation: updates only the 2 arc angles without redrawing the canvas."""
        if (self.connected or self.connecting) and self._active_tab == "dashboard":
            self._ring_angle = (self._ring_angle + (9 if self.connecting else 4)) % 360
            if self._arc1_id is not None and self._arc2_id is not None:
                try:
                    self.power_canvas.itemconfigure(self._arc1_id, start=self._ring_angle)
                    self.power_canvas.itemconfigure(
                        self._arc2_id, start=(self._ring_angle + 180) % 360
                    )
                except Exception:
                    pass
        self.root.after(70, self._animate_power_ring)

    def _draw_power_button(self) -> None:
        c = self.power_canvas
        c.delete("all")

        cx = 88
        if self.connected:
            outer_glow = "#083D32"
            main_ring = ACCENT_GREEN
            inner_fill = "#0C2B27" if not self._power_hover else "#103B35"
            icon_col = ACCENT_GREEN
            label_txt = "CONNECTED"
        elif self.connecting:
            outer_glow = "#12324A"
            main_ring = MIKU_TEAL
            inner_fill = "#10253A"
            icon_col = MIKU_TEAL
            label_txt = "CONNECTING..."
        else:
            outer_glow = "#261630" if self._power_hover else "#152338"
            main_ring = MIKU_TEAL_HOVER if self._power_hover else MIKU_TEAL
            inner_fill = "#132238" if self._power_hover else "#0E182B"
            icon_col = TEXT_PRIMARY
            label_txt = "CONNECT"

        c.create_oval(10, 10, 166, 166, outline=outer_glow, width=9)

        a = self._ring_angle
        self._arc1_id = c.create_arc(
            14, 14, 162, 162, start=a, extent=115, style="arc", outline=main_ring, width=3
        )
        self._arc2_id = c.create_arc(
            14, 14, 162, 162, start=(a + 180) % 360, extent=95, style="arc",
            outline=ACCENT_GREEN if self.connected else ROG_PINK, width=3
        )

        c.create_oval(24, 24, 152, 152, fill=inner_fill, outline=main_ring, width=3)
        c.create_arc(
            62, 54, 114, 106, start=125, extent=290, style="arc", outline=icon_col, width=4.5
        )
        c.create_line(cx, 45, cx, 78, fill=icon_col, width=4.5, capstyle="round")
        c.create_text(cx, 128, text=label_txt, font=("Segoe UI Bold", 9), fill=icon_col)

    def _draw_ping_chart(self) -> None:
        c = self.ping_canvas
        c.delete("all")
        if self._ping_bg_photo is not None:
            c.create_image(0, 0, anchor="nw", image=self._ping_bg_photo)

        w = max(200, c.winfo_width())
        h = max(100, c.winfo_height())
        max_ms = 120.0
        target_ms = float(self.config.target_ping_ms)

        for ms in (25, 50, 75, 100):
            y = h - (ms / max_ms) * (h - 24) - 12
            if ms == int(target_ms):
                c.create_line(0, y, w, y, fill=ROG_PINK, dash=(5, 4), width=1.6)
                c.create_text(
                    w - 64, y - 9, text=f"Target {ms}ms", fill=ROG_PINK, font=("Segoe UI Bold", 8)
                )
            else:
                c.create_line(0, y, w, y, fill="#1B2B44", width=1)
                c.create_text(18, y - 8, text=f"{ms}", fill="#64748B", font=("Segoe UI", 7))

        samples = list(self.ping_history)
        if len(samples) < 2:
            return

        step = (w - 36) / max(1, len(samples) - 1)
        pts = []
        for idx, val in enumerate(samples):
            if val is None:
                continue
            clamped = min(max_ms, max(0.0, val))
            x = 26 + idx * step
            y = h - (clamped / max_ms) * (h - 24) - 12
            pts.append((x, y, val))

        if len(pts) < 2:
            return

        for x, y, v in pts:
            bar_col = "#104A48" if v < target_ms else "#4D1729"
            c.create_line(x, y + 2, x, h - 8, fill=bar_col, width=2)

        for i in range(len(pts) - 1):
            x1, y1, _ = pts[i]
            x2, y2, v2 = pts[i + 1]
            col = ACCENT_GREEN if v2 < 50 else (MIKU_TEAL if v2 < target_ms else ACCENT_RED)
            c.create_line(x1, y1, x2, y2, fill=col, width=2.6, smooth=True)

        lx, ly, lv = pts[-1]
        dot_c = ACCENT_GREEN if lv < target_ms else ACCENT_RED
        c.create_oval(lx - 7, ly - 7, lx + 7, ly + 7, outline=dot_c, width=1.5)
        c.create_oval(lx - 4, ly - 4, lx + 4, ly + 4, fill=dot_c, outline=TEXT_PRIMARY, width=1)

    # ------------------------------------------------------------------
    # ACTIONS & CONNECTION LOGIC
    # ------------------------------------------------------------------
    def _refresh_mode_buttons(self) -> None:
        if self.config.mode == "dpi_bypass":
            self.btn_mode_dpi.set_colors(MIKU_TEAL, MIKU_TEAL_HOVER, "#061018")
            self.btn_mode_full.set_colors(BG_CARD_ALT, "#233454", TEXT_MUTED, BORDER_SUBTLE)
            self.lbl_side_mode.configure(text="Mode: DPI Bypass + DoH")
        else:
            self.btn_mode_dpi.set_colors(BG_CARD_ALT, "#233454", TEXT_MUTED, BORDER_SUBTLE)
            self.btn_mode_full.set_colors(ROG_PINK, ROG_PINK_HOVER, TEXT_PRIMARY)
            self.lbl_side_mode.configure(text="Mode: Full-Tunnel Gaming")

    def _switch_mode(self, mode: str) -> None:
        if self.connected:
            self.disconnect()
        self.config.mode = mode
        self.config.save()
        self._refresh_mode_buttons()
        self.enqueue_log(
            f"Switched mode to: {'DPI Bypass + DoH (0ms Game)' if mode == 'dpi_bypass' else 'Full-Tunnel Gaming (<75ms)'}",
            "INFO",
        )

    def _on_scope_change(self) -> None:
        self.config.proxy_scope = self.scope_var.get()
        self.config.save()
        self.proxy.update_config(self.config)
        if self.connected and self.config.mode == "dpi_bypass" and self._get_selected_country_code() == "VN":
            self._apply_windows_proxy()
            self.enqueue_log(f"Updated routing scope: {self.config.proxy_scope}", "INFO")

    def _apply_windows_proxy(self) -> bool:
        if self.config.mode == "dpi_bypass" and self.config.proxy_scope == "pac_smart":
            pac_url = f"http://{self.config.proxy_host}:{self.config.pac_port}/proxy.pac"
            return enable_pac_proxy(pac_url)
        return enable_global_proxy(self.config.proxy_host, self.config.proxy_port)

    def _prewarm_popular_countries_bg(self) -> None:
        for code in ("SG", "JP", "US"):
            if self._stop_monitors.is_set():
                return
            if code in self.country_relays_cache:
                continue
            try:
                relays = fetch_verified_country_relays(code, max_results=5)
                if relays:
                    self.country_relays_cache[code] = relays
                    top = relays[0]
                    self.enqueue_log(
                        f"Pre-warmed {len(relays)} fast {code} relay(s) ({top.ping_ms} ms).",
                        "INFO",
                    )
            except Exception:
                pass

    def _force_rescan_selected_country(self) -> None:
        sel = self.country_tree.selection()
        code = sel[0] if sel else self._get_selected_country_code()
        if code == "VN":
            messagebox.showinfo(APP_NAME, "Vietnam uses direct DPI Bypass (0ms overhead); no relay scan needed.")
            return
        self.country_relays_cache.pop(code, None)
        self.enqueue_log(f"Scanning fastest relays in {code}...", "INFO")

        def worker() -> None:
            relays = fetch_verified_country_relays(code, max_results=6)
            if relays:
                self.country_relays_cache[code] = relays
                top = relays[0]
                self.enqueue_log(
                    f"Found {len(relays)} fast {code} relays! Best: {top.host}:{top.port} ({top.ping_ms} ms)",
                    "SUCCESS",
                )
                self._ui_call(
                    lambda: messagebox.showinfo(
                        APP_NAME,
                        f"Found {len(relays)} fast relays in {code}!\nFastest: {top.label} ({top.ping_ms} ms)",
                    )
                )
            else:
                self._ui_call(
                    lambda: messagebox.showwarning(
                        APP_NAME, f"No responsive public relays found in {code} right now."
                    )
                )

        threading.Thread(target=worker, daemon=True).start()

    def _get_selected_country_code(self) -> str:
        val = self.country_var.get()
        for c in COUNTRIES:
            if f" {c['code']} —" in val:
                return c["code"]
        return "VN"

    def _on_country_selected(self, _event=None) -> None:
        code = self._get_selected_country_code()
        self.config.selected_country = code
        self.config.save()
        c = COUNTRY_MAP.get(code, {"flag": "🌐", "name": code})
        self.enqueue_log(f"Selected IP region: {c['flag']} {c['name']}", "INFO")
        if self.connected:
            self.disconnect()
            self.connect()

    def _connect_selected_country_from_table(self) -> None:
        sel = self.country_tree.selection()
        if not sel:
            messagebox.showinfo(APP_NAME, "Please select a country from the list first.")
            return
        code = sel[0]
        c = COUNTRY_MAP.get(code)
        if not c:
            return
        self.country_var.set(f"{c['flag']} {c['code']} — {c['name']}")
        self.config.selected_country = code
        self.config.save()
        self._show_tab("dashboard")
        if self.connected:
            self.disconnect()
        self.connect()

    def _check_public_ip_bg(self) -> None:
        self._ui_call(lambda: self.lbl_public_ip.configure(text="IP: Checking...", fg=MIKU_TEAL))
        info = check_public_ip(
            self.config.proxy_host,
            self.config.proxy_port,
            use_proxy=self.connected,
            timeout=6.0,
        )
        self._ui_call(lambda i=info: self._apply_public_ip_ui(i))

    def _apply_public_ip_ui(self, info: PublicIPInfo) -> None:
        if info.ok:
            city_part = f" ({info.city})" if info.city else ""
            txt = f"{info.flag} {info.ip} • {info.country_code}{city_part}"
            self.lbl_public_ip.configure(text=txt, fg=ACCENT_GREEN if self.connected else TEXT_PRIMARY)
            self.enqueue_log(f"Public IP: {info.ip} — {info.country}{city_part}", "INFO")
        else:
            self.lbl_public_ip.configure(text="IP: Unavailable", fg=ACCENT_AMBER)

    def toggle_connection(self) -> None:
        if self.connecting:
            return
        if self.connected:
            self.disconnect()
        else:
            self.connect()

    def connect(self) -> None:
        self.proxy.update_config(self.config)
        country_code = self._get_selected_country_code()

        custom_uri = self.config.custom_server_uri.strip()
        custom_relay = parse_proxy_uri(custom_uri, country_code=country_code) if custom_uri else None

        if self.config.mode == "full_tunnel" and custom_uri and not custom_relay:
            ok, msg = self.full_tunnel.start()
            if not ok:
                messagebox.showwarning(APP_NAME, msg)
                self.enqueue_log(msg, "ERROR")
                return
            enable_global_proxy(self.config.proxy_host, self.config.proxy_port)
            self._finish_connect_ui("Full-Tunnel sing-box (Custom Server IP)")
            return

        if country_code != "VN":
            self.connecting = True
            c_info = COUNTRY_MAP.get(country_code, {"flag": "🌐", "name": country_code})
            self.lbl_conn_status.configure(text=f"FINDING {country_code} RELAY...", fg=MIKU_TEAL)
            self.lbl_conn_sub.configure(
                text=f"Scanning fastest relays in {c_info['flag']} {c_info['name']}...",
                fg=TEXT_PRIMARY,
            )
            self._draw_power_button()
            self.enqueue_log(f"Searching for fastest {c_info['flag']} {c_info['name']} relays...", "INFO")

            def worker() -> None:
                relays: List[CountryRelay] = []
                if custom_relay:
                    relays.append(custom_relay)
                cached = self.country_relays_cache.get(country_code)
                if cached:
                    relays.extend(cached)
                if not relays:
                    relays = fetch_verified_country_relays(country_code, max_results=6)
                    if relays:
                        self.country_relays_cache[country_code] = relays
                self._ui_call(lambda r=relays: self._complete_country_connect(country_code, r))

            threading.Thread(target=worker, daemon=True).start()
            return

        self.proxy.set_upstream_relays([])
        ok, msg = self.proxy.start()
        if not ok:
            messagebox.showerror(APP_NAME, f"Failed to start proxy:\n{msg}")
            return
        if self.config.mode == "full_tunnel":
            enable_global_proxy(self.config.proxy_host, self.config.proxy_port)
        else:
            self._apply_windows_proxy()
        self._finish_connect_ui(
            "Steam Store unblocked (DoH + TLS Split) • Native <75ms game ping"
            if self.config.mode == "dpi_bypass"
            else "Full-Tunnel Gaming active (<75ms optimized)"
        )

    def _complete_country_connect(self, country_code: str, relays: List[CountryRelay]) -> None:
        self.connecting = False
        c_info = COUNTRY_MAP.get(country_code, {"flag": "🌐", "name": country_code})
        if not relays:
            self.lbl_conn_status.configure(text="NO RELAY FOUND", fg=ACCENT_RED)
            self.lbl_conn_sub.configure(
                text=f"No public {country_code} relays responded. Try another region or add a custom URI.",
                fg=ACCENT_AMBER,
            )
            self._draw_power_button()
            self.enqueue_log(f"No active relays found in {country_code}.", "WARN")
            messagebox.showwarning(
                APP_NAME,
                f"No responsive public relays found in {c_info['flag']} {c_info['name']}.\n"
                "Try another region (SG, US, JP, DE) or add a custom server URI in Regions & Ping.",
            )
            return

        self.proxy.set_upstream_relays(relays)
        ok, msg = self.proxy.start()
        if not ok:
            messagebox.showerror(APP_NAME, f"Failed to start proxy:\n{msg}")
            return
        enable_global_proxy(self.config.proxy_host, self.config.proxy_port)
        top = relays[0]
        self.enqueue_log(
            f"Connected {len(relays)} {country_code} relay(s)! Active: {top.label} ({top.ping_ms} ms)",
            "SUCCESS",
        )
        self.lbl_active_node.configure(text=f"Region Relay: {top.host}:{top.port} ({top.ping_ms} ms)")
        self._finish_connect_ui(f"Routing via {c_info['flag']} {c_info['name']} ({top.host}:{top.port})")

    def _finish_connect_ui(self, subtitle: str) -> None:
        self.connected = True
        self.connected_since = time.monotonic()
        self._draw_power_button()
        self.lbl_conn_status.configure(text="CONNECTED • PROTECTED", fg=ACCENT_GREEN)
        self.lbl_conn_sub.configure(text=subtitle, fg=TEXT_PRIMARY)
        self.lbl_side_status.configure(text="●  CONNECTED", fg=ACCENT_GREEN)
        self.enqueue_log(f"{APP_NAME} connected successfully!", "SUCCESS")

        self.run_steam_test()
        threading.Thread(target=self._check_public_ip_bg, daemon=True).start()

    def disconnect(self) -> None:
        self.connecting = False
        self.proxy.set_upstream_relays([])
        self.proxy.stop()
        self.full_tunnel.stop()
        restore_proxy()
        self.connected = False
        self.connected_since = None
        self._draw_power_button()
        self.lbl_conn_status.configure(text="READY TO CONNECT", fg=MIKU_TEAL)
        self.lbl_conn_sub.configure(
            text="Unblock Steam & keep game ping <75ms", fg=TEXT_MUTED
        )
        self.lbl_side_status.configure(text="●  DISCONNECTED", fg=TEXT_MUTED)
        self.lbl_timer.configure(text="00:00:00")
        self.enqueue_log("Disconnected and restored original Windows proxy.", "INFO")
        threading.Thread(target=self._check_public_ip_bg, daemon=True).start()

    # ------------------------------------------------------------------
    # BACKGROUND WORKERS & OPTIMIZER HANDLERS
    # ------------------------------------------------------------------
    def _start_ping_thread(self) -> None:
        def worker() -> None:
            self._stop_monitors.wait(0.4)
            while not self._stop_monitors.is_set():
                res = measure_node(
                    self.current_node,
                    self.proxy.doh,
                    samples=2,
                    target_ms=self.config.target_ping_ms,
                )
                self.ping_history.append(res.ping_ms)
                self._ui_call(lambda r=res: self._update_ping_ui(r))
                self._stop_monitors.wait(2.0)

        threading.Thread(target=worker, name="MikuVPN-PingMonitor", daemon=True).start()

    def _update_ping_ui(self, res: NodePingResult) -> None:
        if res.ping_ms is None:
            self.lbl_ping_big.configure(text="Timeout", fg=ACCENT_RED)
            self.lbl_ping_badge.configure(text="OFFLINE", bg=ACCENT_RED, fg=TEXT_PRIMARY)
            self.lbl_jitter.configure(text="Jitter: -- ms   •   Packet Loss: 100%")
        else:
            color = ACCENT_GREEN if res.ping_ms < 50 else (MIKU_TEAL if res.ping_ms < self.config.target_ping_ms else ACCENT_RED)
            self.lbl_ping_big.configure(text=f"{res.ping_ms:.0f} ms", fg=color)
            if res.under_target:
                self.lbl_ping_badge.configure(
                    text=f"✓ OPTIMAL <{self.config.target_ping_ms}MS",
                    bg=ACCENT_GREEN,
                    fg="#061018",
                )
            else:
                self.lbl_ping_badge.configure(
                    text=f"⚠ ABOVE {self.config.target_ping_ms}MS",
                    bg=ROG_PINK,
                    fg=TEXT_PRIMARY,
                )
            self.lbl_jitter.configure(
                text=f"Jitter: {res.jitter_ms:.1f} ms   •   Packet Loss: {res.loss_pct:.0f}%"
            )
        self._draw_ping_chart()

    def _run_node_benchmark_bg(self) -> None:
        self.enqueue_log("Benchmarking SEA/VN gaming relays...", "INFO")
        results = benchmark_all_nodes(
            self.proxy.doh,
            DEFAULT_GAMING_NODES,
            samples=3,
            target_ms=self.config.target_ping_ms,
        )
        self.node_results = results
        best = pick_fastest_under_target(results, self.config.target_ping_ms)
        if best and self.config.auto_select_fastest:
            for n in DEFAULT_GAMING_NODES:
                if n["id"] == best.node_id:
                    self.current_node = n
                    break
            self.enqueue_log(
                f"Auto-selected fastest gaming relay: {best.name} ({best.ping_ms} ms)",
                "SUCCESS",
            )
        self._ui_call(self._populate_node_table)

    def _populate_node_table(self) -> None:
        for item in self.node_tree.get_children():
            self.node_tree.delete(item)
        for r in self.node_results:
            ping_s = f"{r.ping_ms:.1f} ms" if r.ping_ms is not None else "Timeout"
            jit_s = f"{r.jitter_ms:.1f} ms" if r.jitter_ms is not None else "--"
            st_s = "✓ PASS (<75ms)" if r.under_target else ("⚠ >75ms" if r.ping_ms else "✗ Offline")
            self.node_tree.insert(
                "", tk.END, iid=r.node_id,
                values=(r.name, r.region, ping_s, jit_s, st_s, r.note),
            )
        if self._get_selected_country_code() == "VN":
            self.lbl_active_node.configure(text=f"Node: {self.current_node['name']}")

    def _on_select_node(self, _event) -> None:
        sel = self.node_tree.selection()
        if not sel:
            return
        nid = sel[0]
        for n in DEFAULT_GAMING_NODES:
            if n["id"] == nid:
                self.current_node = n
                self.lbl_active_node.configure(text=f"Node: {n['name']}")
                self.enqueue_log(f"Monitoring ping node: {n['name']}", "INFO")
                break

    def run_steam_test(self) -> None:
        self.lbl_steam_store.configure(text="•  store.steampowered.com: Testing...", fg=MIKU_TEAL)
        self.lbl_steam_comm.configure(text="•  steamcommunity.com: Testing...", fg=MIKU_TEAL)

        def worker() -> None:
            res = verify_steam_access(
                self.config.proxy_host,
                self.config.proxy_port,
                use_proxy=self.connected,
            )
            self._ui_call(lambda: self._update_steam_ui(res))

        threading.Thread(target=worker, daemon=True).start()

    def _update_steam_ui(self, res: SteamCheckResult) -> None:
        if res.store_ok:
            self.lbl_steam_store.configure(
                text=f"✓  store.steampowered.com: UNBLOCKED ({res.store_ms} ms) — {res.store_status}",
                fg=ACCENT_GREEN,
            )
            self.enqueue_log(f"Steam Store reachable ({res.store_ms} ms)", "SUCCESS")
        else:
            self.lbl_steam_store.configure(
                text=f"✗  store.steampowered.com: {res.store_status}",
                fg=ACCENT_RED,
            )

        if res.community_ok:
            self.lbl_steam_comm.configure(
                text=f"✓  steamcommunity.com: UNBLOCKED ({res.community_ms} ms) — {res.community_status}",
                fg=ACCENT_GREEN,
            )
        else:
            self.lbl_steam_comm.configure(
                text=f"✗  steamcommunity.com: {res.community_status}",
                fg=ACCENT_RED,
            )

    def _refresh_opt_status_bg(self) -> None:
        st = check_optimization_status()
        self._ui_call(lambda: self._apply_opt_status_ui(st))

    def _apply_opt_status_ui(self, st) -> None:
        self.lbl_opt_adapter.configure(text=f"• Active Adapter: {st.active_adapter}", fg=TEXT_PRIMARY)
        self.lbl_opt_dns.configure(
            text=f"• Windows DNS: {st.current_dns}",
            fg=ACCENT_GREEN if ("1.1.1.1" in st.current_dns or "8.8.8.8" in st.current_dns) else TEXT_MUTED,
        )
        self.lbl_opt_nagle.configure(
            text=f"• Nagle's Algorithm (TCPNoDelay): {'DISABLED (Low Latency ✓)' if st.nagle_disabled else 'Windows Default'}",
            fg=ACCENT_GREEN if st.nagle_disabled else TEXT_MUTED,
        )
        self.lbl_opt_throttle.configure(
            text=f"• Network Throttling Index: {'OPTIMIZED ✓' if st.net_throttling_disabled else 'Windows Default'}",
            fg=ACCENT_GREEN if st.net_throttling_disabled else TEXT_MUTED,
        )
        self.lbl_opt_power.configure(
            text=f"• CPU Power Plan: {st.power_plan}",
            fg=ACCENT_GREEN if "high" in st.power_plan.lower() or "ultimate" in st.power_plan.lower() else TEXT_MUTED,
        )

    def _elevate_admin(self) -> None:
        if is_admin():
            messagebox.showinfo(APP_NAME, f"{APP_NAME} is already running with Administrator privileges.")
            return
        if relaunch_as_admin():
            self.on_close()
        else:
            messagebox.showwarning(APP_NAME, "Could not request Administrator privileges.")

    def _run_full_game_optimize_bg(self) -> None:
        def worker() -> None:
            msgs: List[str] = []
            ok_p, msg_p = enable_high_performance_power()
            msgs.append(msg_p)
            self.enqueue_log(msg_p, "SUCCESS" if ok_p else "INFO")

            cnt, boosted = boost_running_game_processes()
            if cnt > 0:
                m = f"✓ Boosted CPU priority for {cnt} game/Steam process(es): {', '.join(boosted[:4])}"
                msgs.append(m)
                self.enqueue_log(m, "SUCCESS")
            else:
                msgs.append("• No running games detected (click Boost again once in-game).")

            if is_admin():
                _, tcp_logs = apply_low_latency_tcp_tweaks()
                msgs.extend(tcp_logs)
                for l in tcp_logs:
                    self.enqueue_log(l, "SUCCESS" if l.startswith("✓") else "WARN")
                ok_d, msg_d = set_fast_gaming_dns("1.1.1.1", "8.8.8.8")
                msgs.append(msg_d)
                self.enqueue_log(msg_d, "SUCCESS" if ok_d else "WARN")
            else:
                msgs.append(
                    "⚠ Click 'Run as Admin' above to unlock Nagle disable, NetworkThrottling removal, and 1.1.1.1 DNS."
                )

            self._refresh_opt_status_bg()
            self._ui_call(lambda: messagebox.showinfo(f"{APP_NAME} — Optimization Complete", "\n".join(msgs)))

        threading.Thread(target=worker, daemon=True).start()

    def _boost_games_now(self) -> None:
        cnt, boosted = boost_running_game_processes()
        if cnt > 0:
            msg = f"Boosted CPU priority for {cnt} process(es):\n" + "\n".join(boosted)
            self.enqueue_log(f"CPU Boost applied to {cnt} game/Steam process(es).", "SUCCESS")
            messagebox.showinfo(APP_NAME, msg)
        else:
            messagebox.showinfo(APP_NAME, "No running games or Steam processes found to boost.")

    def _apply_gaming_dns_bg(self) -> None:
        if not is_admin():
            if messagebox.askyesno(APP_NAME, "Changing Windows adapter DNS requires Admin rights. Relaunch as Admin?"):
                self._elevate_admin()
            return

        def worker() -> None:
            ok, msg = set_fast_gaming_dns("1.1.1.1", "8.8.8.8")
            self.enqueue_log(msg, "SUCCESS" if ok else "ERROR")
            self._refresh_opt_status_bg()
            self._ui_call(lambda: messagebox.showinfo(APP_NAME, msg))

        threading.Thread(target=worker, daemon=True).start()

    def _revert_game_optimize_bg(self) -> None:
        if not is_admin():
            if messagebox.askyesno(APP_NAME, "Restoring system network defaults requires Admin rights. Relaunch as Admin?"):
                self._elevate_admin()
            return

        def worker() -> None:
            _, logs = restore_network_defaults()
            for l in logs:
                self.enqueue_log(l, "INFO")
            self._refresh_opt_status_bg()
            self._ui_call(lambda: messagebox.showinfo(APP_NAME, "\n".join(logs)))

        threading.Thread(target=worker, daemon=True).start()

    def _save_server_uri(self) -> None:
        uri = self.ent_server_uri.get().strip()
        self.config.custom_server_uri = uri
        self.config.save()
        if not uri:
            self.enqueue_log("Cleared custom server URI.", "INFO")
            return
        relay = parse_proxy_uri(uri, country_code=self._get_selected_country_code())
        if relay:
            msg = f"Saved custom {relay.protocol.upper()} server ({relay.host}:{relay.port})."
            self.enqueue_log(msg, "SUCCESS")
            messagebox.showinfo(APP_NAME, msg)
            return
        outbound, msg = self.full_tunnel.parse_server_uri(uri)
        if outbound:
            self.enqueue_log(msg, "SUCCESS")
            messagebox.showinfo(APP_NAME, msg)
        else:
            self.enqueue_log(msg, "ERROR")
            messagebox.showwarning(APP_NAME, msg)

    def _download_singbox_bg(self) -> None:
        self.btn_dl_singbox.set_text("Downloading...")
        self.btn_dl_singbox.set_disabled(True)

        def worker() -> None:
            ok, msg = self.full_tunnel.download_singbox_latest()
            self._ui_call(lambda: self._finish_dl_singbox(ok, msg))

        threading.Thread(target=worker, daemon=True).start()

    def _finish_dl_singbox(self, ok: bool, msg: str) -> None:
        self.btn_dl_singbox.set_text("sing-box Ready ✓" if ok else "Get sing-box")
        self.btn_dl_singbox.set_disabled(False)
        if ok:
            messagebox.showinfo(APP_NAME, msg)
        else:
            messagebox.showerror(APP_NAME, msg)

    def _save_dpi_settings(self) -> None:
        self.config.doh_provider = self.doh_var.get()
        self.config.dpi_fragment_enabled = self.dpi_frag_var.get()
        self.config.save()
        self.proxy.update_config(self.config)
        self.enqueue_log(
            f"Updated DoH={self.config.doh_provider}, TLS Split={self.config.dpi_fragment_enabled}",
            "INFO",
        )

    def _benchmark_doh_bg(self) -> None:
        self.enqueue_log("Benchmarking DoH providers...", "INFO")

        def worker() -> None:
            res = self.proxy.doh.benchmark_providers()
            best_k = None
            best_ms = 99999.0
            for k, ms in res.items():
                self.enqueue_log(
                    f"DoH {DOH_PROVIDERS[k]['name']}: {f'{ms} ms' if ms else 'Timeout'}",
                    "INFO",
                )
                if ms is not None and ms < best_ms:
                    best_ms = ms
                    best_k = k
            if best_k:
                self.config.doh_provider = best_k
                self.config.save()
                self.proxy.update_config(self.config)
                self._ui_call(lambda: self.doh_var.set(best_k))
                self.enqueue_log(
                    f"Selected fastest DoH: {DOH_PROVIDERS[best_k]['name']} ({best_ms} ms)",
                    "SUCCESS",
                )

        threading.Thread(target=worker, daemon=True).start()

    def _save_domains(self) -> None:
        raw = self.txt_domains.get("1.0", tk.END)
        domains = [line.strip().lower() for line in raw.splitlines() if line.strip()]
        self.config.bypass_domains = domains
        self.config.save()
        self.proxy.update_config(self.config)
        self.enqueue_log(f"Saved {len(domains)} bypass domains.", "SUCCESS")

    def _do_flush_dns(self) -> None:
        ok, msg = flush_windows_dns()
        self.proxy.doh.clear_cache()
        self.enqueue_log("Windows DNS cache flushed." if ok else msg, "SUCCESS" if ok else "ERROR")
        messagebox.showinfo(APP_NAME, "Windows DNS cache flushed successfully." if ok else msg)

    def _do_restore_proxy(self) -> None:
        ok = restore_proxy()
        msg = "Restored original Windows proxy settings." if ok else "Failed to restore Windows proxy."
        self.enqueue_log(msg, "SUCCESS" if ok else "ERROR")
        messagebox.showinfo(APP_NAME, msg)

    def enqueue_log(self, msg: str, level: str = "INFO") -> None:
        ts = datetime.datetime.now().strftime("%H:%M:%S")
        self.log_queue.put((ts, level, msg))

    def _tick_ui(self) -> None:
        while not self.log_queue.empty():
            try:
                ts, lvl, msg = self.log_queue.get_nowait()
                self.txt_logs.insert(tk.END, f"[{ts}] [{lvl}] {msg}\n", lvl)
                self.txt_logs.see(tk.END)
            except queue.Empty:
                break

        if self.connected and self.connected_since is not None:
            elapsed = int(time.monotonic() - self.connected_since)
            hrs, rem = divmod(elapsed, 3600)
            mins, secs = divmod(rem, 60)
            self.lbl_timer.configure(text=f"{hrs:02d}:{mins:02d}:{secs:02d}")
            up_bps, down_bps = self.proxy.sample_speed()
            self.lbl_stat_down.configure(text=format_speed(down_bps))
            self.lbl_stat_up.configure(text=format_speed(up_bps))
            self.lbl_stat_bypass.configure(text=str(self.proxy.stats.bypassed_connections))
        else:
            self.lbl_stat_down.configure(text="0 B/s")
            self.lbl_stat_up.configure(text="0 B/s")

        self.root.after(500, self._tick_ui)

    # ------------------------------------------------------------------
    # v1.1.0 HANDLERS: TRAY, AUTO-GAME, HOTKEY, WALLPAPER, SPEEDTEST, UPDATER
    # ------------------------------------------------------------------
    def _start_tray_icon(self) -> None:
        if not HAS_TRAY or self._tray_icon is not None:
            return
        img = create_tray_icon_image()
        if img is None:
            return

        menu = pystray.Menu(
            pystray.MenuItem("Open Miku VPN", lambda _icon, _item: self._ui_call(self._restore_from_tray), default=True),
            pystray.MenuItem("Toggle Connect (Ctrl+Shift+M)", lambda _icon, _item: self._ui_call(self.toggle_connection)),
            pystray.MenuItem("Quick Boost Game CPU", lambda _icon, _item: self._ui_call(self._boost_games_now)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit Miku VPN", lambda _icon, _item: self._ui_call(self.quit_app)),
        )
        self._tray_icon = pystray.Icon("MikuVPN", img, f"{APP_NAME} v{APP_VERSION}", menu)
        threading.Thread(target=self._tray_icon.run, name="MikuVPN-Tray", daemon=True).start()

    def _restore_from_tray(self) -> None:
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()
        self.root.after(40, self._update_backgrounds)

    def _on_game_launched_bg(self, exe_name: str) -> None:
        self.enqueue_log(f"[AUTO-GAME] Detected {exe_name} -> boosted CPU priority!", "SUCCESS")
        if self.config.auto_game_switch_vn and self.connected and self._get_selected_country_code() != "VN":
            def switch_vn() -> None:
                c = COUNTRY_MAP["VN"]
                self.country_var.set(f"{c['flag']} {c['code']} — {c['name']}")
                self.config.selected_country = "VN"
                self.config.save()
                self.enqueue_log(
                    f"[AUTO-GAME] Switched from foreign IP to 0ms VN DPI Bypass for {exe_name}!",
                    "SUCCESS",
                )
                self.disconnect()
                self.connect()
            self._ui_call(switch_vn)

    def _on_global_hotkey(self) -> None:
        self.enqueue_log("[HOTKEY] Ctrl+Shift+M pressed -> toggling connection.", "INFO")
        self.toggle_connection()

    def _save_settings_toggles(self) -> None:
        self.config.auto_game_detect = self.var_auto_game.get()
        self.config.auto_game_switch_vn = self.var_auto_game_vn.get()
        self.config.minimize_to_tray = self.var_tray.get()
        self.config.global_hotkey_enabled = self.var_hotkey.get()
        self.config.save()
        self.enqueue_log("Saved automation & system preferences.", "INFO")

    def _toggle_startup(self) -> None:
        want = self.var_startup.get()
        ok, msg = set_startup_enabled(want)
        self.config.start_with_windows = want if ok else not want
        self.config.save()
        self.enqueue_log(msg, "SUCCESS" if ok else "ERROR")
        if not ok:
            self.var_startup.set(not want)
            messagebox.showwarning(APP_NAME, msg)

    def _toggle_adblock_doh(self) -> None:
        enabled = self.var_adblock.get()
        self.config.adblock_doh_enabled = enabled
        self.config.doh_provider = "adguard" if enabled else "cloudflare"
        self.config.save()
        self.doh_var.set(self.config.doh_provider)
        self.proxy.update_config(self.config)
        self.proxy.doh.clear_cache()
        self.enqueue_log(
            "Enabled AdGuard Ad & Tracker Blocker DoH (94.140.14.14)."
            if enabled
            else "Switched DoH back to Cloudflare (1.1.1.1).",
            "SUCCESS",
        )

    def _choose_custom_wallpaper(self) -> None:
        path = filedialog.askopenfilename(
            title="Select Custom Wallpaper Image",
            filetypes=[("Image Files", "*.jpg;*.jpeg;*.png;*.webp;*.bmp")],
        )
        if not path:
            return
        if self.bg_renderer.load_image(path):
            self.config.custom_wallpaper_path = path
            self.config.save()
            self._last_slice_geom.clear()
            self._update_backgrounds()
            self.enqueue_log(f"Applied custom wallpaper: {path}", "SUCCESS")
        else:
            messagebox.showerror(APP_NAME, "Could not load the selected image file.")

    def _reset_default_wallpaper(self) -> None:
        self.config.custom_wallpaper_path = ""
        self.config.bg_blur_radius = 1.4
        self.config.bg_overlay_alpha = 0.46
        self.config.save()
        self.scl_blur.set(1.4)
        self.scl_dark.set(0.46)
        self.bg_renderer.load_image("bg_miku.jpg")
        self.bg_renderer.set_style(1.4, 0.46)
        self._last_slice_geom.clear()
        self._update_backgrounds()
        self.enqueue_log("Reset wallpaper to default ROG x Hatsune Miku Edition.", "INFO")

    def _on_wallpaper_slider_change(self) -> None:
        blur = float(self.scl_blur.get())
        dark = float(self.scl_dark.get())
        self.config.bg_blur_radius = blur
        self.config.bg_overlay_alpha = dark
        self.config.save()
        self.bg_renderer.set_style(blur, dark)
        self._last_slice_geom.clear()
        if self._resize_job is not None:
            try:
                self.root.after_cancel(self._resize_job)
            except Exception:
                pass
        self._resize_job = self.root.after(80, self._update_backgrounds)

    def _run_speedtest_bg(self) -> None:
        self.btn_speedtest.set_text("Testing...")
        self.btn_speedtest.set_disabled(True)
        self.lbl_speedtest_res.configure(text="Downloading 4MB test payload from Cloudflare edge...", fg=MIKU_TEAL)

        def worker() -> None:
            res = run_quick_speedtest(
                self.config.proxy_host,
                self.config.proxy_port,
                use_proxy=self.connected,
            )
            self._ui_call(lambda r=res: self._apply_speedtest_ui(r))

        threading.Thread(target=worker, daemon=True).start()

    def _apply_speedtest_ui(self, res: SpeedtestResult) -> None:
        self.btn_speedtest.set_text("⚡ Run Download Speedtest")
        self.btn_speedtest.set_disabled(False)
        if res.ok:
            txt = f"✓ Download: {res.download_mbps} Mbps   •   TTFB Latency: {res.latency_ms} ms"
            self.lbl_speedtest_res.configure(text=txt, fg=ACCENT_GREEN)
            self.enqueue_log(f"Speedtest: {res.download_mbps} Mbps ({res.latency_ms} ms)", "SUCCESS")
        else:
            self.lbl_speedtest_res.configure(text=f"✗ Speedtest failed: {res.error}", fg=ACCENT_RED)

    def _check_updates_bg(self, silent: bool = False) -> None:
        res = check_github_update()
        self._ui_call(lambda r=res, s=silent: self._apply_update_ui(r, s))

    def _apply_update_ui(self, res: UpdateCheckResult, silent: bool) -> None:
        if not res.ok:
            if not silent:
                self.lbl_update_status.configure(text="Could not reach GitHub Releases.", fg=ACCENT_AMBER)
            return
        if res.has_update:
            self.lbl_update_status.configure(
                text=f"🎉 New version available: {res.latest_version} (Current: v{APP_VERSION})",
                fg=ACCENT_GREEN,
            )
            self.enqueue_log(f"Update available on GitHub: {res.latest_version}", "SUCCESS")
            if not silent:
                if messagebox.askyesno(
                    APP_NAME,
                    f"New version {res.latest_version} is available on GitHub!\nOpen download page now?",
                ):
                    webbrowser.open(res.release_url)
        else:
            self.lbl_update_status.configure(
                text=f"✓ Up to date (v{APP_VERSION} • Latest: {res.latest_version})",
                fg=ACCENT_GREEN,
            )
            if not silent:
                messagebox.showinfo(APP_NAME, f"You are running the latest version (v{APP_VERSION})!")

    def on_close(self) -> None:
        """Minimize to System Tray if enabled; otherwise quit cleanly."""
        if self.config.minimize_to_tray and HAS_TRAY and self._tray_icon is not None:
            self.root.withdraw()
            self.enqueue_log("Minimized to Windows System Tray (running in background).", "INFO")
            return
        self.quit_app()

    def quit_app(self) -> None:
        self._stop_monitors.set()
        self.auto_game_monitor.stop()
        self.hotkey_listener.stop()
        if self._tray_icon is not None:
            try:
                self._tray_icon.stop()
            except Exception:
                pass
            self._tray_icon = None
        if self.connected:
            self.disconnect()
        else:
            restore_proxy()
        try:
            self.root.destroy()
        except Exception:
            pass
