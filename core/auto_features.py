"""v1.1.0 Power Features: Auto-Game Detector, Global Hotkey, Startup, Speedtest & GitHub Updater."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import json
import os
import subprocess
import sys
import threading
import time
import urllib.request
import winreg
from dataclasses import dataclass
from typing import Callable, Optional, Set, Tuple

from core.config import APP_VERSION, GITHUB_REPO
from core.game_optimizer import GAME_PROCESS_NAMES, boost_running_game_processes

RUN_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE_NAME = "MikuVPN"

# Exclude launcher-only processes from triggering "game launched" auto-switch
PURE_GAME_EXES = GAME_PROCESS_NAMES - {"steam.exe", "steamwebhelper.exe"}


@dataclass
class UpdateCheckResult:
    ok: bool
    has_update: bool
    latest_version: str
    release_url: str
    download_url: str = ""
    error: str = ""


@dataclass
class SpeedtestResult:
    ok: bool
    download_mbps: float
    latency_ms: float
    error: str = ""


def _parse_ver(v: str) -> Tuple[int, ...]:
    clean = v.strip().lstrip("vV")
    parts = []
    for p in clean.split("."):
        try:
            parts.append(int(p))
        except ValueError:
            parts.append(0)
    return tuple(parts)


def check_github_update(timeout: float = 5.0) -> UpdateCheckResult:
    """Check latest release on GitHub repo MikuNoPro/miku-vpn."""
    url = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": f"MikuVPN/{APP_VERSION}"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
        tag = str(data.get("tag_name") or "").strip()
        html_url = str(data.get("html_url") or f"https://github.com/{GITHUB_REPO}/releases")
        dl_url = ""
        for asset in data.get("assets", []):
            if str(asset.get("name", "")).lower().endswith(".exe"):
                dl_url = str(asset.get("browser_download_url") or "")
                break
        has_upd = _parse_ver(tag) > _parse_ver(APP_VERSION) if tag else False
        return UpdateCheckResult(
            ok=True,
            has_update=has_upd,
            latest_version=tag or f"v{APP_VERSION}",
            release_url=html_url,
            download_url=dl_url,
        )
    except Exception as exc:
        return UpdateCheckResult(
            ok=False,
            has_update=False,
            latest_version=f"v{APP_VERSION}",
            release_url=f"https://github.com/{GITHUB_REPO}/releases",
            error=str(exc),
        )


def run_quick_speedtest(
    proxy_host: str = "127.0.0.1",
    proxy_port: int = 10809,
    use_proxy: bool = False,
    bytes_to_fetch: int = 4_000_000,
) -> SpeedtestResult:
    """Measure real download throughput (Mbps) via Cloudflare edge."""
    url = f"https://speed.cloudflare.com/__down?bytes={bytes_to_fetch}"
    try:
        if use_proxy:
            opener = urllib.request.build_opener(
                urllib.request.ProxyHandler(
                    {"https": f"http://{proxy_host}:{proxy_port}", "http": f"http://{proxy_host}:{proxy_port}"}
                )
            )
        else:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

        req = urllib.request.Request(url, headers={"User-Agent": f"MikuVPN/{APP_VERSION}"})
        t0 = time.perf_counter()
        with opener.open(req, timeout=10) as resp:
            t_first = time.perf_counter()
            total = 0
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                total += len(chunk)
        t_end = time.perf_counter()
        latency_ms = round((t_first - t0) * 1000.0, 1)
        dl_time = max(0.05, t_end - t_first)
        mbps = round((total * 8.0) / (dl_time * 1_000_000.0), 1)
        return SpeedtestResult(ok=True, download_mbps=mbps, latency_ms=latency_ms)
    except Exception as exc:
        return SpeedtestResult(ok=False, download_mbps=0.0, latency_ms=0.0, error=str(exc))


def get_startup_enabled() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_REG_PATH, 0, winreg.KEY_READ) as k:
            winreg.QueryValueEx(k, RUN_VALUE_NAME)
            return True
    except Exception:
        return False


def set_startup_enabled(enable: bool) -> Tuple[bool, str]:
    """Enable or disable Launch with Windows via HKCU Run key."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_REG_PATH, 0, winreg.KEY_SET_VALUE) as k:
            if enable:
                if getattr(sys, "frozen", False):
                    cmd = f'"{sys.executable}"'
                else:
                    cmd = f'"{sys.executable}" "{os.path.abspath(sys.argv[0])}"'
                winreg.SetValueEx(k, RUN_VALUE_NAME, 0, winreg.REG_SZ, cmd)
                return True, "Enabled Start with Windows."
            else:
                try:
                    winreg.DeleteValue(k, RUN_VALUE_NAME)
                except FileNotFoundError:
                    pass
                return True, "Disabled Start with Windows."
    except Exception as exc:
        return False, f"Could not update Windows startup: {exc}"


