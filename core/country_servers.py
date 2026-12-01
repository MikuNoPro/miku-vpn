"""High-speed Multi-Country VPN/Relay directory, 2-stage fast verifier, and Public IP checker.

Speed Optimizations:
1. Queries GeoNode sorted by lowest responseTime (fastest nodes first) + ProxyScrape (low-timeout).
2. Stage 1: 40-thread sub-second TCP pre-filter (0.9s timeout) drops dead/laggy relays instantly.
3. Stage 2: Concurrent HTTPS CONNECT / SOCKS5 + TLS handshake benchmark (2.0s timeout).
4. Sorts verified relays strictly by lowest end-to-end TLS handshake RTT.
"""

from __future__ import annotations

import base64
import json
import socket
import ssl
import struct
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

COUNTRIES: List[Dict[str, str]] = [
    {"code": "VN", "flag": "🇻🇳", "name": "Vietnam (DPI Bypass • 0ms Game)", "region": "SEA"},
    {"code": "SG", "flag": "🇸🇬", "name": "Singapore (Gaming SEA)", "region": "SEA"},
    {"code": "JP", "flag": "🇯🇵", "name": "Japan (Tokyo)", "region": "East Asia"},
    {"code": "KR", "flag": "🇰🇷", "name": "South Korea (Seoul)", "region": "East Asia"},
    {"code": "HK", "flag": "🇭🇰", "name": "Hong Kong", "region": "East Asia"},
    {"code": "TW", "flag": "🇹🇼", "name": "Taiwan (Taipei)", "region": "East Asia"},
    {"code": "TH", "flag": "🇹🇭", "name": "Thailand (Bangkok)", "region": "SEA"},
    {"code": "US", "flag": "🇺🇸", "name": "United States", "region": "Americas"},
    {"code": "CA", "flag": "🇨🇦", "name": "Canada", "region": "Americas"},
    {"code": "GB", "flag": "🇬🇧", "name": "United Kingdom", "region": "Europe"},
    {"code": "DE", "flag": "🇩🇪", "name": "Germany", "region": "Europe"},
    {"code": "FR", "flag": "🇫🇷", "name": "France", "region": "Europe"},
]

COUNTRY_MAP: Dict[str, Dict[str, str]] = {c["code"]: c for c in COUNTRIES}


@dataclass
class CountryRelay:
    country_code: str
    protocol: str  # "http" or "socks5"
    host: str
    port: int
    ping_ms: Optional[float] = None
    city: str = ""
    username: str = ""
    password: str = ""
    source: str = "public"
    failures: int = 0

    @property
    def label(self) -> str:
        c = COUNTRY_MAP.get(self.country_code, {"flag": "🌐", "name": self.country_code})
        loc = f" ({self.city})" if self.city else ""
        return f"{c['flag']} {self.country_code}{loc} — {self.host}:{self.port} [{self.protocol.upper()}]"


@dataclass
class PublicIPInfo:
    ok: bool
    ip: str
    country: str
    country_code: str
    city: str
    isp: str
    error: str = ""

    @property
    def flag(self) -> str:
        c = COUNTRY_MAP.get(self.country_code.upper())
        return c["flag"] if c else "🌐"


def parse_proxy_uri(uri: str, country_code: str = "CUSTOM") -> Optional[CountryRelay]:
    """Parse http:// or socks5:// proxy URI into a CountryRelay."""
    uri = uri.strip()
    if not (uri.startswith("http://") or uri.startswith("https://") or uri.startswith("socks5://")):
        return None
    try:
        parsed = urllib.parse.urlparse(uri)
        proto = "socks5" if parsed.scheme.startswith("socks") else "http"
        if not parsed.hostname or not parsed.port:
            return None
        return CountryRelay(
            country_code=country_code.upper(),
            protocol=proto,
            host=parsed.hostname,
            port=int(parsed.port),
            username=urllib.parse.unquote(parsed.username or ""),
            password=urllib.parse.unquote(parsed.password or ""),
            source="custom",
        )
    except Exception:
        return None


def _fetch_geonode_candidates(country_code: str, limit: int = 40) -> List[CountryRelay]:
    """Fetch fastest relays from GeoNode sorted by responseTime ascending."""
    url = (
        f"https://proxylist.geonode.com/api/proxy-list?"
        f"limit={limit}&page=1&sort_by=responseTime&sort_type=asc"
        f"&country={country_code.upper()}&protocols=socks5%2Chttp"
    )
    relays: List[CountryRelay] = []
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "GEI-VPN/1.2"})
        with urllib.request.urlopen(req, timeout=4.5) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
        for item in data.get("data", []):
            ip = item.get("ip")
            port = item.get("port")
            protos = item.get("protocols") or []
            if not ip or not port:
                continue
            proto = "socks5" if "socks5" in protos else "http"
            relays.append(
                CountryRelay(
                    country_code=country_code.upper(),
                    protocol=proto,
                    host=str(ip),
                    port=int(port),
                    city=str(item.get("city") or ""),
                    source="geonode",
                )
            )
    except Exception:
        pass
    return relays


