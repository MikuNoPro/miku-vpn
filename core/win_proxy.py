"""Safe Windows System Proxy & PAC configuration manager with automatic backup/restore."""

from __future__ import annotations

import ctypes
import json
import subprocess
import winreg
from pathlib import Path
from typing import Dict, Any, Optional

from core.config import BASE_DIR

INTERNET_SETTINGS_PATH = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
BACKUP_FILE = BASE_DIR / ".proxy_backup.json"

INTERNET_OPTION_SETTINGS_CHANGED = 39
INTERNET_OPTION_REFRESH = 37


def _refresh_wininet() -> None:
    """Notify Windows / Chrome / Edge / Steam that proxy settings changed."""
    try:
        wininet = ctypes.windll.wininet
        wininet.InternetSetOptionW(0, INTERNET_OPTION_SETTINGS_CHANGED, 0, 0)
        wininet.InternetSetOptionW(0, INTERNET_OPTION_REFRESH, 0, 0)
    except Exception:
        pass


def _read_reg_value(key, name: str) -> Optional[Any]:
    try:
        val, _ = winreg.QueryValueEx(key, name)
        return val
    except FileNotFoundError:
        return None


def backup_current_proxy() -> None:
    """Save original Windows proxy settings once before GEI VPN modifies them."""
    if BACKUP_FILE.exists():
        return
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, INTERNET_SETTINGS_PATH, 0, winreg.KEY_READ) as key:
            data = {
                "ProxyEnable": _read_reg_value(key, "ProxyEnable"),
                "ProxyServer": _read_reg_value(key, "ProxyServer"),
                "ProxyOverride": _read_reg_value(key, "ProxyOverride"),
                "AutoConfigURL": _read_reg_value(key, "AutoConfigURL"),
            }
        BACKUP_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except Exception:
        pass


def enable_pac_proxy(pac_url: str) -> bool:
    """Enable Smart Split-Tunnel PAC URL (Steam Store -> Bypass, Games -> Direct)."""
    backup_current_proxy()
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, INTERNET_SETTINGS_PATH, 0, winreg.KEY_SET_VALUE
        ) as key:
            winreg.SetValueEx(key, "ProxyEnable", 0, winreg.REG_DWORD, 0)
            winreg.SetValueEx(key, "AutoConfigURL", 0, winreg.REG_SZ, pac_url)
        _refresh_wininet()
        return True
    except Exception:
        return False


def enable_global_proxy(host: str, port: int) -> bool:
    """Enable global Windows HTTP/HTTPS proxy."""
    backup_current_proxy()
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, INTERNET_SETTINGS_PATH, 0, winreg.KEY_SET_VALUE
        ) as key:
            try:
                winreg.DeleteValue(key, "AutoConfigURL")
            except FileNotFoundError:
                pass
            winreg.SetValueEx(key, "ProxyEnable", 0, winreg.REG_DWORD, 1)
            winreg.SetValueEx(key, "ProxyServer", 0, winreg.REG_SZ, f"{host}:{port}")
            winreg.SetValueEx(
                key,
                "ProxyOverride",
                0,
                winreg.REG_SZ,
                "localhost;127.*;10.*;192.168.*;<local>",
            )
        _refresh_wininet()
        return True
    except Exception:
        return False


def restore_proxy() -> bool:
    """Restore original Windows proxy settings cleanly."""
    data: Dict[str, Any] = {}
    if BACKUP_FILE.exists():
        try:
            data = json.loads(BACKUP_FILE.read_text(encoding="utf-8"))
        except Exception:
            data = {}

    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, INTERNET_SETTINGS_PATH, 0, winreg.KEY_SET_VALUE
        ) as key:
            proxy_enable = data.get("ProxyEnable")
            winreg.SetValueEx(
                key, "ProxyEnable", 0, winreg.REG_DWORD, int(proxy_enable) if proxy_enable else 0
            )
            for str_key in ("ProxyServer", "ProxyOverride", "AutoConfigURL"):
                val = data.get(str_key)
                if val is not None:
                    winreg.SetValueEx(key, str_key, 0, winreg.REG_SZ, str(val))
                else:
                    try:
                        winreg.DeleteValue(key, str_key)
                    except FileNotFoundError:
                        pass
        _refresh_wininet()
        if BACKUP_FILE.exists():
            BACKUP_FILE.unlink(missing_ok=True)
        return True
    except Exception:
        return False


def flush_windows_dns() -> tuple[bool, str]:
    """Run ipconfig /flushdns to clear poisoned ISP DNS entries."""
    try:
        res = subprocess.run(
            ["ipconfig", "/flushdns"],
            capture_output=True,
            text=True,
            timeout=5,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        if res.returncode == 0:
            return True, "Đã xóa bộ nhớ đệm DNS Windows thành công."
        return False, res.stderr.strip() or "Không thể flush DNS."
    except Exception as exc:
        return False, str(exc)
