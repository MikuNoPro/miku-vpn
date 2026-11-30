"""Modern Dark Gaming Desktop UI for GEI VPN (built with standard Tkinter + Canvas)."""

from __future__ import annotations

import atexit
import datetime
import queue
import threading
import time
import tkinter as tk
from tkinter import messagebox, scrolledtext, ttk
import webbrowser
from collections import deque
from typing import Deque, Dict, List, Optional

from core.config import (
    APP_NAME,
    APP_VERSION,
    DEFAULT_GAMING_NODES,
    DOH_PROVIDERS,
    AppConfig,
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
from ui.bg_helper import BackgroundRenderer

# Color Palette
BG_MAIN = "#0B0F19"
BG_SIDEBAR = "#111827"
BG_CARD = "#161F30"
BG_CARD_ALT = "#1E293B"
BORDER = "#26334D"
TEXT_PRIMARY = "#F8FAFC"
TEXT_MUTED = "#94A3B8"
ACCENT_GREEN = "#10B981"
ACCENT_GREEN_DARK = "#065F46"
ACCENT_CYAN = "#06B6D4"
ACCENT_BLUE = "#3B82F6"
ACCENT_AMBER = "#F59E0B"
ACCENT_RED = "#EF4444"
ACCENT_PURPLE = "#8B5CF6"


def format_speed(bps: float) -> str:
    if bps < 1024:
        return f"{bps:.0f} B/s"
    if bps < 1024 * 1024:
        return f"{bps / 1024:.1f} KB/s"
    return f"{bps / (1024 * 1024):.2f} MB/s"


class GeiVpnApp:
    """Main GEI VPN Desktop Application."""

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title(f"{APP_NAME} v{APP_VERSION} — Steam Unblock & Gaming <75ms")
        self.root.geometry("1040x680")
        self.root.minsize(960, 620)
        self.root.configure(bg=BG_MAIN)

        self.config = AppConfig.load()
        self.log_queue: queue.Queue[tuple[str, str, str]] = queue.Queue()

        self.proxy = DPIBypassProxy(self.config, log_callback=self.enqueue_log)
        self.full_tunnel = FullTunnelEngine(self.config, log_callback=self.enqueue_log)

        self.connected = False
        self.connected_since: Optional[float] = None
        self.ping_history: Deque[Optional[float]] = deque(maxlen=40)
        self.current_node: Dict = DEFAULT_GAMING_NODES[0]
        self.node_results: List[NodePingResult] = []
        self._stop_monitors = threading.Event()
        self.bg_renderer = BackgroundRenderer(
            "bg_miku.jpg", blur_radius=1.8, overlay_alpha=0.52, card_overlay_alpha=0.76
        )
        self._bg_labels: Dict[str, tuple[tk.Label, tk.Widget, bool]] = {}
        self._resize_job: Optional[str] = None
        self._last_bg_size: tuple[int, int] = (0, 0)
        self._power_bg_photo = None
        self._ping_bg_photo = None

        # Ensure Windows proxy is ALWAYS restored when app exits
        atexit.register(restore_proxy)
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

        self._setup_styles()
        self._build_layout()
        self._show_tab("dashboard")
        self.root.bind("<Configure>", self._on_root_configure)
        self.root.after(60, self._update_backgrounds)

        # Start periodic UI & background ping monitor
        self.enqueue_log(f"Khởi động {APP_NAME} v{APP_VERSION} sẵn sàng.", "INFO")
        self._start_ping_thread()
        self._tick_ui()

        # Run initial node benchmark in background
        threading.Thread(target=self._run_node_benchmark_bg, daemon=True).start()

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
            font=("Segoe UI", 10),
        )
        style.configure(
            "Dark.Treeview.Heading",
            background=BG_CARD_ALT,
            foreground=TEXT_MUTED,
            borderwidth=0,
            font=("Segoe UI Semibold", 9),
        )
        style.map("Dark.Treeview", background=[("selected", "#24344D")])

    def _build_layout(self) -> None:
        # Left Sidebar
        self.sidebar = tk.Frame(self.root, bg=BG_SIDEBAR, width=215)
        self.sidebar.pack(side=tk.LEFT, fill=tk.Y)
        self.sidebar.pack_propagate(False)

        # Brand Header
        brand_frame = tk.Frame(self.sidebar, bg=BG_SIDEBAR, pady=22, padx=18)
        brand_frame.pack(fill=tk.X)
        tk.Label(
            brand_frame,
            text="⚡ GEI VPN",
            font=("Segoe UI Black", 18),
            fg=ACCENT_CYAN,
            bg=BG_SIDEBAR,
        ).pack(anchor="w")
        tk.Label(
            brand_frame,
            text="Steam Unblock • Ping <75ms",
            font=("Segoe UI", 9),
            fg=TEXT_MUTED,
            bg=BG_SIDEBAR,
        ).pack(anchor="w", pady=(2, 0))

        tk.Frame(self.sidebar, bg=BORDER, height=1).pack(fill=tk.X, padx=16, pady=(0, 12))

        # Navigation Buttons
        self.nav_buttons: Dict[str, tk.Button] = {}
        nav_items = [
            ("dashboard", "  ⚡  Kết nối chính"),
            ("nodes", "  🌐  Máy chủ & Ping"),
            ("optimize", "  🚀  Tối ưu Game"),
            ("steam", "  🎮  Steam & Bypass"),
            ("logs", "  📜  Nhật ký"),
        ]
        for key, label in nav_items:
            btn = tk.Button(
                self.sidebar,
                text=label,
                anchor="w",
                font=("Segoe UI Semibold", 10),
                fg=TEXT_MUTED,
                bg=BG_SIDEBAR,
                activebackground=BG_CARD_ALT,
                activeforeground=TEXT_PRIMARY,
                bd=0,
                padx=18,
                pady=11,
                cursor="hand2",
                command=lambda k=key: self._show_tab(k),
            )
            btn.pack(fill=tk.X, padx=10, pady=3)
            self.nav_buttons[key] = btn

        # Sidebar bottom status badge
        bottom_box = tk.Frame(self.sidebar, bg=BG_CARD, padx=12, pady=12)
        bottom_box.pack(side=tk.BOTTOM, fill=tk.X, padx=12, pady=14)
        self.lbl_side_status = tk.Label(
            bottom_box,
            text="● ĐANG TẮT",
            font=("Segoe UI Bold", 9),
            fg=TEXT_MUTED,
            bg=BG_CARD,
        )
        self.lbl_side_status.pack(anchor="w")
        self.lbl_side_mode = tk.Label(
            bottom_box,
            text="DPI Bypass + DoH",
            font=("Segoe UI", 8),
            fg=ACCENT_CYAN,
            bg=BG_CARD,
        )
        self.lbl_side_mode.pack(anchor="w", pady=(2, 0))
        self.lbl_side_ping = tk.Label(
            bottom_box,
            text="Ping mục tiêu: < 75 ms",
            font=("Segoe UI", 8),
            fg=TEXT_MUTED,
            bg=BG_CARD,
        )
        self.lbl_side_ping.pack(anchor="w", pady=(2, 0))

        # Right Content Area
        self.content = tk.Frame(self.root, bg=BG_MAIN)
        self.content.pack(side=tk.RIGHT, fill=tk.BOTH, expand=True, padx=22, pady=18)

        self.frames: Dict[str, tk.Frame] = {}
        self._build_dashboard_tab()
        self._build_nodes_tab()
        self._build_optimize_tab()
        self._build_steam_tab()
        self._build_logs_tab()

        # Attach coordinate-aligned blurred Miku wallpaper layers
        self._attach_bg("root", self.root, darker=False)
        self._attach_bg("sidebar", self.sidebar, darker=True)
        self._attach_bg("content", self.content, darker=False)
        for key, frm in self.frames.items():
            self._attach_bg(f"tab_{key}", frm, darker=False)

    def _attach_bg(self, key: str, widget: tk.Widget, darker: bool = False) -> None:
        if not self.bg_renderer.available:
            return
        lbl = tk.Label(widget, bd=0, highlightthickness=0, bg=BG_MAIN)
        lbl.place(x=0, y=0, relwidth=1.0, relheight=1.0)
        lbl.lower()
        self._bg_labels[key] = (lbl, widget, darker)

    def _on_root_configure(self, event) -> None:
        if event.widget is not self.root:
            return
        if self._resize_job is not None:
            try:
                self.root.after_cancel(self._resize_job)
            except Exception:
                pass
        self._resize_job = self.root.after(120, self._update_backgrounds)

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
            if not self.bg_renderer.prepare(rw, rh):
                return
            self._last_bg_size = (rw, rh)
            rx = self.root.winfo_rootx()
            ry = self.root.winfo_rooty()

            for key, (lbl, widget, darker) in self._bg_labels.items():
                if not widget.winfo_ismapped() and key != "root":
                    continue
                wx = 0 if key == "root" else widget.winfo_rootx() - rx
                wy = 0 if key == "root" else widget.winfo_rooty() - ry
                ww = rw if key == "root" else widget.winfo_width()
                wh = rh if key == "root" else widget.winfo_height()
                photo = self.bg_renderer.get_slice(key, wx, wy, ww, wh, darker=darker)
                if photo is not None:
                    lbl.configure(image=photo)
                    lbl.lower()

            # Refresh frosted canvas backdrops for Power button & Ping chart
            if self.power_canvas.winfo_ismapped():
                px = self.power_canvas.winfo_rootx() - rx
                py = self.power_canvas.winfo_rooty() - ry
                self._power_bg_photo = self.bg_renderer.get_slice(
                    "power_canvas", px, py, 180, 180, darker=True
                )
                self._draw_power_button(active=self.connected)
            if self.ping_canvas.winfo_ismapped():
                gx = self.ping_canvas.winfo_rootx() - rx
                gy = self.ping_canvas.winfo_rooty() - ry
                gw = max(200, self.ping_canvas.winfo_width())
                gh = max(90, self.ping_canvas.winfo_height())
                self._ping_bg_photo = self.bg_renderer.get_slice(
                    "ping_canvas", gx, gy, gw, gh, darker=True
                )
                self._draw_ping_chart()
        except Exception:
            pass

    def _show_tab(self, tab_key: str) -> None:
        for k, frame in self.frames.items():
            frame.pack_forget()
        self.frames[tab_key].pack(fill=tk.BOTH, expand=True)
        for k, btn in self.nav_buttons.items():
            if k == tab_key:
                btn.configure(bg=BG_CARD_ALT, fg=TEXT_PRIMARY)
            else:
                btn.configure(bg=BG_SIDEBAR, fg=TEXT_MUTED)
        self.root.after(20, self._update_backgrounds)

    # ------------------------------------------------------------------
    # TAB 1: DASHBOARD
    # ------------------------------------------------------------------
    def _build_dashboard_tab(self) -> None:
        f = tk.Frame(self.content, bg=BG_MAIN)
        self.frames["dashboard"] = f

        # Header Row
        hdr = tk.Frame(f, bg=BG_MAIN)
        hdr.pack(fill=tk.X, pady=(0, 14))
        tk.Label(
            hdr,
            text="Bảng điều khiển GEI VPN",
            font=("Segoe UI Bold", 16),
            fg=TEXT_PRIMARY,
            bg=BG_MAIN,
        ).pack(side=tk.LEFT)

        # Mode Selector Pill
        mode_frame = tk.Frame(hdr, bg=BG_CARD, padx=6, pady=4)
        mode_frame.pack(side=tk.RIGHT)
        self.mode_var = tk.StringVar(value=self.config.mode)
        self.btn_mode_dpi = tk.Button(
            mode_frame,
            text="⚡ DPI Bypass + DoH (0ms Game)",
            font=("Segoe UI Semibold", 9),
            bd=0,
            padx=10,
            pady=5,
            cursor="hand2",
            command=lambda: self._switch_mode("dpi_bypass"),
        )
        self.btn_mode_dpi.pack(side=tk.LEFT, padx=2)
        self.btn_mode_full = tk.Button(
            mode_frame,
            text="🌐 Full-Tunnel Gaming (<75ms)",
            font=("Segoe UI Semibold", 9),
            bd=0,
            padx=10,
            pady=5,
            cursor="hand2",
            command=lambda: self._switch_mode("full_tunnel"),
        )
        self.btn_mode_full.pack(side=tk.LEFT, padx=2)
        self._refresh_mode_buttons()

        # Top Grid: Left Connect Card | Right Ping Chart & Steam Card
        top_row = tk.Frame(f, bg=BG_MAIN)
        top_row.pack(fill=tk.BOTH, expand=True)
        self._attach_bg("dash_hdr", hdr, darker=False)
        self._attach_bg("dash_top_row", top_row, darker=False)

        # LEFT: Connect Power Card
        left_card = tk.Frame(
            top_row, bg=BG_CARD, width=295, padx=18, pady=18,
            highlightthickness=1, highlightbackground="#254060"
        )
        left_card.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 14))
        left_card.pack_propagate(False)
        self._attach_bg("dash_left_card", left_card, darker=True)

        self.lbl_conn_status = tk.Label(
            left_card,
            text="CHƯA KẾT NỐI",
            font=("Segoe UI Bold", 12),
            fg=TEXT_MUTED,
            bg=BG_CARD,
        )
        self.lbl_conn_status.pack(pady=(6, 4))

        self.lbl_conn_sub = tk.Label(
            left_card,
            text="Bấm nút bên dưới để mở Steam & tối ưu ping",
            font=("Segoe UI", 9),
            fg=TEXT_MUTED,
            bg=BG_CARD,
            wraplength=250,
            justify="center",
        )
        self.lbl_conn_sub.pack(pady=(0, 14))

        # Power Button Canvas
        self.power_canvas = tk.Canvas(
            left_card, width=180, height=180, bg=BG_CARD, highlightthickness=0, cursor="hand2"
        )
        self.power_canvas.pack(pady=8)
        self.power_canvas.bind("<Button-1>", lambda _e: self.toggle_connection())
        self._draw_power_button(active=False)

        self.lbl_timer = tk.Label(
            left_card,
            text="00:00:00",
            font=("Consolas", 14, "bold"),
            fg=TEXT_PRIMARY,
            bg=BG_CARD,
        )
        self.lbl_timer.pack(pady=(10, 4))

        self.lbl_active_node = tk.Label(
            left_card,
            text="Node: Vietnam Edge (CF Anycast)",
            font=("Segoe UI", 9),
            fg=ACCENT_CYAN,
            bg=BG_CARD,
        )
        self.lbl_active_node.pack(pady=(2, 10))

        # Quick Routing Scope
        scope_box = tk.Frame(left_card, bg=BG_CARD_ALT, padx=10, pady=8)
        scope_box.pack(fill=tk.X, side=tk.BOTTOM)
        tk.Label(
            scope_box,
            text="Phạm vi định tuyến Proxy:",
            font=("Segoe UI Semibold", 8),
            fg=TEXT_MUTED,
            bg=BG_CARD_ALT,
        ).pack(anchor="w")
        self.scope_var = tk.StringVar(value=self.config.proxy_scope)
        tk.Radiobutton(
            scope_box,
            text="Thông minh (Steam Bypass, Game Direct)",
            variable=self.scope_var,
            value="pac_smart",
            font=("Segoe UI", 8),
            fg=TEXT_PRIMARY,
            bg=BG_CARD_ALT,
            selectcolor=BG_MAIN,
            activebackground=BG_CARD_ALT,
            activeforeground=TEXT_PRIMARY,
            command=self._on_scope_change,
        ).pack(anchor="w", pady=(3, 0))
        tk.Radiobutton(
            scope_box,
            text="Toàn máy (Global Proxy + DoH)",
            variable=self.scope_var,
            value="global_proxy",
            font=("Segoe UI", 8),
            fg=TEXT_PRIMARY,
            bg=BG_CARD_ALT,
            selectcolor=BG_MAIN,
            activebackground=BG_CARD_ALT,
            activeforeground=TEXT_PRIMARY,
            command=self._on_scope_change,
        ).pack(anchor="w")

        # RIGHT COLUMN: Ping Monitor + Steam Status + Traffic Stats
        right_col = tk.Frame(top_row, bg=BG_MAIN)
        right_col.pack(side=tk.RIGHT, fill=tk.BOTH, expand=True)
        self._attach_bg("dash_right_col", right_col, darker=False)

        # Card 1: Real-Time Gaming Ping (<75ms)
        ping_card = tk.Frame(
            right_col, bg=BG_CARD, padx=16, pady=14,
            highlightthickness=1, highlightbackground="#254060"
        )
        ping_card.pack(fill=tk.BOTH, expand=True, pady=(0, 12))
        self._attach_bg("dash_ping_card", ping_card, darker=True)

        ping_hdr = tk.Frame(ping_card, bg=BG_CARD)
        ping_hdr.pack(fill=tk.X)
        tk.Label(
            ping_hdr,
            text="Độ trễ Gaming thực tế (Mục tiêu < 75ms)",
            font=("Segoe UI Semibold", 10),
            fg=TEXT_PRIMARY,
            bg=BG_CARD,
        ).pack(side=tk.LEFT)
        self.lbl_ping_badge = tk.Label(
            ping_hdr,
            text="Đang đo...",
            font=("Segoe UI Bold", 9),
            fg=BG_MAIN,
            bg=ACCENT_CYAN,
            padx=8,
            pady=2,
        )
        self.lbl_ping_badge.pack(side=tk.RIGHT)

        metrics_row = tk.Frame(ping_card, bg=BG_CARD)
        metrics_row.pack(fill=tk.X, pady=(8, 6))
        self.lbl_ping_big = tk.Label(
            metrics_row,
            text="-- ms",
            font=("Segoe UI Black", 24),
            fg=ACCENT_GREEN,
            bg=BG_CARD,
        )
        self.lbl_ping_big.pack(side=tk.LEFT)
        self.lbl_jitter = tk.Label(
            metrics_row,
            text="Jitter: -- ms   |   Loss: 0%",
            font=("Segoe UI", 9),
            fg=TEXT_MUTED,
            bg=BG_CARD,
        )
        self.lbl_jitter.pack(side=tk.LEFT, padx=(18, 0), pady=(8, 0))

        self.ping_canvas = tk.Canvas(
            ping_card, height=130, bg="#0E1525", highlightthickness=1, highlightbackground=BORDER
        )
        self.ping_canvas.pack(fill=tk.BOTH, expand=True, pady=(4, 0))

        # Card 2: Steam Store Live Verification
        steam_card = tk.Frame(
            right_col, bg=BG_CARD, padx=16, pady=14,
            highlightthickness=1, highlightbackground="#254060"
        )
        steam_card.pack(fill=tk.X, pady=(0, 12))
        self._attach_bg("dash_steam_card", steam_card, darker=True)

        st_hdr = tk.Frame(steam_card, bg=BG_CARD)
        st_hdr.pack(fill=tk.X)
        tk.Label(
            st_hdr,
            text="🎮 Trạng thái Steam Store & Community",
            font=("Segoe UI Semibold", 10),
            fg=TEXT_PRIMARY,
            bg=BG_CARD,
        ).pack(side=tk.LEFT)

        btn_open_steam = tk.Button(
            st_hdr,
            text="Mở Steam Store ↗",
            font=("Segoe UI Semibold", 9),
            fg=TEXT_PRIMARY,
            bg=ACCENT_BLUE,
            activebackground="#2563EB",
            activeforeground=TEXT_PRIMARY,
            bd=0,
            padx=10,
            pady=4,
            cursor="hand2",
            command=lambda: webbrowser.open("https://store.steampowered.com"),
        )
        btn_open_steam.pack(side=tk.RIGHT, padx=(6, 0))

        self.btn_test_steam = tk.Button(
            st_hdr,
            text="Kiểm tra ngay",
            font=("Segoe UI Semibold", 9),
            fg=TEXT_PRIMARY,
            bg=BG_CARD_ALT,
            activebackground=BORDER,
            activeforeground=TEXT_PRIMARY,
            bd=0,
            padx=10,
            pady=4,
            cursor="hand2",
            command=self.run_steam_test,
        )
        self.btn_test_steam.pack(side=tk.RIGHT)

        st_body = tk.Frame(steam_card, bg=BG_CARD)
        st_body.pack(fill=tk.X, pady=(10, 0))
        self.lbl_steam_store = tk.Label(
            st_body,
            text="• store.steampowered.com: Chưa kiểm tra",
            font=("Segoe UI", 9),
            fg=TEXT_MUTED,
            bg=BG_CARD,
        )
        self.lbl_steam_store.pack(anchor="w")
        self.lbl_steam_comm = tk.Label(
            st_body,
            text="• steamcommunity.com: Chưa kiểm tra",
            font=("Segoe UI", 9),
            fg=TEXT_MUTED,
            bg=BG_CARD,
        )
        self.lbl_steam_comm.pack(anchor="w", pady=(3, 0))

        # Card 3: Live Traffic Strip
        stats_row = tk.Frame(right_col, bg=BG_MAIN)
        stats_row.pack(fill=tk.X)
        self.lbl_stat_down = self._make_stat_tile(stats_row, "TẢI XUỐNG", "0 B/s", ACCENT_CYAN)
        self.lbl_stat_up = self._make_stat_tile(stats_row, "TẢI LÊN", "0 B/s", ACCENT_PURPLE)
        self.lbl_stat_bypass = self._make_stat_tile(stats_row, "VƯỢT CHẶN DPI", "0", ACCENT_GREEN)

    def _make_stat_tile(self, parent: tk.Frame, title: str, val: str, color: str) -> tk.Label:
        tile = tk.Frame(parent, bg=BG_CARD, padx=12, pady=10)
        tile.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 8))
        tk.Label(tile, text=title, font=("Segoe UI Bold", 8), fg=TEXT_MUTED, bg=BG_CARD).pack(
            anchor="w"
        )
        lbl = tk.Label(tile, text=val, font=("Segoe UI Bold", 12), fg=color, bg=BG_CARD)
        lbl.pack(anchor="w", pady=(2, 0))
        return lbl

    # ------------------------------------------------------------------
    # TAB 2: NODES & PING (<75ms) + FULL-TUNNEL
    # ------------------------------------------------------------------
    def _build_nodes_tab(self) -> None:
        f = tk.Frame(self.content, bg=BG_MAIN)
        self.frames["nodes"] = f

        hdr = tk.Frame(f, bg=BG_MAIN)
        hdr.pack(fill=tk.X, pady=(0, 12))
        tk.Label(
            hdr,
            text="Máy chủ Gaming SEA/VN & Chọn nhanh nhất (< 75ms)",
            font=("Segoe UI Bold", 15),
            fg=TEXT_PRIMARY,
            bg=BG_MAIN,
        ).pack(side=tk.LEFT)

        tk.Button(
            hdr,
            text="🔄 Đo lại Ping tất cả",
            font=("Segoe UI Semibold", 9),
            fg=TEXT_PRIMARY,
            bg=ACCENT_BLUE,
            bd=0,
            padx=12,
            pady=6,
            cursor="hand2",
            command=lambda: threading.Thread(target=self._run_node_benchmark_bg, daemon=True).start(),
        ).pack(side=tk.RIGHT)

        # Treeview for nodes
        table_card = tk.Frame(f, bg=BG_CARD, padx=12, pady=12)
        table_card.pack(fill=tk.BOTH, expand=True, pady=(0, 12))

        cols = ("name", "region", "ping", "jitter", "status", "note")
        self.node_tree = ttk.Treeview(
            table_card, columns=cols, show="headings", style="Dark.Treeview", height=8
        )
        self.node_tree.heading("name", text="Tên cụm máy chủ")
        self.node_tree.heading("region", text="Khu vực")
        self.node_tree.heading("ping", text="Ping (ms)")
        self.node_tree.heading("jitter", text="Jitter")
        self.node_tree.heading("status", text="Chuẩn <75ms")
        self.node_tree.heading("note", text="Ghi chú")

        self.node_tree.column("name", width=220)
        self.node_tree.column("region", width=70, anchor="center")
        self.node_tree.column("ping", width=85, anchor="center")
        self.node_tree.column("jitter", width=75, anchor="center")
        self.node_tree.column("status", width=110, anchor="center")
        self.node_tree.column("note", width=210)
        self.node_tree.pack(fill=tk.BOTH, expand=True)
        self.node_tree.bind("<<TreeviewSelect>>", self._on_select_node)

        # Full-Tunnel Custom Node Card (sing-box / VLESS / WireGuard / SS)
        ft_card = tk.Frame(f, bg=BG_CARD, padx=16, pady=14)
        ft_card.pack(fill=tk.X)
        tk.Label(
            ft_card,
            text="🚀 Cấu hình Full-Tunnel Gaming (tùy chọn sing-box: VLESS / WireGuard / Shadowsocks)",
            font=("Segoe UI Semibold", 10),
            fg=TEXT_PRIMARY,
            bg=BG_CARD,
        ).pack(anchor="w")
        tk.Label(
            ft_card,
            text="Nếu muốn dùng chế độ Full-Tunnel qua VPS riêng (VN/SG/HK), dán link vless://, wireguard:// hoặc ss:// vào đây:",
            font=("Segoe UI", 9),
            fg=TEXT_MUTED,
            bg=BG_CARD,
        ).pack(anchor="w", pady=(2, 8))

        uri_row = tk.Frame(ft_card, bg=BG_CARD)
        uri_row.pack(fill=tk.X)
        self.ent_server_uri = tk.Entry(
            uri_row,
            font=("Consolas", 9),
            bg=BG_MAIN,
            fg=TEXT_PRIMARY,
            insertbackground=TEXT_PRIMARY,
            bd=1,
            relief="solid",
        )
        self.ent_server_uri.pack(side=tk.LEFT, fill=tk.X, expand=True, ipady=6, padx=(0, 8))
        self.ent_server_uri.insert(0, self.config.custom_server_uri)

        tk.Button(
            uri_row,
            text="Lưu Link",
            font=("Segoe UI Semibold", 9),
            fg=TEXT_PRIMARY,
            bg=ACCENT_GREEN,
            bd=0,
            padx=12,
            pady=6,
            cursor="hand2",
            command=self._save_server_uri,
        ).pack(side=tk.LEFT, padx=(0, 6))

        self.btn_dl_singbox = tk.Button(
            uri_row,
            text="Đã có sing-box ✓" if self.full_tunnel.has_singbox else "Tải lõi sing-box",
            font=("Segoe UI Semibold", 9),
            fg=TEXT_PRIMARY,
            bg=BG_CARD_ALT,
            bd=0,
            padx=12,
            pady=6,
            cursor="hand2",
            command=self._download_singbox_bg,
        )
        self.btn_dl_singbox.pack(side=tk.LEFT)

    # ------------------------------------------------------------------
    # TAB 2.5: GAME LOADING & LOW-LATENCY OPTIMIZER
    # ------------------------------------------------------------------
    def _build_optimize_tab(self) -> None:
        f = tk.Frame(self.content, bg=BG_MAIN)
        self.frames["optimize"] = f

        hdr = tk.Frame(f, bg=BG_MAIN)
        hdr.pack(fill=tk.X, pady=(0, 12))
        tk.Label(
            hdr,
            text="🚀 Tối ưu tốc độ Loading Game & Giảm độ trễ",
            font=("Segoe UI Bold", 15),
            fg=TEXT_PRIMARY,
            bg=BG_MAIN,
        ).pack(side=tk.LEFT)

        self.btn_admin_elevate = tk.Button(
            hdr,
            text="✓ Đang chạy Admin" if is_admin() else "🛡 Chạy quyền Admin (Mở khóa toàn bộ)",
            font=("Segoe UI Semibold", 9),
            fg=BG_MAIN if is_admin() else TEXT_PRIMARY,
            bg=ACCENT_GREEN if is_admin() else ACCENT_AMBER,
            bd=0,
            padx=12,
            pady=6,
            cursor="hand2",
            command=self._elevate_admin,
        )
        self.btn_admin_elevate.pack(side=tk.RIGHT)

        # Status Summary Card
        st_card = tk.Frame(f, bg=BG_CARD, padx=16, pady=14)
        st_card.pack(fill=tk.X, pady=(0, 12))
        tk.Label(
            st_card,
            text="Trạng thái tối ưu hệ thống hiện tại",
            font=("Segoe UI Semibold", 10),
            fg=TEXT_PRIMARY,
            bg=BG_CARD,
        ).pack(anchor="w", pady=(0, 8))

        self.lbl_opt_adapter = tk.Label(
            st_card, text="• Card mạng: Đang kiểm tra...", font=("Segoe UI", 9), fg=TEXT_MUTED, bg=BG_CARD
        )
        self.lbl_opt_adapter.pack(anchor="w")
        self.lbl_opt_dns = tk.Label(
            st_card, text="• DNS Windows: Đang kiểm tra...", font=("Segoe UI", 9), fg=TEXT_MUTED, bg=BG_CARD
        )
        self.lbl_opt_dns.pack(anchor="w", pady=(2, 0))
        self.lbl_opt_nagle = tk.Label(
            st_card, text="• Thuật toán Nagle (TCPNoDelay): Đang kiểm tra...", font=("Segoe UI", 9), fg=TEXT_MUTED, bg=BG_CARD
        )
        self.lbl_opt_nagle.pack(anchor="w", pady=(2, 0))
        self.lbl_opt_throttle = tk.Label(
            st_card, text="• Chống nghẽn gói tin (NetworkThrottling): Đang kiểm tra...", font=("Segoe UI", 9), fg=TEXT_MUTED, bg=BG_CARD
        )
        self.lbl_opt_throttle.pack(anchor="w", pady=(2, 0))
        self.lbl_opt_power = tk.Label(
            st_card, text="• Chế độ nguồn CPU: Đang kiểm tra...", font=("Segoe UI", 9), fg=TEXT_MUTED, bg=BG_CARD
        )
        self.lbl_opt_power.pack(anchor="w", pady=(2, 0))

        # Action Buttons Card
        act_card = tk.Frame(f, bg=BG_CARD, padx=16, pady=16)
        act_card.pack(fill=tk.X, pady=(0, 12))

        tk.Button(
            act_card,
            text="⚡ TỐI ƯU TOÀN DIỆN 1 CHẠM (GIẢM PING + TĂNG TỐC LOAD GAME)",
            font=("Segoe UI Bold", 10),
            fg=BG_MAIN,
            bg=ACCENT_GREEN,
            activebackground="#059669",
            bd=0,
            padx=16,
            pady=11,
            cursor="hand2",
            command=self._run_full_game_optimize_bg,
        ).pack(fill=tk.X, pady=(0, 12))

        grid_row = tk.Frame(act_card, bg=BG_CARD)
        grid_row.pack(fill=tk.X)

        tk.Button(
            grid_row,
            text="🎯 Boost ưu tiên CPU cho Game đang chạy",
            font=("Segoe UI Semibold", 9),
            fg=TEXT_PRIMARY,
            bg=ACCENT_BLUE,
            bd=0,
            padx=12,
            pady=8,
            cursor="hand2",
            command=self._boost_games_now,
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6))

        tk.Button(
            grid_row,
            text="🌐 Đặt DNS Gaming 1.1.1.1 / 8.8.8.8",
            font=("Segoe UI Semibold", 9),
            fg=TEXT_PRIMARY,
            bg=ACCENT_PURPLE,
            bd=0,
            padx=12,
            pady=8,
            cursor="hand2",
            command=self._apply_gaming_dns_bg,
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6))

        tk.Button(
            grid_row,
            text="↩ Khôi phục mặc định Windows",
            font=("Segoe UI Semibold", 9),
            fg=TEXT_PRIMARY,
            bg=BG_CARD_ALT,
            bd=0,
            padx=12,
            pady=8,
            cursor="hand2",
            command=self._revert_game_optimize_bg,
        ).pack(side=tk.LEFT, fill=tk.X, expand=True)

        # Info Box explaining built-in proxy optimizations
        info_card = tk.Frame(f, bg=BG_CARD_ALT, padx=14, pady=12)
        info_card.pack(fill=tk.BOTH, expand=True)
        tk.Label(
            info_card,
            text="Tối ưu tích hợp sẵn trong lõi GEI VPN (tự động bật, không cần Admin):",
            font=("Segoe UI Semibold", 9),
            fg=ACCENT_CYAN,
            bg=BG_CARD_ALT,
        ).pack(anchor="w")
        tk.Label(
            info_card,
            text=(
                "• Nạp sẵn cache DoH cho toàn bộ tên miền Steam/CDN ngay khi kết nối (0ms trễ phân giải DNS).\n"
                "• Multi-IP Racing (Happy Eyeballs): Đua kết nối song song tới nhiều IP CDN và giữ IP phản hồi nhanh nhất.\n"
                "• Phân mảnh chính xác 2 bản ghi TLS ngay giữa SNI với độ trễ 0ms + Bộ đệm socket 256KB + TCP_NODELAY.\n"
                "• Tự động cho phép lưu lượng tải game (steamcontent.com, valve.net) đi thẳng mạng gốc đạt băng thông tối đa."
            ),
            font=("Segoe UI", 9),
            fg=TEXT_PRIMARY,
            bg=BG_CARD_ALT,
            justify="left",
        ).pack(anchor="w", pady=(6, 0))

        threading.Thread(target=self._refresh_opt_status_bg, daemon=True).start()

    def _refresh_opt_status_bg(self) -> None:
        st = check_optimization_status()
        self.root.after(0, lambda: self._apply_opt_status_ui(st))

    def _apply_opt_status_ui(self, st) -> None:
        self.lbl_opt_adapter.configure(text=f"• Card mạng chính: {st.active_adapter}", fg=TEXT_PRIMARY)
        self.lbl_opt_dns.configure(
            text=f"• DNS Windows: {st.current_dns}",
            fg=ACCENT_GREEN if ("1.1.1.1" in st.current_dns or "8.8.8.8" in st.current_dns) else TEXT_MUTED,
        )
        self.lbl_opt_nagle.configure(
            text=f"• Thuật toán Nagle (TCPNoDelay): {'ĐÃ TẮT (Độ trễ thấp ✓)' if st.nagle_disabled else 'Mặc định Windows'}",
            fg=ACCENT_GREEN if st.nagle_disabled else TEXT_MUTED,
        )
        self.lbl_opt_throttle.configure(
            text=f"• Chống nghẽn gói tin (NetworkThrottling): {'ĐÃ TỐI ƯU ✓' if st.net_throttling_disabled else 'Mặc định Windows'}",
            fg=ACCENT_GREEN if st.net_throttling_disabled else TEXT_MUTED,
        )
        self.lbl_opt_power.configure(
            text=f"• Chế độ nguồn CPU: {st.power_plan}",
            fg=ACCENT_GREEN if "high" in st.power_plan.lower() or "ultimate" in st.power_plan.lower() else TEXT_MUTED,
        )

    def _elevate_admin(self) -> None:
        if is_admin():
            messagebox.showinfo(APP_NAME, "GEI VPN đang chạy với quyền Administrator.")
            return
        if relaunch_as_admin():
            self.on_close()
        else:
            messagebox.showwarning(APP_NAME, "Không thể yêu cầu quyền Administrator.")

    def _run_full_game_optimize_bg(self) -> None:
        def worker() -> None:
            msgs: List[str] = []
            # 1. Power plan (works even without admin on most Windows setups)
            ok_p, msg_p = enable_high_performance_power()
            msgs.append(msg_p)
            self.enqueue_log(msg_p, "SUCCESS" if ok_p else "INFO")

            # 2. Boost running games
            cnt, boosted = boost_running_game_processes()
            if cnt > 0:
                m = f"✓ Đã tăng ưu tiên CPU cho {cnt} tiến trình game/Steam: {', '.join(boosted[:4])}"
                msgs.append(m)
                self.enqueue_log(m, "SUCCESS")
            else:
                msgs.append("• Chưa thấy game nào đang mở (bấm Boost lại khi đã vào game).")

            # 3. Admin-level TCP / Nagle / NetworkThrottling / DNS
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
                    "⚠ Lưu ý: Bấm nút 'Chạy quyền Admin' ở góc trên để bật thêm tắt Nagle, tắt NetworkThrottling và đặt DNS 1.1.1.1."
                )

            self._refresh_opt_status_bg()
            self.root.after(0, lambda: messagebox.showinfo(f"{APP_NAME} — Tối ưu hoàn tất", "\n".join(msgs)))

        threading.Thread(target=worker, daemon=True).start()

    def _boost_games_now(self) -> None:
        cnt, boosted = boost_running_game_processes()
        if cnt > 0:
            msg = f"Đã tăng ưu tiên CPU cho {cnt} tiến trình:\n" + "\n".join(boosted)
            self.enqueue_log(f"Boost CPU cho {cnt} game/Steam.", "SUCCESS")
            messagebox.showinfo(APP_NAME, msg)
        else:
            messagebox.showinfo(APP_NAME, "Không tìm thấy game hoặc Steam nào đang chạy để Boost.")

    def _apply_gaming_dns_bg(self) -> None:
        if not is_admin():
            if messagebox.askyesno(
                APP_NAME, "Đổi DNS card mạng cần quyền Administrator. Bạn có muốn mở lại app với quyền Admin không?"
            ):
                self._elevate_admin()
            return

        def worker() -> None:
            ok, msg = set_fast_gaming_dns("1.1.1.1", "8.8.8.8")
            self.enqueue_log(msg, "SUCCESS" if ok else "ERROR")
            self._refresh_opt_status_bg()
            self.root.after(0, lambda: messagebox.showinfo(APP_NAME, msg))

        threading.Thread(target=worker, daemon=True).start()

    def _revert_game_optimize_bg(self) -> None:
        if not is_admin():
            if messagebox.askyesno(
                APP_NAME, "Khôi phục cài đặt mạng hệ thống cần quyền Administrator. Mở lại app với quyền Admin?"
            ):
                self._elevate_admin()
            return

        def worker() -> None:
            _, logs = restore_network_defaults()
            for l in logs:
                self.enqueue_log(l, "INFO")
            self._refresh_opt_status_bg()
            self.root.after(0, lambda: messagebox.showinfo(APP_NAME, "\n".join(logs)))

        threading.Thread(target=worker, daemon=True).start()

    # ------------------------------------------------------------------
    # TAB 3: STEAM & DPI BYPASS SETTINGS
    # ------------------------------------------------------------------
    def _build_steam_tab(self) -> None:
        f = tk.Frame(self.content, bg=BG_MAIN)
        self.frames["steam"] = f

        tk.Label(
            f,
            text="Cấu hình Steam Store, DoH & Vượt chặn DPI nhà mạng",
            font=("Segoe UI Bold", 15),
            fg=TEXT_PRIMARY,
            bg=BG_MAIN,
        ).pack(anchor="w", pady=(0, 12))

        # DoH & DPI Card
        cfg_card = tk.Frame(f, bg=BG_CARD, padx=16, pady=14)
        cfg_card.pack(fill=tk.X, pady=(0, 12))

        row1 = tk.Frame(cfg_card, bg=BG_CARD)
        row1.pack(fill=tk.X, pady=(0, 10))
        tk.Label(
            row1,
            text="Máy chủ DNS-over-HTTPS (DoH):",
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
            width=18,
        )
        doh_menu.pack(side=tk.LEFT, padx=10)
        doh_menu.bind("<<ComboboxSelected>>", lambda _e: self._save_dpi_settings())

        tk.Button(
            row1,
            text="⚡ Đo tốc độ DoH & chọn nhanh nhất",
            font=("Segoe UI Semibold", 9),
            fg=TEXT_PRIMARY,
            bg=ACCENT_CYAN,
            bd=0,
            padx=10,
            pady=5,
            cursor="hand2",
            command=self._benchmark_doh_bg,
        ).pack(side=tk.LEFT, padx=6)

        row2 = tk.Frame(cfg_card, bg=BG_CARD)
        row2.pack(fill=tk.X, pady=(4, 0))
        self.dpi_frag_var = tk.BooleanVar(value=self.config.dpi_fragment_enabled)
        tk.Checkbutton(
            row2,
            text="Bật phân mảnh gói TLS ClientHello (vượt chặn SNI DPI của VNPT/Viettel/FPT)",
            variable=self.dpi_frag_var,
            font=("Segoe UI", 10),
            fg=TEXT_PRIMARY,
            bg=BG_CARD,
            selectcolor=BG_MAIN,
            activebackground=BG_CARD,
            activeforeground=TEXT_PRIMARY,
            command=self._save_dpi_settings,
        ).pack(side=tk.LEFT)

        # Quick Windows Tools
        tools_row = tk.Frame(cfg_card, bg=BG_CARD)
        tools_row.pack(fill=tk.X, pady=(12, 0))
        tk.Button(
            tools_row,
            text="🧹 Flush DNS Windows",
            font=("Segoe UI Semibold", 9),
            fg=TEXT_PRIMARY,
            bg=BG_CARD_ALT,
            bd=0,
            padx=12,
            pady=6,
            cursor="hand2",
            command=self._do_flush_dns,
        ).pack(side=tk.LEFT, padx=(0, 8))

        tk.Button(
            tools_row,
            text="🔧 Khôi phục Proxy Windows gốc",
            font=("Segoe UI Semibold", 9),
            fg=TEXT_PRIMARY,
            bg=BG_CARD_ALT,
            bd=0,
            padx=12,
            pady=6,
            cursor="hand2",
            command=self._do_restore_proxy,
        ).pack(side=tk.LEFT)

        # Domain list card
        dom_card = tk.Frame(f, bg=BG_CARD, padx=16, pady=14)
        dom_card.pack(fill=tk.BOTH, expand=True)
        dom_hdr = tk.Frame(dom_card, bg=BG_CARD)
        dom_hdr.pack(fill=tk.X, pady=(0, 6))
        tk.Label(
            dom_hdr,
            text="Danh sách tên miền ưu tiên vượt chặn (mỗi dòng 1 domain):",
            font=("Segoe UI Semibold", 10),
            fg=TEXT_PRIMARY,
            bg=BG_CARD,
        ).pack(side=tk.LEFT)
        tk.Button(
            dom_hdr,
            text="💾 Lưu danh sách",
            font=("Segoe UI Semibold", 9),
            fg=TEXT_PRIMARY,
            bg=ACCENT_GREEN,
            bd=0,
            padx=12,
            pady=5,
            cursor="hand2",
            command=self._save_domains,
        ).pack(side=tk.RIGHT)

        self.txt_domains = scrolledtext.ScrolledText(
            dom_card,
            font=("Consolas", 10),
            bg=BG_MAIN,
            fg=TEXT_PRIMARY,
            insertbackground=TEXT_PRIMARY,
            bd=1,
            relief="solid",
        )
        self.txt_domains.pack(fill=tk.BOTH, expand=True)
        self.txt_domains.insert("1.0", "\n".join(self.config.bypass_domains))

    # ------------------------------------------------------------------
    # TAB 4: LOGS
    # ------------------------------------------------------------------
    def _build_logs_tab(self) -> None:
        f = tk.Frame(self.content, bg=BG_MAIN)
        self.frames["logs"] = f

        hdr = tk.Frame(f, bg=BG_MAIN)
        hdr.pack(fill=tk.X, pady=(0, 10))
        tk.Label(
            hdr,
            text="Nhật ký kết nối & Vượt chặn DPI",
            font=("Segoe UI Bold", 15),
            fg=TEXT_PRIMARY,
            bg=BG_MAIN,
        ).pack(side=tk.LEFT)
        tk.Button(
            hdr,
            text="Xóa nhật ký",
            font=("Segoe UI Semibold", 9),
            fg=TEXT_PRIMARY,
            bg=BG_CARD_ALT,
            bd=0,
            padx=10,
            pady=5,
            cursor="hand2",
            command=lambda: self.txt_logs.delete("1.0", tk.END),
        ).pack(side=tk.RIGHT)

        self.txt_logs = scrolledtext.ScrolledText(
            f,
            font=("Consolas", 9),
            bg="#070B13",
            fg=TEXT_PRIMARY,
            bd=1,
            relief="solid",
            state="normal",
        )
        self.txt_logs.pack(fill=tk.BOTH, expand=True)
        self.txt_logs.tag_config("INFO", foreground="#94A3B8")
        self.txt_logs.tag_config("SUCCESS", foreground=ACCENT_GREEN)
        self.txt_logs.tag_config("BYPASS", foreground=ACCENT_CYAN)
        self.txt_logs.tag_config("WARN", foreground=ACCENT_AMBER)
        self.txt_logs.tag_config("ERROR", foreground=ACCENT_RED)

    # ------------------------------------------------------------------
    # CANVAS DRAWING
    # ------------------------------------------------------------------
    def _draw_power_button(self, active: bool) -> None:
        c = self.power_canvas
        c.delete("all")
        if self._power_bg_photo is not None:
            c.create_image(0, 0, anchor="nw", image=self._power_bg_photo)
        ring_color = ACCENT_GREEN if active else "#06B6D4"
        inner_fill = "#0D2B24" if active else "#131D2E"
        glow_color = "#064E3B" if active else "#16324A"

        # Outer glow ring
        c.create_oval(10, 10, 170, 170, outline=glow_color, width=10)
        # Main ring
        c.create_oval(22, 22, 158, 158, fill=inner_fill, outline=ring_color, width=4)
        # Power symbol
        icon_color = ACCENT_GREEN if active else TEXT_PRIMARY
        c.create_arc(62, 62, 118, 118, start=125, extent=290, style="arc", outline=icon_color, width=5)
        c.create_line(90, 52, 90, 86, fill=icon_color, width=5, capstyle="round")
        c.create_text(
            90,
            136,
            text="ĐANG BẬT" if active else "KẾT NỐI",
            font=("Segoe UI Bold", 9),
            fill=icon_color,
        )

    def _draw_ping_chart(self) -> None:
        c = self.ping_canvas
        c.delete("all")
        if self._ping_bg_photo is not None:
            c.create_image(0, 0, anchor="nw", image=self._ping_bg_photo)
        w = max(200, c.winfo_width())
        h = max(90, c.winfo_height())

        max_ms = 120.0
        target_ms = float(self.config.target_ping_ms)

        # Horizontal grid lines (25, 50, 75, 100)
        for ms in (25, 50, 75, 100):
            y = h - (ms / max_ms) * (h - 20) - 10
            if ms == int(target_ms):
                c.create_line(0, y, w, y, fill=ACCENT_AMBER, dash=(4, 4), width=1.5)
                c.create_text(
                    w - 48,
                    y - 8,
                    text=f"Mục tiêu {ms}ms",
                    fill=ACCENT_AMBER,
                    font=("Segoe UI Bold", 8),
                )
            else:
                c.create_line(0, y, w, y, fill="#1E293B", width=1)
                c.create_text(18, y - 7, text=f"{ms}", fill="#475569", font=("Segoe UI", 7))

        samples = list(self.ping_history)
        if len(samples) < 2:
            return

        step = (w - 30) / max(1, len(samples) - 1)
        pts = []
        for idx, val in enumerate(samples):
            if val is None:
                continue
            clamped = min(max_ms, max(0.0, val))
            x = 24 + idx * step
            y = h - (clamped / max_ms) * (h - 20) - 10
            pts.append((x, y, val))

        for i in range(len(pts) - 1):
            x1, y1, v1 = pts[i]
            x2, y2, v2 = pts[i + 1]
            color = ACCENT_GREEN if v2 < target_ms else ACCENT_RED
            c.create_line(x1, y1, x2, y2, fill=color, width=2.2, smooth=True)

        if pts:
            lx, ly, lv = pts[-1]
            dot_c = ACCENT_GREEN if lv < target_ms else ACCENT_RED
            c.create_oval(lx - 4, ly - 4, lx + 4, ly + 4, fill=dot_c, outline=TEXT_PRIMARY, width=1)

    # ------------------------------------------------------------------
    # ACTIONS & CONNECTION LOGIC
    # ------------------------------------------------------------------
    def _refresh_mode_buttons(self) -> None:
        if self.config.mode == "dpi_bypass":
            self.btn_mode_dpi.configure(bg=ACCENT_CYAN, fg=BG_MAIN)
            self.btn_mode_full.configure(bg=BG_CARD, fg=TEXT_MUTED)
            self.lbl_side_mode.configure(text="DPI Bypass + DoH")
        else:
            self.btn_mode_dpi.configure(bg=BG_CARD, fg=TEXT_MUTED)
            self.btn_mode_full.configure(bg=ACCENT_PURPLE, fg=TEXT_PRIMARY)
            self.lbl_side_mode.configure(text="Full-Tunnel Gaming")

    def _switch_mode(self, mode: str) -> None:
        if self.connected:
            self.disconnect()
        self.config.mode = mode
        self.config.save()
        self._refresh_mode_buttons()
        self.enqueue_log(
            f"Đã chuyển chế độ sang: {'DPI Bypass + DoH (0ms Game)' if mode == 'dpi_bypass' else 'Full-Tunnel Gaming (<75ms)'}",
            "INFO",
        )

    def _on_scope_change(self) -> None:
        self.config.proxy_scope = self.scope_var.get()
        self.config.save()
        self.proxy.update_config(self.config)
        if self.connected and self.config.mode == "dpi_bypass":
            self._apply_windows_proxy()
            self.enqueue_log(f"Đã cập nhật phạm vi proxy: {self.config.proxy_scope}", "INFO")

    def _apply_windows_proxy(self) -> bool:
        if self.config.mode == "dpi_bypass" and self.config.proxy_scope == "pac_smart":
            pac_url = f"http://{self.config.proxy_host}:{self.config.pac_port}/proxy.pac"
            return enable_pac_proxy(pac_url)
        return enable_global_proxy(self.config.proxy_host, self.config.proxy_port)

    def toggle_connection(self) -> None:
        if self.connected:
            self.disconnect()
        else:
            self.connect()

    def connect(self) -> None:
        self.proxy.update_config(self.config)

        if self.config.mode == "full_tunnel" and self.config.custom_server_uri.strip():
            ok, msg = self.full_tunnel.start()
            if not ok:
                messagebox.showwarning(APP_NAME, msg)
                self.enqueue_log(msg, "ERROR")
                return
            enable_global_proxy(self.config.proxy_host, self.config.proxy_port)
        else:
            # Start DPI Bypass + DoH engine (works for both DPI Bypass and Global Full-Tunnel without external server)
            ok, msg = self.proxy.start()
            if not ok:
                messagebox.showerror(APP_NAME, f"Không thể khởi động proxy:\n{msg}")
                return
            if self.config.mode == "full_tunnel":
                enable_global_proxy(self.config.proxy_host, self.config.proxy_port)
            else:
                self._apply_windows_proxy()

        self.connected = True
        self.connected_since = time.monotonic()
        self._draw_power_button(active=True)
        self.lbl_conn_status.configure(text="ĐÃ KẾT NỐI • ĐANG BẢO VỆ", fg=ACCENT_GREEN)
        self.lbl_conn_sub.configure(
            text="Steam Store đã mở chặn (DoH + TLS Split) • Game giữ ping gốc <75ms"
            if self.config.mode == "dpi_bypass"
            else "Đang chạy Full-Tunnel Gaming tối ưu độ trễ <75ms",
            fg=TEXT_PRIMARY,
        )
        self.lbl_side_status.configure(text="● ĐÃ KẾT NỐI", fg=ACCENT_GREEN)
        self.enqueue_log("GEI VPN đã kích hoạt thành công!", "SUCCESS")

        # Auto-verify Steam Store right after connecting
        self.run_steam_test()

    def disconnect(self) -> None:
        self.proxy.stop()
        self.full_tunnel.stop()
        restore_proxy()
        self.connected = False
        self.connected_since = None
        self._draw_power_button(active=False)
        self.lbl_conn_status.configure(text="CHƯA KẾT NỐI", fg=TEXT_MUTED)
        self.lbl_conn_sub.configure(
            text="Bấm nút bên dưới để mở Steam & tối ưu ping", fg=TEXT_MUTED
        )
        self.lbl_side_status.configure(text="● ĐANG TẮT", fg=TEXT_MUTED)
        self.lbl_timer.configure(text="00:00:00")
        self.enqueue_log("Đã ngắt kết nối và khôi phục Proxy Windows gốc.", "INFO")

    # ------------------------------------------------------------------
    # BACKGROUND WORKERS (PING, STEAM VERIFY, BENCHMARK)
    # ------------------------------------------------------------------
    def _start_ping_thread(self) -> None:
        def worker() -> None:
            while not self._stop_monitors.is_set():
                res = measure_node(
                    self.current_node,
                    self.proxy.doh,
                    samples=2,
                    target_ms=self.config.target_ping_ms,
                )
                self.ping_history.append(res.ping_ms)
                self.root.after(0, lambda r=res: self._update_ping_ui(r))
                self._stop_monitors.wait(2.0)

        threading.Thread(target=worker, name="GEI-PingMonitor", daemon=True).start()

    def _update_ping_ui(self, res: NodePingResult) -> None:
        if res.ping_ms is None:
            self.lbl_ping_big.configure(text="Timeout", fg=ACCENT_RED)
            self.lbl_ping_badge.configure(text="MẤT KẾT NỐI", bg=ACCENT_RED, fg=TEXT_PRIMARY)
            self.lbl_jitter.configure(text="Jitter: -- ms   |   Loss: 100%")
        else:
            color = ACCENT_GREEN if res.ping_ms < 50 else (ACCENT_CYAN if res.ping_ms < self.config.target_ping_ms else ACCENT_RED)
            self.lbl_ping_big.configure(text=f"{res.ping_ms:.0f} ms", fg=color)
            if res.under_target:
                self.lbl_ping_badge.configure(
                    text=f"✓ ĐẠT CHUẨN <{self.config.target_ping_ms}ms",
                    bg=ACCENT_GREEN,
                    fg=BG_MAIN,
                )
            else:
                self.lbl_ping_badge.configure(
                    text=f"⚠ CAO HƠN {self.config.target_ping_ms}ms",
                    bg=ACCENT_AMBER,
                    fg=BG_MAIN,
                )
            self.lbl_jitter.configure(
                text=f"Jitter: {res.jitter_ms:.1f} ms   |   Loss: {res.loss_pct:.0f}%"
            )
        self._draw_ping_chart()

    def _run_node_benchmark_bg(self) -> None:
        self.enqueue_log("Đang đo ping tất cả cụm máy chủ VN/SG/HK/JP...", "INFO")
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
                f"Đã tự động chọn node nhanh nhất: {best.name} ({best.ping_ms} ms)",
                "SUCCESS",
            )
        self.root.after(0, self._populate_node_table)

    def _populate_node_table(self) -> None:
        for item in self.node_tree.get_children():
            self.node_tree.delete(item)
        for r in self.node_results:
            ping_s = f"{r.ping_ms:.1f} ms" if r.ping_ms is not None else "Timeout"
            jit_s = f"{r.jitter_ms:.1f} ms" if r.jitter_ms is not None else "--"
            st_s = "✓ ĐẠT (<75ms)" if r.under_target else ("⚠ >75ms" if r.ping_ms else "✗ Lỗi")
            self.node_tree.insert(
                "",
                tk.END,
                iid=r.node_id,
                values=(r.name, r.region, ping_s, jit_s, st_s, r.note),
            )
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
                self.enqueue_log(f"Đã chọn node theo dõi ping: {n['name']}", "INFO")
                break

    def run_steam_test(self) -> None:
        self.lbl_steam_store.configure(text="• store.steampowered.com: Đang kiểm tra...", fg=ACCENT_CYAN)
        self.lbl_steam_comm.configure(text="• steamcommunity.com: Đang kiểm tra...", fg=ACCENT_CYAN)

        def worker() -> None:
            res = verify_steam_access(
                self.config.proxy_host,
                self.config.proxy_port,
                use_proxy=self.connected,
            )
            self.root.after(0, lambda: self._update_steam_ui(res))

        threading.Thread(target=worker, daemon=True).start()

    def _update_steam_ui(self, res: SteamCheckResult) -> None:
        if res.store_ok:
            self.lbl_steam_store.configure(
                text=f"✓ store.steampowered.com: VÀO ĐƯỢC ({res.store_ms} ms) — {res.store_status}",
                fg=ACCENT_GREEN,
            )
            self.enqueue_log(f"Steam Store OK ({res.store_ms} ms)", "SUCCESS")
        else:
            self.lbl_steam_store.configure(
                text=f"✗ store.steampowered.com: {res.store_status}",
                fg=ACCENT_RED,
            )
            self.enqueue_log(f"Steam Store bị chặn/lỗi: {res.store_status}", "WARN")

        if res.community_ok:
            self.lbl_steam_comm.configure(
                text=f"✓ steamcommunity.com: VÀO ĐƯỢC ({res.community_ms} ms) — {res.community_status}",
                fg=ACCENT_GREEN,
            )
        else:
            self.lbl_steam_comm.configure(
                text=f"✗ steamcommunity.com: {res.community_status}",
                fg=ACCENT_RED,
            )

    def _save_server_uri(self) -> None:
        uri = self.ent_server_uri.get().strip()
        self.config.custom_server_uri = uri
        self.config.save()
        if not uri:
            self.enqueue_log("Đã xóa link máy chủ Full-Tunnel.", "INFO")
            return
        outbound, msg = self.full_tunnel.parse_server_uri(uri)
        if outbound:
            self.enqueue_log(msg, "SUCCESS")
            messagebox.showinfo(APP_NAME, msg)
        else:
            self.enqueue_log(msg, "ERROR")
            messagebox.showwarning(APP_NAME, msg)

    def _download_singbox_bg(self) -> None:
        self.btn_dl_singbox.configure(text="Đang tải...", state="disabled")

        def worker() -> None:
            ok, msg = self.full_tunnel.download_singbox_latest()
            self.root.after(0, lambda: self._finish_dl_singbox(ok, msg))

        threading.Thread(target=worker, daemon=True).start()

    def _finish_dl_singbox(self, ok: bool, msg: str) -> None:
        self.btn_dl_singbox.configure(
            text="Đã có sing-box ✓" if ok else "Tải lõi sing-box", state="normal"
        )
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
            f"Đã cập nhật DoH={self.config.doh_provider}, TLS Fragment={self.config.dpi_fragment_enabled}",
            "INFO",
        )

    def _benchmark_doh_bg(self) -> None:
        self.enqueue_log("Đang đo tốc độ các máy chủ DoH...", "INFO")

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
                self.root.after(0, lambda: self.doh_var.set(best_k))
                self.enqueue_log(
                    f"Đã tự chọn DoH nhanh nhất: {DOH_PROVIDERS[best_k]['name']} ({best_ms} ms)",
                    "SUCCESS",
                )

        threading.Thread(target=worker, daemon=True).start()

    def _save_domains(self) -> None:
        raw = self.txt_domains.get("1.0", tk.END)
        domains = [line.strip().lower() for line in raw.splitlines() if line.strip()]
        self.config.bypass_domains = domains
        self.config.save()
        self.proxy.update_config(self.config)
        self.enqueue_log(f"Đã lưu {len(domains)} tên miền vượt chặn DPI.", "SUCCESS")

    def _do_flush_dns(self) -> None:
        ok, msg = flush_windows_dns()
        self.proxy.doh.clear_cache()
        self.enqueue_log(msg, "SUCCESS" if ok else "ERROR")
        messagebox.showinfo(APP_NAME, msg)

    def _do_restore_proxy(self) -> None:
        ok = restore_proxy()
        msg = "Đã khôi phục cấu hình Proxy Windows gốc." if ok else "Không thể khôi phục Proxy."
        self.enqueue_log(msg, "SUCCESS" if ok else "ERROR")
        messagebox.showinfo(APP_NAME, msg)

    # ------------------------------------------------------------------
    # LOGGING & PERIODIC TICK
    # ------------------------------------------------------------------
    def enqueue_log(self, msg: str, level: str = "INFO") -> None:
        ts = datetime.datetime.now().strftime("%H:%M:%S")
        self.log_queue.put((ts, level, msg))

    def _tick_ui(self) -> None:
        # Flush logs
        while not self.log_queue.empty():
            try:
                ts, lvl, msg = self.log_queue.get_nowait()
                self.txt_logs.insert(tk.END, f"[{ts}] [{lvl}] {msg}\n", lvl)
                self.txt_logs.see(tk.END)
            except queue.Empty:
                break

        # Update timer & speed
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

    def on_close(self) -> None:
        self._stop_monitors.set()
        if self.connected:
            self.disconnect()
        else:
            restore_proxy()
        self.root.destroy()