def _fetch_proxyscrape_candidates(
    country_code: str, protocol: str = "http", max_timeout_ms: int = 2000
) -> List[CountryRelay]:
    """Fetch low-latency relays from ProxyScrape."""
    url = (
        f"https://api.proxyscrape.com/v2/?request=displayproxies"
        f"&protocol={protocol}&timeout={max_timeout_ms}&country={country_code.upper()}&ssl=yes&anonymity=all"
    )
    relays: List[CountryRelay] = []
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "GEI-VPN/1.2"})
        with urllib.request.urlopen(req, timeout=4.5) as resp:
            text = resp.read().decode("utf-8", errors="ignore")
        for line in text.splitlines()[:40]:
            line = line.strip()
            if ":" not in line:
                continue
            h, p = line.rsplit(":", 1)
            try:
                relays.append(
                    CountryRelay(
                        country_code=country_code.upper(),
                        protocol=protocol,
                        host=h.strip(),
                        port=int(p.strip()),
                        source="proxyscrape",
                    )
                )
            except ValueError:
                continue
    except Exception:
        pass
    return relays


def _fast_tcp_probe(relay: CountryRelay, timeout: float = 0.9) -> Optional[Tuple[float, CountryRelay]]:
    """Stage 1: Sub-second TCP connect probe to eliminate dead/laggy nodes immediately."""
    t0 = time.perf_counter()
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        sock.connect((relay.host, relay.port))
        ms = round((time.perf_counter() - t0) * 1000.0, 1)
        return (ms, relay)
    except Exception:
        return None
    finally:
        try:
            sock.close()
        except Exception:
            pass


def verify_relay_tunnel(relay: CountryRelay, timeout: float = 2.5) -> Optional[CountryRelay]:
    """Stage 2: Actively test real domain HTTPS CONNECT/SOCKS5 + TLS + HTTP response."""
    t0 = time.perf_counter()
    target_domain = "api.ipify.org"
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        sock.connect((relay.host, relay.port))
        if relay.protocol == "socks5":
            if relay.username:
                sock.sendall(b"\x05\x02\x00\x02")
            else:
                sock.sendall(b"\x05\x01\x00")
            rep = sock.recv(2)
            if len(rep) < 2 or rep[0] != 5 or rep[1] == 0xFF:
                return None
            if rep[1] == 2:
                u = relay.username.encode("utf-8")
                pw = relay.password.encode("utf-8")
                sock.sendall(bytes([1, len(u)]) + u + bytes([len(pw)]) + pw)
                auth_rep = sock.recv(2)
                if len(auth_rep) < 2 or auth_rep[1] != 0:
                    return None
            dom_b = target_domain.encode("ascii")
            sock.sendall(b"\x05\x01\x00\x03" + bytes([len(dom_b)]) + dom_b + struct.pack("!H", 443))
            conn_rep = sock.recv(16)
            if len(conn_rep) < 2 or conn_rep[1] != 0:
                return None
        else:
            auth_hdr = ""
            if relay.username:
                tok = base64.b64encode(f"{relay.username}:{relay.password}".encode()).decode()
                auth_hdr = f"Proxy-Authorization: Basic {tok}\r\n"
            req = (
                f"CONNECT {target_domain}:443 HTTP/1.1\r\n"
                f"Host: {target_domain}:443\r\n"
                f"{auth_hdr}"
                "Proxy-Connection: keep-alive\r\n\r\n"
            ).encode("ascii")
            sock.sendall(req)
            resp = b""
            while b"\r\n\r\n" not in resp and len(resp) < 2048:
                chunk = sock.recv(512)
                if not chunk:
                    break
                resp += chunk
            first = resp.split(b"\r\n", 1)[0]
            if b" 200" not in first:
                return None

        ctx = ssl.create_default_context()
        with ctx.wrap_socket(sock, server_hostname=target_domain) as ssock:
            ssock.settimeout(timeout)
            ssock.sendall(
                f"GET /?format=text HTTP/1.1\r\nHost: {target_domain}\r\nConnection: close\r\n\r\n".encode("ascii")
            )
            data = ssock.recv(512)
            if not data.startswith(b"HTTP/"):
                return None
            relay.ping_ms = round((time.perf_counter() - t0) * 1000.0, 1)
            return relay
    except Exception:
        return None
    finally:
        try:
            sock.close()
        except Exception:
            pass


