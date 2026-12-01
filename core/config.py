"""Configuration management and defaults for GEI VPN."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import List, Dict, Any

APP_NAME = "Miku VPN"
APP_VERSION = "1.1.0"
GITHUB_REPO = "MikuNoPro/miku-vpn"
TARGET_PING_MS = 75

if getattr(sys, "frozen", False):
    BASE_DIR = Path(sys.executable).resolve().parent
    RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", BASE_DIR))
else:
    BASE_DIR = Path(__file__).resolve().parent.parent
    RESOURCE_DIR = BASE_DIR
CONFIG_FILE = BASE_DIR / "config.json"
BIN_DIR = BASE_DIR / "bin"
ASSETS_DIR = RESOURCE_DIR / "assets"

# Domains blocked or throttled by ISPs (Steam Store, Community, Gaming)
DEFAULT_BYPASS_DOMAINS: List[str] = [
    "steampowered.com",
    "store.steampowered.com",
    "steamcommunity.com",
    "checkout.steampowered.com",
    "login.steampowered.com",
    "help.steampowered.com",
    "api.steampowered.com",
    "steamstatic.com",
    "steamusercontent.com",
    "steam-chat.com",
    "steamgames.com",
    "steamcdn-a.akamaihd.net",
    "akamaihd.net",
    "fastly.steamstatic.com",
    "shared.fastly.steamstatic.com",
    "cdn.cloudflare.steamstatic.com",
    "s.team",
]

# Direct DoH endpoints by IP so ISP DNS poisoning cannot block the DoH lookup itself
DOH_PROVIDERS: Dict[str, Dict[str, str]] = {
    "cloudflare": {
        "name": "Cloudflare DoH (1.1.1.1)",
        "host": "1.1.1.1",
        "sni": "cloudflare-dns.com",
        "path": "/dns-query",
        "region": "VN / SG Anycast",
    },
    "cloudflare_alt": {
        "name": "Cloudflare DoH (1.0.0.1)",
        "host": "1.0.0.1",
        "sni": "cloudflare-dns.com",
        "path": "/dns-query",
        "region": "VN / SG Anycast",
    },
    "google": {
        "name": "Google DoH (8.8.8.8)",
        "host": "8.8.8.8",
        "sni": "dns.google",
        "path": "/resolve",
        "region": "SG / Global Anycast",
    },
    "quad9": {
        "name": "Quad9 DoH (9.9.9.9)",
        "host": "9.9.9.9",
        "sni": "dns.quad9.net",
        "path": "/dns-query",
        "region": "SG / HK Anycast",
    },
    "adguard": {
        "name": "AdGuard Ad-Block DoH (94.140.14.14)",
        "host": "94.140.14.14",
        "sni": "dns.adguard-dns.com",
        "path": "/dns-query",
        "region": "Ad & Tracker Blocker",
    },
}

# Gaming & Valve SEA/VN nodes for real-time <75ms ping monitoring and routing
DEFAULT_GAMING_NODES: List[Dict[str, Any]] = [
    {
        "id": "vn-cf-hcm",
        "name": "Vietnam Edge (CF Anycast)",
        "region": "VN",
        "host": "1.1.1.1",
        "port": 443,
        "type": "direct_dpi",
        "note": "Lowest local latency in VN (~15-45ms)",
    },
    {
        "id": "warp-anycast",
        "name": "Cloudflare WARP Gaming PoP",
        "region": "VN/SG",
        "host": "162.159.192.1",
        "port": 2408,
        "tcp_probe_host": "1.0.0.1",
        "tcp_probe_port": 443,
        "type": "warp",
        "note": "Full-Tunnel WARP Gaming (~15-45ms)",
    },
    {
        "id": "sg-google-edge",
        "name": "Singapore - Gaming Backbone",
        "region": "SG",
        "host": "8.8.8.8",
        "port": 443,
        "type": "gaming_relay",
        "note": "Singapore international route (~25-50ms)",
    },
    {
        "id": "sg-aws-sea",
        "name": "Singapore - SEA Game Server",
        "region": "SG",
        "host": "dynamodb.ap-southeast-1.amazonaws.com",
        "port": 443,
        "type": "gaming_relay",
        "note": "SEA Singapore game cluster (~30-55ms)",
    },
    {
        "id": "hk-aws-east",
        "name": "Hong Kong - East Asia Gaming",
        "region": "HK",
        "host": "dynamodb.ap-east-1.amazonaws.com",
        "port": 443,
        "type": "gaming_relay",
        "note": "Hong Kong gaming cluster (~25-55ms)",
    },
    {
        "id": "jp-aws-tokyo",
        "name": "Japan - Tokyo Gaming",
        "region": "JP",
        "host": "dynamodb.ap-northeast-1.amazonaws.com",
        "port": 443,
        "type": "gaming_relay",
        "note": "East Asia Tokyo cluster (~60-85ms)",
    },
]


@dataclass
class AppConfig:
    # Mode: "dpi_bypass" (no external server, DoH + TLS split, 0ms game overhead)
    # or "full_tunnel" (sing-box / WARP / custom node with <75ms auto-select)
    mode: str = "dpi_bypass"
    proxy_host: str = "127.0.0.1"
    proxy_port: int = 10809
    pac_port: int = 10810
    # Proxy scope for dpi_bypass: "pac_smart" (Steam/blocked via bypass, games direct)
    # or "global_proxy" (all Windows HTTP/HTTPS via DPI bypass + DoH)
    proxy_scope: str = "pac_smart"
    doh_provider: str = "cloudflare"
    # DPI fragmentation settings
    dpi_fragment_enabled: bool = True
    dpi_chunk_size: int = 2
    dpi_split_count: int = 8
    dpi_chunk_delay_ms: float = 0.5
    # Gaming ping target
    target_ping_ms: int = TARGET_PING_MS
    selected_node_id: str = "auto"
    selected_country: str = "VN"
    auto_select_fastest: bool = True
    # Custom domains
    bypass_domains: List[str] = field(default_factory=lambda: list(DEFAULT_BYPASS_DOMAINS))
    # Custom server URI (WireGuard / VLESS / Shadowsocks / SOCKS5 / HTTP) for Full-Tunnel or Country IP
    custom_server_uri: str = ""
    # Stored custom country relays: [{"country_code": "JP", "uri": "socks5://..."}]
    custom_country_relays: List[Dict[str, str]] = field(default_factory=list)
    # Stored WARP credentials (auto-registered if user uses WARP Full-Tunnel)
    warp_config: Dict[str, Any] = field(default_factory=dict)
    # v1.1.0 Automation & Personalization
    auto_game_detect: bool = True
    auto_game_switch_vn: bool = True
    minimize_to_tray: bool = True
    start_with_windows: bool = False
    global_hotkey_enabled: bool = True
    adblock_doh_enabled: bool = False
    custom_wallpaper_path: str = ""
    bg_blur_radius: float = 1.4
    bg_overlay_alpha: float = 0.46

    @classmethod
    def load(cls) -> "AppConfig":
        if CONFIG_FILE.exists():
            try:
                data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
                valid_fields = {f.name for f in cls.__dataclass_fields__.values()}
                filtered = {k: v for k, v in data.items() if k in valid_fields}
                return cls(**filtered)
            except Exception:
                pass
        cfg = cls()
        cfg.save()
        return cfg

    def save(self) -> None:
        CONFIG_FILE.write_text(
            json.dumps(asdict(self), indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
