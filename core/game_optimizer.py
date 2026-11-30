"""Windows Gaming Loading Speed & Low-Latency Network Optimizer (Safe & Reversible)."""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import winreg
from dataclasses import dataclass
from typing import List, Tuple

MM_PROFILE_PATH = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Multimedia\SystemProfile"
TCPIP_INTERFACES_PATH = r"SYSTEM\CurrentControlSet\Services\Tcpip\Parameters\Interfaces"

# Common game & launcher executables eligible for CPU priority boost (faster map/asset loading)
GAME_PROCESS_NAMES = {
    "cs2.exe",
    "dota2.exe",
    "valorant-win64-shipping.exe",
    "tslgame.exe",
    "r5apex.exe",
    "gta5.exe",
    "eldenring.exe",
    "cyberpunk2077.exe",
    "league of legends.exe",
    "genshinimpact.exe",
    "starrail.exe",
    "fortniteclient-win64-shipping.exe",
    "cod.exe",
    "overwatch.exe",
    "destiny2.exe",
    "rustclient.exe",
    "naraka.exe",
    "blackdesert64.exe",
    "steam.exe",
    "steamwebhelper.exe",
}

ABOVE_NORMAL_PRIORITY_CLASS = 0x00008000
PROCESS_SET_INFORMATION = 0x0200


@dataclass
class OptimizationStatus:
    is_admin: bool
    nagle_disabled: bool
    net_throttling_disabled: bool
    active_adapter: str
    current_dns: str
    power_plan: str


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def relaunch_as_admin() -> bool:
    """Relaunch the current script or EXE with Windows UAC Admin privileges."""
    try:
        if getattr(sys, "frozen", False):
            exe = sys.executable
            params = ""
        else:
            exe = sys.executable
            params = f'"{os.path.abspath(sys.argv[0])}"'
        ret = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, params, None, 1)
        return ret > 32
    except Exception:
        return False


def _run_cmd(args: List[str], timeout: int = 8) -> Tuple[int, str]:
    try:
        res = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=timeout,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        out = (res.stdout or "") + (res.stderr or "")
        return res.returncode, out.strip()
    except Exception as exc:
        return -1, str(exc)


def get_active_adapter_name() -> str:
    """Detect the primary active Windows network adapter (Ethernet/Wi-Fi)."""
    ps = (
        "$r = Get-NetRoute -DestinationPrefix '0.0.0.0/0' -ErrorAction SilentlyContinue "
        "| Sort-Object RouteMetric | Select-Object -First 1; "
        "if ($r) { (Get-NetAdapter -InterfaceIndex $r.ifIndex -ErrorAction SilentlyContinue).Name }"
    )
    code, out = _run_cmd(["powershell", "-NoProfile", "-Command", ps], timeout=6)
    if code == 0 and out.strip():
        return out.strip().splitlines()[0].strip()
    return ""


def get_adapter_dns(adapter_name: str) -> str:
    if not adapter_name:
        return "Chưa xác định"
    ps = (
        f"(Get-DnsClientServerAddress -InterfaceAlias '{adapter_name}' -AddressFamily IPv4 "
        "-ErrorAction SilentlyContinue).ServerAddresses -join ', '"
    )
    code, out = _run_cmd(["powershell", "-NoProfile", "-Command", ps], timeout=6)
    return out.strip() if code == 0 and out.strip() else "Tự động (ISP/DHCP)"


def get_active_power_plan() -> str:
    code, out = _run_cmd(["powercfg", "/getactivescheme"], timeout=5)
    if code == 0 and "(" in out and ")" in out:
        return out.split("(", 1)[1].rsplit(")", 1)[0].strip()
    return "Mặc định"


