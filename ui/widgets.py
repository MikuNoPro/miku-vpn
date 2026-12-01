"""Custom modern rounded neon buttons and theme tokens for Miku VPN (ROG x Miku Edition)."""

from __future__ import annotations

import tkinter as tk
from typing import Callable, Optional

# ROG x Hatsune Miku Flagship Palette
BG_MAIN = "#080C18"
BG_SIDEBAR = "#0B1020"
BG_CARD = "#0F172A"
BG_CARD_ALT = "#162038"
BG_INPUT = "#0A1020"
BORDER_SUBTLE = "#1F3352"
BORDER_GLOW = "#265E6E"

TEXT_PRIMARY = "#F8FAFC"
TEXT_SECONDARY = "#CBD5E1"
TEXT_MUTED = "#94A3B8"

MIKU_TEAL = "#39C5BB"
MIKU_TEAL_HOVER = "#4FDCD2"
MIKU_TEAL_DARK = "#123C42"

ROG_PINK = "#FF2E88"
ROG_PINK_HOVER = "#FF549E"

ACCENT_GREEN = "#00F5A0"
ACCENT_GREEN_HOVER = "#34FBB8"
ACCENT_CYAN = "#39C5BB"
ACCENT_BLUE = "#3B82F6"
ACCENT_BLUE_HOVER = "#60A5FA"
ACCENT_AMBER = "#FBBF24"
ACCENT_RED = "#F43F5E"
ACCENT_PURPLE = "#8B5CF6"
ACCENT_PURPLE_HOVER = "#A78BFA"


class RoundedButton(tk.Canvas):
    """Smooth anti-aliased pill/rounded button with hover glow for Tkinter."""

    def __init__(
        self,
        parent: tk.Widget,
        text: str,
        command: Optional[Callable[[], None]] = None,
        bg_color: str = MIKU_TEAL,
        hover_color: str = MIKU_TEAL_HOVER,
        fg_color: str = "#061018",
        border_color: Optional[str] = None,
        radius: int = 10,
        height: int = 34,
        width: Optional[int] = None,
        font: tuple = ("Segoe UI Semibold", 9),
        canvas_bg: str = BG_CARD,
        **kwargs,
    ) -> None:
        self._text = text
        self._command = command
        self._bg_color = bg_color
        self._hover_color = hover_color
        self._fg_color = fg_color
        self._border_color = border_color
        self._radius = radius
        self._font = font
        self._hovered = False
        self._disabled = False

        est_w = width if width is not None else max(96, len(text) * 8 + 28)
        super().__init__(
            parent,
            width=est_w,
            height=height,
            bg=canvas_bg,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
            **kwargs,
        )
        self.bind("<Configure>", lambda _e: self._redraw())
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", self._on_click)
        self._redraw()

    def set_text(self, text: str) -> None:
        self._text = text
        self._redraw()

    def set_colors(
        self,
        bg_color: str,
        hover_color: Optional[str] = None,
        fg_color: Optional[str] = None,
        border_color: Optional[str] = None,
    ) -> None:
        self._bg_color = bg_color
        if hover_color is not None:
            self._hover_color = hover_color
        if fg_color is not None:
            self._fg_color = fg_color
        self._border_color = border_color
        self._redraw()

    def set_disabled(self, disabled: bool) -> None:
        self._disabled = disabled
        self.configure(cursor="arrow" if disabled else "hand2")
        self._redraw()

    def _on_enter(self, _e) -> None:
        if not self._disabled:
            self._hovered = True
            self._redraw()

    def _on_leave(self, _e) -> None:
        self._hovered = False
        self._redraw()

    def _on_click(self, _e) -> None:
        if not self._disabled and self._command:
            self._command()

    def _draw_rounded_rect(self, x1, y1, x2, y2, r, **kw) -> None:
        r = min(r, (x2 - x1) / 2, (y2 - y1) / 2)
        pts = [
            x1 + r, y1,
            x2 - r, y1,
            x2, y1,
            x2, y1 + r,
            x2, y2 - r,
            x2, y2,
            x2 - r, y2,
            x1 + r, y2,
            x1, y2,
            x1, y2 - r,
            x1, y1 + r,
            x1, y1,
        ]
        self.create_polygon(pts, smooth=True, splinesteps=18, **kw)

    def _redraw(self) -> None:
        self.delete("all")
        w = max(20, self.winfo_width() if self.winfo_width() > 1 else int(self["width"]))
        h = max(20, self.winfo_height() if self.winfo_height() > 1 else int(self["height"]))
        fill = "#243044" if self._disabled else (self._hover_color if self._hovered else self._bg_color)
        outline = self._border_color if self._border_color else fill
        self._draw_rounded_rect(1, 1, w - 1, h - 1, self._radius, fill=fill, outline=outline, width=1)
        fg = TEXT_MUTED if self._disabled else self._fg_color
        self.create_text(w / 2, h / 2, text=self._text, fill=fg, font=self._font)
