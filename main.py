"""GEI VPN — Entry Point."""

from __future__ import annotations

import ctypes
import sys
import tkinter as tk

from ui.app import GeiVpnApp


def enable_windows_dpi_awareness() -> None:
    """Make Tkinter text and canvas crisp on High-DPI Windows screens."""
    if sys.platform == "win32":
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass


def main() -> None:
    enable_windows_dpi_awareness()
    root = tk.Tk()
    app = GeiVpnApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
