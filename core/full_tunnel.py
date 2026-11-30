"""Full-Tunnel Gaming Engine (sing-box + Cloudflare WARP / Custom WireGuard / VLESS / SS).

Provides optional Full-Tunnel routing when the user wants all game + system traffic
routed through a low-latency (<75ms) VN/SG/HK node (Cloudflare WARP or custom server).
"""

from __future__ import annotations

import base64
import json
import os
import subprocess
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import Callable, Dict, Any, Optional, Tuple

from core.config import AppConfig, BIN_DIR

SINGBOX_EXE = BIN_DIR / "sing-box.exe"
SINGBOX_CONFIG = BIN_DIR / "singbox_runtime.json"


class FullTunnelEngine:
    """Manages optional sing-box Full-Tunnel process and server URI parsing."""

    def __init__(
        self,
        config: AppConfig,
        log_callback: Optional[Callable[[str, str], None]] = None,
    ) -> None:
        self.config = config
        self.log_callback = log_callback
        self._proc: Optional[subprocess.Popen] = None

    @property
    def is_running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    @property
    def has_singbox(self) -> bool:
        return SINGBOX_EXE.exists()

    def _log(self, msg: str, level: str = "INFO") -> None:
        if self.log_callback:
            try:
                self.log_callback(msg, level)
            except Exception:
                pass

    @staticmethod
    def parse_server_uri(uri: str) -> Tuple[Optional[Dict[str, Any]], str]:
        """Parse VLESS / Shadowsocks / WireGuard URI into a sing-box outbound dict."""
        uri = uri.strip()
        if not uri:
            return None, "Chưa nhập link máy chủ."

        try:
            if uri.startswith("vless://"):
                parsed = urllib.parse.urlparse(uri)
                qs = urllib.parse.parse_qs(parsed.query)
                outbound: Dict[str, Any] = {
                    "type": "vless",
                    "tag": "proxy",
                    "server": parsed.hostname,
                    "server_port": parsed.port or 443,
                    "uuid": parsed.username,
                }
                security = qs.get("security", ["none"])[0]
                if security in ("tls", "reality"):
                    tls: Dict[str, Any] = {
                        "enabled": True,
                        "server_name": qs.get("sni", [parsed.hostname])[0],
                        "utls": {"enabled": True, "fingerprint": qs.get("fp", ["chrome"])[0]},
                    }
                    if security == "reality":
                        tls["reality"] = {
                            "enabled": True,
                            "public_key": qs.get("pbk", [""])[0],
                            "short_id": qs.get("sid", [""])[0],
                        }
                    outbound["tls"] = tls
                net_type = qs.get("type", ["tcp"])[0]
                if net_type == "ws":
                    outbound["transport"] = {
                        "type": "ws",
                        "path": qs.get("path", ["/"])[0],
                        "headers": {"Host": qs.get("host", [parsed.hostname])[0]},
                    }
                if qs.get("flow"):
                    outbound["flow"] = qs["flow"][0]
                return outbound, f"Đã nhận cấu hình VLESS ({parsed.hostname}:{parsed.port or 443})"

            if uri.startswith("ss://"):
                body = uri[5:].split("#", 1)[0]
                if "@" in body:
                    cred_b64, host_port = body.rsplit("@", 1)
                    pad = "=" * (-len(cred_b64) % 4)
                    cred = base64.urlsafe_b64decode(cred_b64 + pad).decode("utf-8")
                    method, password = cred.split(":", 1)
                    host, port_s = host_port.rsplit(":", 1)
                else:
                    pad = "=" * (-len(body) % 4)
                    decoded = base64.urlsafe_b64decode(body + pad).decode("utf-8")
                    cred, host_port = decoded.rsplit("@", 1)
                    method, password = cred.split(":", 1)
                    host, port_s = host_port.rsplit(":", 1)
                outbound = {
                    "type": "shadowsocks",
                    "tag": "proxy",
                    "server": host,
                    "server_port": int(port_s),
                    "method": method,
                    "password": password,
                }
                return outbound, f"Đã nhận cấu hình Shadowsocks ({host}:{port_s})"

            if uri.startswith("wireguard://") or uri.startswith("wg://"):
                parsed = urllib.parse.urlparse(uri)
                qs = urllib.parse.parse_qs(parsed.query)
                outbound = {
                    "type": "wireguard",
                    "tag": "proxy",
                    "server": parsed.hostname,
                    "server_port": parsed.port or 51820,
                    "local_address": qs.get("address", ["172.16.0.2/32"])[0].split(","),
                    "private_key": urllib.parse.unquote(parsed.username or ""),
                    "peer_public_key": qs.get("publickey", [""])[0],
                    "mtu": int(qs.get("mtu", ["1280"])[0]),
                }
                return outbound, f"Đã nhận cấu hình WireGuard ({parsed.hostname}:{parsed.port or 51820})"

            return None, "Chỉ hỗ trợ link vless://, ss:// hoặc wireguard://"
        except Exception as exc:
            return None, f"Link cấu hình không hợp lệ: {exc}"

    def build_singbox_config(self, outbound: Dict[str, Any]) -> Dict[str, Any]:
        """Generate a low-latency sing-box mixed proxy config."""
        return {
            "log": {"level": "warn"},
            "dns": {
                "servers": [
                    {"tag": "cf-doh", "address": "https://1.1.1.1/dns-query", "detour": "direct"},
                    {"tag": "local", "address": "1.1.1.1", "detour": "direct"},
                ],
                "strategy": "ipv4_only",
            },
            "inbounds": [
                {
                    "type": "mixed",
                    "tag": "mixed-in",
                    "listen": self.config.proxy_host,
                    "listen_port": self.config.proxy_port,
                    "sniff": True,
                }
            ],
            "outbounds": [
                outbound,
                {"type": "direct", "tag": "direct"},
                {"type": "block", "tag": "block"},
            ],
            "route": {
                "rules": [
                    {"ip_is_private": True, "outbound": "direct"},
                ],
                "final": "proxy",
            },
        }

    def download_singbox_latest(self) -> Tuple[bool, str]:
        """Download official sing-box Windows amd64 binary into bin/sing-box.exe."""
        BIN_DIR.mkdir(parents=True, exist_ok=True)
        try:
            self._log("Đang kiểm tra phiên bản sing-box mới nhất trên GitHub...", "INFO")
            api_req = urllib.request.Request(
                "https://api.github.com/repos/SagerNet/sing-box/releases/latest",
                headers={"User-Agent": "GEI-VPN/1.0"},
            )
            with urllib.request.urlopen(api_req, timeout=15) as resp:
                release = json.loads(resp.read().decode("utf-8"))

            asset_url = None
            for asset in release.get("assets", []):
                name = asset.get("name", "").lower()
                if "windows-amd64.zip" in name and "legacy" not in name:
                    asset_url = asset.get("browser_download_url")
                    break

            if not asset_url:
                return False, "Không tìm thấy gói sing-box Windows amd64."

            zip_path = BIN_DIR / "sing-box.zip"
            self._log("Đang tải lõi sing-box...", "INFO")
            urllib.request.urlretrieve(asset_url, zip_path)

            with zipfile.ZipFile(zip_path, "r") as zf:
                for member in zf.namelist():
                    if member.lower().endswith("sing-box.exe"):
                        with zf.open(member) as src, open(SINGBOX_EXE, "wb") as dst:
                            dst.write(src.read())
                        break

            zip_path.unlink(missing_ok=True)
            if SINGBOX_EXE.exists():
                self._log("Đã cài đặt lõi sing-box thành công!", "SUCCESS")
                return True, "Đã tải sing-box.exe thành công."
            return False, "Không giải nén được sing-box.exe."
        except Exception as exc:
            return False, f"Lỗi tải sing-box: {exc}"

    def start(self) -> Tuple[bool, str]:
        if not self.has_singbox:
            return False, "Chưa có lõi sing-box.exe. Hãy bấm 'Tải lõi sing-box' trong tab Máy chủ."
        outbound, msg = self.parse_server_uri(self.config.custom_server_uri)
        if not outbound:
            return False, msg

        BIN_DIR.mkdir(parents=True, exist_ok=True)
        cfg = self.build_singbox_config(outbound)
        SINGBOX_CONFIG.write_text(json.dumps(cfg, indent=2), encoding="utf-8")

        try:
            self._proc = subprocess.Popen(
                [str(SINGBOX_EXE), "run", "-c", str(SINGBOX_CONFIG)],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            self._log(f"Đã khởi chạy Full-Tunnel sing-box ({msg})", "SUCCESS")
            return True, msg
        except Exception as exc:
            return False, f"Lỗi chạy sing-box: {exc}"

    def stop(self) -> None:
        if self._proc and self._proc.poll() is None:
            try:
                self._proc.terminate()
                self._proc.wait(timeout=3)
            except Exception:
                try:
                    self._proc.kill()
                except Exception:
                    pass
        self._proc = None
        self._log("Đã dừng Full-Tunnel sing-box.", "INFO")