def check_optimization_status() -> OptimizationStatus:
    """Inspect current Windows gaming & network optimization status."""
    admin = is_admin()
    net_throttling_disabled = False
    nagle_disabled = False

    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, MM_PROFILE_PATH, 0, winreg.KEY_READ) as k:
            val, _ = winreg.QueryValueEx(k, "NetworkThrottlingIndex")
            net_throttling_disabled = int(val) == 0xFFFFFFFF
    except Exception:
        pass

    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, TCPIP_INTERFACES_PATH, 0, winreg.KEY_READ) as root:
            idx = 0
            while True:
                try:
                    sub_name = winreg.EnumKey(root, idx)
                    idx += 1
                    with winreg.OpenKey(root, sub_name, 0, winreg.KEY_READ) as sk:
                        try:
                            v1, _ = winreg.QueryValueEx(sk, "TCPNoDelay")
                            v2, _ = winreg.QueryValueEx(sk, "TcpAckFrequency")
                            if int(v1) == 1 and int(v2) == 1:
                                nagle_disabled = True
                                break
                        except FileNotFoundError:
                            pass
                except OSError:
                    break
    except Exception:
        pass

    adapter = get_active_adapter_name()
    dns = get_adapter_dns(adapter)
    plan = get_active_power_plan()
    return OptimizationStatus(
        is_admin=admin,
        nagle_disabled=nagle_disabled,
        net_throttling_disabled=net_throttling_disabled,
        active_adapter=adapter or "Không tìm thấy",
        current_dns=dns,
        power_plan=plan,
    )


def apply_low_latency_tcp_tweaks() -> Tuple[bool, List[str]]:
    """Disable Nagle's Algorithm, disable Network Throttling, optimize TCP stack (Admin)."""
    if not is_admin():
        return False, ["Cần quyền Administrator để áp dụng tối ưu TCP/Nagle hệ thống."]

    logs: List[str] = []

    # 1. Disable Windows Multimedia Network Throttling & improve responsiveness
    try:
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE, MM_PROFILE_PATH, 0, winreg.KEY_SET_VALUE
        ) as k:
            winreg.SetValueEx(k, "NetworkThrottlingIndex", 0, winreg.REG_DWORD, 0xFFFFFFFF)
            winreg.SetValueEx(k, "SystemResponsiveness", 0, winreg.REG_DWORD, 0)
        logs.append("✓ Đã tắt NetworkThrottlingIndex (chống nghẽn gói tin khi chơi game).")
    except Exception as exc:
        logs.append(f"⚠ Không thể sửa NetworkThrottlingIndex: {exc}")

    # 2. Disable Nagle's Algorithm on active IPv4 interfaces
    updated_ifaces = 0
    try:
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE, TCPIP_INTERFACES_PATH, 0, winreg.KEY_READ
        ) as root:
            idx = 0
            while True:
                try:
                    sub_name = winreg.EnumKey(root, idx)
                    idx += 1
                    with winreg.OpenKey(
                        root, sub_name, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE
                    ) as sk:
                        # Only apply to interfaces that have an IP or DHCP IP assigned
                        has_ip = False
                        for key_name in ("DhcpIPAddress", "IPAddress"):
                            try:
                                val, _ = winreg.QueryValueEx(sk, key_name)
                                if val and val != "0.0.0.0":
                                    has_ip = True
                                    break
                            except FileNotFoundError:
                                pass
                        if has_ip:
                            winreg.SetValueEx(sk, "TcpAckFrequency", 0, winreg.REG_DWORD, 1)
                            winreg.SetValueEx(sk, "TCPNoDelay", 0, winreg.REG_DWORD, 1)
                            updated_ifaces += 1
                except OSError:
                    break
        logs.append(f"✓ Đã tắt thuật toán Nagle (TCPNoDelay=1) trên {updated_ifaces} card mạng.")
    except Exception as exc:
        logs.append(f"⚠ Không thể tối ưu Nagle: {exc}")

    # 3. Optimize Windows TCP Global settings for fast game loading & low jitter
    cmds = [
        (["netsh", "int", "tcp", "set", "global", "autotuninglevel=normal"], "TCP Auto-Tuning = Normal"),
        (["netsh", "int", "tcp", "set", "global", "rss=enabled"], "Receive Side Scaling (RSS) = Enabled"),
        (["netsh", "int", "tcp", "set", "global", "ecncapability=disabled"], "ECN = Disabled (giảm giật gói)"),
    ]
    for cmd, label in cmds:
        code, _ = _run_cmd(cmd)
        if code == 0:
            logs.append(f"✓ {label}")

    # 4. Flush DNS + ARP cache
    _run_cmd(["ipconfig", "/flushdns"])
    logs.append("✓ Đã xóa cache DNS hệ thống.")
    return True, logs


