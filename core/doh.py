"""High-speed DNS-over-HTTPS (DoH) resolver with parallel pre-warming and TTL caching."""

from __future__ import annotations

import asyncio
import ipaddress
import json
import socket
import ssl
import time
from typing import Dict, List, Optional, Tuple
from urllib.parse import quote

from core.config import DOH_PROVIDERS


class DoHResolver:
    """Async & Sync DNS-over-HTTPS resolver optimized for minimal latency."""

    def __init__(self, provider_key: str = "cloudflare") -> None:
        self.provider_key = provider_key if provider_key in DOH_PROVIDERS else "cloudflare"
        # cache: hostname -> (expires_at, [ip1, ip2, ...])
        self._cache: Dict[str, Tuple[float, List[str]]] = {}
        # fastest verified IP cache: hostname -> (expires_at, best_ip)
        self._best_ip_cache: Dict[str, Tuple[float, str]] = {}
        self._ssl_ctx = ssl.create_default_context()
        self._ssl_ctx.check_hostname = True
        self._ssl_ctx.verify_mode = ssl.CERT_REQUIRED

    def set_provider(self, provider_key: str) -> None:
        if provider_key in DOH_PROVIDERS:
            self.provider_key = provider_key

    def clear_cache(self) -> None:
        self._cache.clear()
        self._best_ip_cache.clear()

    def get_best_ip(self, hostname: str) -> Optional[str]:
        entry = self._best_ip_cache.get(hostname.lower())
        if entry and entry[0] > time.monotonic():
            return entry[1]
        return None

    def remember_best_ip(self, hostname: str, ip: str, ttl: int = 300) -> None:
        self._best_ip_cache[hostname.lower()] = (time.monotonic() + ttl, ip)

    @staticmethod
    def is_ip_address(host: str) -> bool:
        try:
            ipaddress.ip_address(host)
            return True
        except ValueError:
            return False

    def _get_provider_order(self) -> List[str]:
        keys = [self.provider_key]
        for k in DOH_PROVIDERS:
            if k not in keys:
                keys.append(k)
        return keys

    def _get_cached(self, hostname: str) -> Optional[List[str]]:
        entry = self._cache.get(hostname)
        if entry and entry[0] > time.monotonic():
            return entry[1]
        return None

    def _store_cache(self, hostname: str, ips: List[str], ttl: int) -> None:
        clamped_ttl = max(60, min(ttl, 3600))
        self._cache[hostname] = (time.monotonic() + clamped_ttl, ips)

    @staticmethod
    def _parse_doh_json(raw_http: bytes) -> Tuple[List[str], int]:
        sep = raw_http.find(b"\r\n\r\n")
        if sep == -1:
            return [], 60
        headers_raw = raw_http[:sep].decode("latin1", errors="ignore").lower()
        body = raw_http[sep + 4 :]

        if "transfer-encoding: chunked" in headers_raw:
            decoded = bytearray()
            idx = 0
            while idx < len(body):
                line_end = body.find(b"\r\n", idx)
                if line_end == -1:
                    break
                size_hex = body[idx:line_end].split(b";")[0].strip()
                try:
                    chunk_size = int(size_hex, 16)
                except ValueError:
                    break
                if chunk_size == 0:
                    break
                chunk_start = line_end + 2
                decoded.extend(body[chunk_start : chunk_start + chunk_size])
                idx = chunk_start + chunk_size + 2
            body = bytes(decoded)

        data = json.loads(body.decode("utf-8", errors="ignore"))
        ips: List[str] = []
        min_ttl = 300
        for ans in data.get("Answer", []):
            if ans.get("type") == 1 and ans.get("data"):
                ip = str(ans["data"]).strip()
                if DoHResolver.is_ip_address(ip):
                    ips.append(ip)
                    ttl = int(ans.get("TTL", 300))
                    min_ttl = min(min_ttl, ttl)
        return ips, min_ttl

    async def _query_provider_async(
        self, hostname: str, provider_key: str, timeout: float = 2.5
    ) -> Tuple[List[str], int]:
        prov = DOH_PROVIDERS[provider_key]
        host_ip = prov["host"]
        sni = prov["sni"]
        path = prov["path"]

        req = (
            f"GET {path}?name={quote(hostname)}&type=A HTTP/1.1\r\n"
            f"Host: {sni}\r\n"
            f"Accept: application/dns-json\r\n"
            f"User-Agent: GEI-VPN/1.1\r\n"
            f"Connection: close\r\n\r\n"
        ).encode("ascii")

        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(
                host=host_ip,
                port=443,
                ssl=self._ssl_ctx,
                server_hostname=sni,
            ),
            timeout=timeout,
        )
        sock = writer.get_extra_info("socket")
        if sock is not None:
            try:
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError:
                pass
        try:
            writer.write(req)
            await asyncio.wait_for(writer.drain(), timeout=timeout)
            raw = await asyncio.wait_for(reader.read(65536), timeout=timeout)
            return self._parse_doh_json(raw)
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass

    async def resolve_async(self, hostname: str, timeout: float = 2.5) -> List[str]:
        hostname = hostname.strip().lower().rstrip(".")
        if self.is_ip_address(hostname):
            return [hostname]

        cached = self._get_cached(hostname)
        if cached:
            return cached

        for pkey in self._get_provider_order():
            try:
                ips, ttl = await self._query_provider_async(hostname, pkey, timeout=timeout)
                if ips:
                    self._store_cache(hostname, ips, ttl)
                    return ips
            except Exception:
                continue

        loop = asyncio.get_running_loop()
        try:
            infos = await loop.getaddrinfo(hostname, None, family=socket.AF_INET)
            ips = list(dict.fromkeys(info[4][0] for info in infos))
            if ips:
                self._store_cache(hostname, ips, 60)
                return ips
        except Exception:
            pass
        return []

    async def prewarm_async(self, domains: List[str]) -> int:
        """Pre-resolve critical Steam/Game domains in parallel so first load has 0ms DNS delay."""
        unique = list(dict.fromkeys(d.strip().lower().lstrip(".") for d in domains if d.strip()))
        tasks = [self.resolve_async(d, timeout=3.0) for d in unique]
        results = await asyncio.gather(*tasks, return_exceptions=True)
        return sum(1 for r in results if isinstance(r, list) and len(r) > 0)

    def resolve_sync(self, hostname: str, timeout: float = 3.0) -> List[str]:
        hostname = hostname.strip().lower().rstrip(".")
        if self.is_ip_address(hostname):
            return [hostname]

        cached = self._get_cached(hostname)
        if cached:
            return cached

        for pkey in self._get_provider_order():
            prov = DOH_PROVIDERS[pkey]
            try:
                with socket.create_connection((prov["host"], 443), timeout=timeout) as sock:
                    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    with self._ssl_ctx.wrap_socket(sock, server_hostname=prov["sni"]) as ssock:
                        req = (
                            f"GET {prov['path']}?name={quote(hostname)}&type=A HTTP/1.1\r\n"
                            f"Host: {prov['sni']}\r\n"
                            f"Accept: application/dns-json\r\n"
                            f"User-Agent: GEI-VPN/1.1\r\n"
                            f"Connection: close\r\n\r\n"
                        ).encode("ascii")
                        ssock.sendall(req)
                        chunks = []
                        while True:
                            chunk = ssock.recv(8192)
                            if not chunk:
                                break
                            chunks.append(chunk)
                        ips, ttl = self._parse_doh_json(b"".join(chunks))
                        if ips:
                            self._store_cache(hostname, ips, ttl)
                            return ips
            except Exception:
                continue
        return []

    def benchmark_providers(self) -> Dict[str, Optional[float]]:
        """Measure TLS+DoH roundtrip latency (ms) for every configured DoH provider."""
        results: Dict[str, Optional[float]] = {}
        for key, prov in DOH_PROVIDERS.items():
            t0 = time.perf_counter()
            try:
                with socket.create_connection((prov["host"], 443), timeout=2.0) as sock:
                    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    with self._ssl_ctx.wrap_socket(sock, server_hostname=prov["sni"]) as ssock:
                        req = (
                            f"GET {prov['path']}?name=store.steampowered.com&type=A HTTP/1.1\r\n"
                            f"Host: {prov['sni']}\r\n"
                            f"Accept: application/dns-json\r\n"
                            f"Connection: close\r\n\r\n"
                        ).encode("ascii")
                        ssock.sendall(req)
                        data = ssock.recv(4096)
                        if data:
                            results[key] = round((time.perf_counter() - t0) * 1000.0, 1)
                        else:
                            results[key] = None
            except Exception:
                results[key] = None
        return results
