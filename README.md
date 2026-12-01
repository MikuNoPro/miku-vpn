# ⚡ Miku VPN v1.1.0 (ROG × Hatsune Miku Edition)

A sleek, ultra-lightweight Windows Gaming VPN & Steam Unblocker built with an English **ROG × Hatsune Miku** neon UI — designed to unblock Steam Store/Community anytime, switch public IP across 12 countries, and keep game ping **< 75ms**.

## ✨ What's New in v1.1.0
- **ROG × Hatsune Miku English UI:** Redesigned 6-tab dark neon interface (`Dashboard`, `Regions & Ping`, `Game Optimizer`, `Steam & Bypass`, `Settings`, `System Logs`) with zero-CPU animated Power Ring, neon area-fill Ping Graph, and seamless cards.
- **12-Country Real IP Switcher:** Switch public IP across 🇻🇳 VN, 🇸🇬 SG, 🇯🇵 JP, 🇰🇷 KR, 🇭🇰 HK, 🇹🇼 TW, 🇹🇭 TH, 🇺🇸 US, 🇨🇦 CA, 🇬🇧 GB, 🇩🇪 DE, 🇫🇷 FR with **2-Stage Fast Relay Scan** and **Hedged Parallel Relay Racing** (300ms backup race).
- **Auto-Game Detection & Auto-Boost:** Automatically detects launched games (CS2, Valorant, Dota 2, LoL, PUBG, Apex, Genshin, Elden Ring, etc.), boosts CPU priority, and switches foreign relays back to **0ms VN DPI Bypass**.
- **System Tray + Start with Windows + Global Hotkey (`Ctrl+Shift+M`):** Minimize smoothly to the Windows System Tray and toggle VPN in-game.
- **1-Click Game Optimizer:** Disables Nagle's Algorithm (`TCPNoDelay=1`), removes `NetworkThrottlingIndex`, sets `1.1.1.1 / 8.8.8.8` Gaming DNS, and activates High Performance power plan.
- **DNS Ad-Blocker (AdGuard DoH), Built-in Speedtest, Custom Wallpaper + Blur/Darkness Sliders & GitHub Auto-Updater.**

## 🚀 Quick Start
- **Standalone EXE (Recommended):** Download `Miku_VPN_v1.1.0.exe` from [Releases](https://github.com/MikuNoPro/miku-vpn/releases/latest) and double-click to run (no Python required).
- **Run from Source:**
  ```powershell
  pip install -r requirements.txt
  python main.py
  ```