class AutoGameMonitor:
    """Detects newly launched games and triggers auto-CPU boost + optional 0ms VN switch."""

    def __init__(
        self,
        on_game_detected: Callable[[str], None],
        is_enabled: Callable[[], bool],
    ) -> None:
        self.on_game_detected = on_game_detected
        self.is_enabled = is_enabled
        self._stop = threading.Event()
        self._seen_games: Set[str] = set()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="MikuVPN-AutoGame", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _get_running_games(self) -> Set[str]:
        found: Set[str] = set()
        try:
            res = subprocess.run(
                ["tasklist", "/FO", "CSV", "/NH"],
                capture_output=True,
                text=True,
                timeout=4,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            if res.returncode == 0:
                for line in res.stdout.splitlines():
                    if not line.startswith('"'):
                        continue
                    exe = line.split('"', 2)[1].lower()
                    if exe in PURE_GAME_EXES:
                        found.add(exe)
        except Exception:
            pass
        return found

    def _loop(self) -> None:
        self._stop.wait(3.0)
        while not self._stop.is_set():
            if self.is_enabled():
                running = self._get_running_games()
                new_games = running - self._seen_games
                self._seen_games = running
                for g in new_games:
                    boost_running_game_processes()
                    try:
                        self.on_game_detected(g)
                    except Exception:
                        pass
            self._stop.wait(4.5)


class GlobalHotkeyListener:
    """Registers Windows system-wide hotkey Ctrl+Shift+M to toggle Miku VPN even in-game."""

    MOD_CONTROL = 0x0002
    MOD_SHIFT = 0x0004
    MOD_NOREPEAT = 0x4000
    VK_M = 0x4D
    WM_HOTKEY = 0x0312
    HOTKEY_ID = 101

    def __init__(self, on_trigger: Callable[[], None], is_enabled: Callable[[], bool]) -> None:
        self.on_trigger = on_trigger
        self.is_enabled = is_enabled
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._tid: Optional[int] = None

    def start(self) -> None:
        if sys.platform != "win32":
            return
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="MikuVPN-Hotkey", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._tid:
            try:
                ctypes.windll.user32.PostThreadMessageW(self._tid, 0x0012, 0, 0)  # WM_QUIT
            except Exception:
                pass

    def _run(self) -> None:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        self._tid = kernel32.GetCurrentThreadId()
        mods = self.MOD_CONTROL | self.MOD_SHIFT | self.MOD_NOREPEAT
        if not user32.RegisterHotKey(None, self.HOTKEY_ID, mods, self.VK_M):
            return
        msg = wintypes.MSG()
        try:
            while not self._stop.is_set():
                ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if ret <= 0:
                    break
                if msg.message == self.WM_HOTKEY and msg.wParam == self.HOTKEY_ID:
                    if self.is_enabled():
                        try:
                            self.on_trigger()
                        except Exception:
                            pass
        finally:
            try:
                user32.UnregisterHotKey(None, self.HOTKEY_ID)
            except Exception:
                pass