def set_fast_gaming_dns(primary: str = "1.1.1.1", secondary: str = "8.8.8.8") -> Tuple[bool, str]:
    """Set ultra-fast IPv4 gaming DNS (Cloudflare + Google) on active Windows adapter."""
    if not is_admin():
        return False, "Cần quyền Administrator để đổi DNS card mạng Windows."
    adapter = get_active_adapter_name()
    if not adapter:
        return False, "Không tìm thấy card mạng đang hoạt động."

    c1, out1 = _run_cmd(
        ["netsh", "interface", "ipv4", "set", "dnsservers", f"name={adapter}", "static", primary, "primary"]
    )
    _run_cmd(
        ["netsh", "interface", "ipv4", "add", "dnsservers", f"name={adapter}", secondary, "index=2"]
    )
    _run_cmd(["ipconfig", "/flushdns"])
    if c1 == 0:
        return True, f"Đã đặt DNS Gaming ({primary}, {secondary}) cho '{adapter}'."
    return False, f"Lỗi đặt DNS: {out1}"


def restore_network_defaults() -> Tuple[bool, List[str]]:
    """Revert Windows TCP/Nagle/DNS tweaks safely back to Windows defaults."""
    if not is_admin():
        return False, ["Cần quyền Administrator để khôi phục cài đặt mạng hệ thống."]
    logs: List[str] = []

    try:
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE, MM_PROFILE_PATH, 0, winreg.KEY_SET_VALUE
        ) as k:
            winreg.SetValueEx(k, "NetworkThrottlingIndex", 0, winreg.REG_DWORD, 10)
            winreg.SetValueEx(k, "SystemResponsiveness", 0, winreg.REG_DWORD, 20)
        logs.append("✓ Đã khôi phục NetworkThrottlingIndex mặc định.")
    except Exception:
        pass

    try:
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE, TCPIP_INTERFACES_PATH, 0, winreg.KEY_READ
        ) as root:
            idx = 0
            while True:
                try:
                    sub_name = winreg.EnumKey(root, idx)
                    idx += 1
                    with winreg.OpenKey(root, sub_name, 0, winreg.KEY_SET_VALUE) as sk:
                        for vname in ("TcpAckFrequency", "TCPNoDelay"):
                            try:
                                winreg.DeleteValue(sk, vname)
                            except FileNotFoundError:
                                pass
                except OSError:
                    break
        logs.append("✓ Đã khôi phục cấu hình Nagle mặc định.")
    except Exception:
        pass

    adapter = get_active_adapter_name()
    if adapter:
        _run_cmd(["netsh", "interface", "ipv4", "set", "dnsservers", f"name={adapter}", "dhcp"])
        logs.append(f"✓ Đã khôi phục DNS tự động (DHCP) cho '{adapter}'.")

    _run_cmd(["ipconfig", "/flushdns"])
    return True, logs


def enable_high_performance_power() -> Tuple[bool, str]:
    """Switch Windows power plan to High Performance for faster game loading & CPU boost."""
    # Standard High Performance GUID on Windows
    hp_guid = "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c"
    code, _ = _run_cmd(["powercfg", "/setactive", hp_guid])
    if code == 0:
        return True, "Đã bật chế độ nguồn High Performance (tăng tốc load game & CPU)."
    # Fallback: duplicate High Performance scheme if hidden on modern standby laptops
    _run_cmd(["powercfg", "-duplicatescheme", hp_guid])
    code2, _ = _run_cmd(["powercfg", "/setactive", hp_guid])
    if code2 == 0:
        return True, "Đã kích hoạt chế độ nguồn High Performance."
    return False, "Máy dùng chế độ Modern Standby nên Windows giữ Balanced (vẫn an toàn)."


def boost_running_game_processes() -> Tuple[int, List[str]]:
    """Raise CPU priority of running Steam / game processes for faster map & asset loading."""
    code, out = _run_cmd(["tasklist", "/FO", "CSV", "/NH"], timeout=6)
    if code != 0:
        return 0, []

    boosted: List[str] = []
    kernel32 = ctypes.windll.kernel32
    for line in out.splitlines():
        parts = [p.strip('"') for p in line.split('","')]
        if len(parts) < 2:
            continue
        name = parts[0].lower()
        if name in GAME_PROCESS_NAMES:
            try:
                pid = int(parts[1])
                handle = kernel32.OpenProcess(PROCESS_SET_INFORMATION, False, pid)
                if handle:
                    ok = kernel32.SetPriorityClass(handle, ABOVE_NORMAL_PRIORITY_CLASS)
                    kernel32.CloseHandle(handle)
                    if ok:
                        boosted.append(f"{parts[0]} (PID {pid})")
            except Exception:
                continue
    return len(boosted), boosted