def fetch_verified_country_relays(
    country_code: str,
    max_results: int = 6,
    custom_relays: Optional[List[CountryRelay]] = None,
) -> List[CountryRelay]:
    """2-Stage Ultra-Fast Discovery: TCP pre-filter (<900ms) -> Parallel TLS benchmark."""
    code = country_code.upper()
    candidates: List[CountryRelay] = []
    if custom_relays:
        candidates.extend([r for r in custom_relays if r.country_code.upper() == code])

    # Fetch from fast endpoints in parallel
    with ThreadPoolExecutor(max_workers=4) as pool:
        f1 = pool.submit(_fetch_geonode_candidates, code, 40)
        f2 = pool.submit(_fetch_proxyscrape_candidates, code, "http", 2000)
        f3 = pool.submit(_fetch_proxyscrape_candidates, code, "socks5", 2000)
        f4 = pool.submit(_fetch_proxyscrape_candidates, code, "http", 4500)
        for f in (f1, f2, f3, f4):
            try:
                candidates.extend(f.result())
            except Exception:
                pass

    # Deduplicate by (host, port)
    seen = set()
    unique: List[CountryRelay] = []
    for r in candidates:
        key = (r.host, r.port)
        if key not in seen:
            seen.add(key)
            unique.append(r)

    if not unique:
        return []

    # STAGE 1: 40-worker sub-second TCP pre-filter (drops dead/slow nodes in <1s)
    tcp_survivors: List[Tuple[float, CountryRelay]] = []
    with ThreadPoolExecutor(max_workers=40) as pool:
        futs = [pool.submit(_fast_tcp_probe, r, 0.9) for r in unique[:80]]
        for fut in as_completed(futs):
            try:
                res = fut.result()
                if res is not None:
                    tcp_survivors.append(res)
            except Exception:
                pass

    # If strict 0.9s filter found nothing (e.g., far EU/US nodes), retry top 25 with 1.8s
    if not tcp_survivors:
        with ThreadPoolExecutor(max_workers=25) as pool:
            futs = [pool.submit(_fast_tcp_probe, r, 1.8) for r in unique[:25]]
            for fut in as_completed(futs):
                try:
                    res = fut.result()
                    if res is not None:
                        tcp_survivors.append(res)
                except Exception:
                    pass

    if not tcp_survivors:
        return []

    # Sort TCP survivors by lowest TCP handshake ping first!
    tcp_survivors.sort(key=lambda item: item[0])
    top_candidates = [item[1] for item in tcp_survivors[:24]]

    # STAGE 2: Parallel HTTPS + TLS tunnel benchmark on the fastest TCP survivors
    verified: List[CountryRelay] = []
    with ThreadPoolExecutor(max_workers=16) as pool:
        futs = [pool.submit(verify_relay_tunnel, r, 2.2) for r in top_candidates]
        for fut in as_completed(futs):
            try:
                res = fut.result()
                if res is not None:
                    verified.append(res)
                    if len(verified) >= max_results:
                        break
            except Exception:
                pass

    verified.sort(key=lambda r: r.ping_ms if r.ping_ms is not None else 99999.0)
    return verified


def check_public_ip(
    proxy_host: str = "127.0.0.1",
    proxy_port: int = 10809,
    use_proxy: bool = False,
    timeout: float = 6.0,
) -> PublicIPInfo:
    """Check current visible Public IP and Country (either Direct or through local proxy)."""
    try:
        if use_proxy:
            opener = urllib.request.build_opener(
                urllib.request.ProxyHandler(
                    {
                        "http": f"http://{proxy_host}:{proxy_port}",
                        "https": f"http://{proxy_host}:{proxy_port}",
                    }
                )
            )
        else:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

        req = urllib.request.Request(
            "https://ipwho.is/", headers={"User-Agent": "GEI-VPN/1.2"}
        )
        with opener.open(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
        if data.get("success", True) and data.get("ip"):
            conn = data.get("connection") or {}
            return PublicIPInfo(
                ok=True,
                ip=str(data.get("ip", "")),
                country=str(data.get("country", "Unknown")),
                country_code=str(data.get("country_code", "")).upper(),
                city=str(data.get("city", "")),
                isp=str(conn.get("isp") or conn.get("org") or ""),
            )
    except Exception as exc:
        return PublicIPInfo(
            ok=False, ip="", country="", country_code="", city="", isp="", error=str(exc)
        )
    return PublicIPInfo(ok=False, ip="", country="", country_code="", city="", isp="", error="Không đọc được IP")
