"""Ultra-Low-Latency Async HTTP/HTTPS + SOCKS5 DPI Bypass Proxy & Smart PAC Server.

Speed & Latency Optimizations:
1. Pre-warmed DoH DNS cache (0ms DNS lookup for Steam Store/Community/CDN).
2. Multi-IP Happy-Eyeballs Connection Racing (automatically connects to fastest CDN edge IP).
3. Precision 2-Record SNI-Targeted TLS Fragmentation with 0ms artificial delay.
4. High-throughput 256KB socket buffers + TCP_NODELAY on both client & upstream sockets.
5. Smart Split-Tunnel PAC: Steam Store -> Bypass, Game Servers & Heavy Downloads -> Direct.
"""

from __future__ import annotations

import asyncio
import base64
import socket
import struct
import threading
import time
from dataclasses import dataclass
from typing import Callable, List, Optional, Tuple

from core.config import AppConfig
from core.country_servers import CountryRelay
from core.doh import DoHResolver

RELAY_CHUNK_SIZE = 65536
SOCKET_BUF_SIZE = 262144  # 256 KB for faster Steam Store / asset loading


@dataclass
class TrafficStats:
    bytes_up: int = 0
    bytes_down: int = 0
    active_connections: int = 0
    total_connections: int = 0
    bypassed_connections: int = 0
    up_bps: float = 0.0
    down_bps: float = 0.0


def _tune_socket(sock: Optional[socket.socket]) -> None:
    """Apply TCP_NODELAY and 256KB send/receive buffers for lowest latency & fastest load."""
    if sock is None:
        return
    try:
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    except OSError:
        pass
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, SOCKET_BUF_SIZE)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, SOCKET_BUF_SIZE)
    except OSError:
        pass


def _find_sni_split_offset(payload: bytes, host: str) -> int:
    """Locate the middle of the SNI hostname inside a TLS ClientHello payload."""
    host_b = host.encode("ascii", errors="ignore").lower()
    if host_b:
        idx = payload.lower().find(host_b)
        if idx > 0:
            # Split right in the middle of the SNI domain name
            return idx + max(2, len(host_b) // 2)
    # Fallback: split early in ClientHello (after handshake header)
    return min(max(2, len(payload) // 4), 48)


def build_tls_fragmented_records(
    client_hello: bytes, host: str = "", split_pos: int = 2
) -> Optional[List[bytes]]:
    """Split a TLS ClientHello record right through the SNI into 2 valid TLS records.

    Using a precision 2-record split (instead of 10+ tiny chunks) defeats SNI DPI
    while adding near-zero syscall or RTT overhead.
    """
    if len(client_hello) < 12:
        return None
    content_type = client_hello[0]
    ver_major = client_hello[1]
    ver_minor = client_hello[2]
    if content_type != 0x16 or ver_major != 0x03:
        return None

    record_len = struct.unpack("!H", client_hello[3:5])[0]
    if 5 + record_len > len(client_hello):
        return None

    payload = client_hello[5 : 5 + record_len]
    trailing = client_hello[5 + record_len :]
    header_prefix = bytes([content_type, ver_major, ver_minor])

    cut = _find_sni_split_offset(payload, host)
    if cut <= 0 or cut >= len(payload):
        cut = max(2, min(split_pos, len(payload) - 1))

    part1 = payload[:cut]
    part2 = payload[cut:]
    records = [
        header_prefix + struct.pack("!H", len(part1)) + part1,
        header_prefix + struct.pack("!H", len(part2)) + part2,
    ]
    if trailing:
        records.append(trailing)
    return records


class DPIBypassProxy:
    """Runs the optimized asyncio DPI-bypass proxy (HTTP/HTTPS + SOCKS5) and PAC server."""

    def __init__(
        self,
        config: AppConfig,
        log_callback: Optional[Callable[[str, str], None]] = None,
    ) -> None:
        self.config = config
        self.doh = DoHResolver(config.doh_provider)
        self.log_callback = log_callback
        self.stats = TrafficStats()

        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._thread: Optional[threading.Thread] = None
        self._proxy_server: Optional[asyncio.AbstractServer] = None
        self._pac_server: Optional[asyncio.AbstractServer] = None
        self._running = False
        self._ready_event = threading.Event()
        self._start_error: Optional[str] = None

        self._last_speed_time = time.monotonic()
        self._last_up = 0
        self._last_down = 0

        # Active upstream country relay pool (empty = Direct VN DPI Bypass)
        self._upstream_relays: List[CountryRelay] = []
        self._active_relay_idx: int = 0

    def set_upstream_relays(self, relays: List[CountryRelay]) -> None:
        """Set verified upstream relays for foreign country IP routing (empty = Direct VN)."""
        self._upstream_relays = list(relays)
        self._active_relay_idx = 0

    @property
    def active_relay(self) -> Optional[CountryRelay]:
        if not self._upstream_relays:
            return None
        return self._upstream_relays[self._active_relay_idx % len(self._upstream_relays)]

    @property
    def is_running(self) -> bool:
        return self._running

    def _log(self, msg: str, level: str = "INFO") -> None:
        if self.log_callback:
            try:
                self.log_callback(msg, level)
            except Exception:
                pass

    def update_config(self, config: AppConfig) -> None:
        self.config = config
        self.doh.set_provider(config.doh_provider)

    def should_dpi_bypass(self, host: str) -> bool:
        # When tunneling via a foreign country relay, traffic exits from that country directly
        if self._upstream_relays:
            return False
        if not self.config.dpi_fragment_enabled:
            return False
        if self.config.proxy_scope == "global_proxy":
            return True
        host_l = host.lower().rstrip(".")
        for domain in self.config.bypass_domains:
            d = domain.strip().lower().lstrip(".")
            if not d:
                continue
            if host_l == d or host_l.endswith("." + d):
                return True
        return False

    def generate_pac_script(self) -> str:
        proxy_str = f"PROXY {self.config.proxy_host}:{self.config.proxy_port}; DIRECT"
        if self.config.proxy_scope == "global_proxy":
            return (
                "function FindProxyForURL(url, host) {\n"
                "  if (isPlainHostName(host) || shExpMatch(host, '127.*') || "
                "shExpMatch(host, '192.168.*') || shExpMatch(host, '10.*') || "
                "dnsDomainIs(host, '.local')) return 'DIRECT';\n"
                f"  return '{proxy_str}';\n"
                "}\n"
            )

        # Always keep heavy Steam game-download CDNs direct for maximum download speed
        conditions = [
            "  if (dnsDomainIs(host, '.steamcontent.com') || dnsDomainIs(host, '.valve.net')) return 'DIRECT';"
        ]
        for dom in self.config.bypass_domains:
            d = dom.strip().lower().lstrip(".")
            if d:
                conditions.append(
                    f"  if (host === '{d}' || dnsDomainIs(host, '.{d}')) return '{proxy_str}';"
                )
        cond_block = "\n".join(conditions)
        return (
            "function FindProxyForURL(url, host) {\n"
            "  host = host.toLowerCase();\n"
            f"{cond_block}\n"
            "  return 'DIRECT';\n"
            "}\n"
        )

    def start(self) -> Tuple[bool, str]:
        if self._running:
            return True, "Proxy đã đang chạy."
        self._ready_event.clear()
        self._start_error = None
        self._thread = threading.Thread(target=self._run_loop, name="GEI-DPI-Proxy", daemon=True)
        self._thread.start()
        self._ready_event.wait(timeout=5.0)
        if self._start_error:
            return False, self._start_error
        return True, f"DPI Bypass Proxy đang chạy tại {self.config.proxy_host}:{self.config.proxy_port}"

    def stop(self) -> None:
        if not self._running:
            return
        self._running = False
        if self._loop and self._loop.is_running():
            asyncio.run_coroutine_threadsafe(self._shutdown_servers(), self._loop)
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=3.0)
        self.stats.active_connections = 0
        self.stats.up_bps = 0.0
        self.stats.down_bps = 0.0
        self._log("Đã dừng lõi DPI Bypass Proxy.", "INFO")

    def sample_speed(self) -> Tuple[float, float]:
        now = time.monotonic()
        dt = max(0.05, now - self._last_speed_time)
        up_bps = (self.stats.bytes_up - self._last_up) / dt
        down_bps = (self.stats.bytes_down - self._last_down) / dt
        self._last_speed_time = now
        self._last_up = self.stats.bytes_up
        self._last_down = self.stats.bytes_down
        self.stats.up_bps = max(0.0, up_bps)
        self.stats.down_bps = max(0.0, down_bps)
        return self.stats.up_bps, self.stats.down_bps

    def _run_loop(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        try:
            loop.run_until_complete(self._start_servers())
            self._running = True
            self._ready_event.set()
            # Pre-warm DoH cache in background so Steam Store loads immediately
            loop.create_task(self._prewarm_steam_dns())
            loop.run_forever()
        except Exception as exc:
            self._start_error = str(exc)
            self._ready_event.set()
            self._log(f"Lỗi khởi động proxy: {exc}", "ERROR")
        finally:
            try:
                pending = asyncio.all_tasks(loop)
                for task in pending:
                    task.cancel()
                if pending:
                    loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            except Exception:
                pass
            loop.close()
            self._running = False

    async def _prewarm_steam_dns(self) -> None:
        try:
            count = await self.doh.prewarm_async(self.config.bypass_domains[:14])
            self._log(f"Đã nạp sẵn cache DoH cho {count} tên miền Steam/CDN (0ms DNS delay).", "SUCCESS")
        except Exception:
            pass

    async def _start_servers(self) -> None:
        self._proxy_server = await asyncio.start_server(
            self._handle_client,
            host=self.config.proxy_host,
            port=self.config.proxy_port,
        )
        self._pac_server = await asyncio.start_server(
            self._handle_pac_request,
            host=self.config.proxy_host,
            port=self.config.pac_port,
        )
        self._log(
            f"Proxy tốc độ cao lắng nghe tại {self.config.proxy_host}:{self.config.proxy_port}",
            "SUCCESS",
        )

    async def _shutdown_servers(self) -> None:
        if self._proxy_server:
            self._proxy_server.close()
        if self._pac_server:
            self._pac_server.close()
        if self._loop:
            self._loop.stop()

    async def _handle_pac_request(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            await asyncio.wait_for(reader.read(2048), timeout=2.0)
            pac_body = self.generate_pac_script().encode("utf-8")
            resp = (
                "HTTP/1.1 200 OK\r\n"
                "Content-Type: application/x-ns-proxy-autoconfig\r\n"
                f"Content-Length: {len(pac_body)}\r\n"
                "Cache-Control: no-cache\r\n"
                "Connection: close\r\n\r\n"
            ).encode("ascii") + pac_body
            writer.write(resp)
            await writer.drain()
        except Exception:
            pass
        finally:
            writer.close()

    async def _handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        _tune_socket(writer.get_extra_info("socket"))
        self.stats.active_connections += 1
        self.stats.total_connections += 1
        try:
            first_byte = await asyncio.wait_for(reader.read(1), timeout=15.0)
            if not first_byte:
                return
            if first_byte == b"\x05":
                await self._handle_socks5(reader, writer)
            else:
                await self._handle_http(first_byte, reader, writer)
        except Exception:
            pass
        finally:
            self.stats.active_connections = max(0, self.stats.active_connections - 1)
            writer.close()

    async def _open_via_relay(
        self, relay: CountryRelay, target_host: str, target_port: int
    ) -> Tuple[asyncio.StreamReader, asyncio.StreamWriter, str]:
        """Establish a low-latency tunnel to target_host:target_port through a CountryRelay."""
        r, w = await asyncio.wait_for(
            asyncio.open_connection(relay.host, relay.port), timeout=2.5
        )
        _tune_socket(w.get_extra_info("socket"))
        try:
            if relay.protocol == "socks5":
                if relay.username:
                    w.write(b"\x05\x02\x00\x02")
                else:
                    w.write(b"\x05\x01\x00")
                await w.drain()
                rep = await asyncio.wait_for(r.readexactly(2), timeout=2.5)
                if rep[0] != 5 or rep[1] == 0xFF:
                    raise ConnectionError("SOCKS5 relay rejected auth")
                if rep[1] == 2:
                    u = relay.username.encode("utf-8")
                    pw = relay.password.encode("utf-8")
                    w.write(bytes([1, len(u)]) + u + bytes([len(pw)]) + pw)
                    await w.drain()
                    auth_rep = await asyncio.wait_for(r.readexactly(2), timeout=2.5)
                    if auth_rep[1] != 0:
                        raise ConnectionError("SOCKS5 relay auth failed")

                host_b = target_host.encode("utf-8")
                req = (
                    b"\x05\x01\x00\x03"
                    + bytes([len(host_b)])
                    + host_b
                    + struct.pack("!H", target_port)
                )
                w.write(req)
                await w.drain()
                head = await asyncio.wait_for(r.readexactly(4), timeout=3.0)
                if head[1] != 0:
                    raise ConnectionError(f"SOCKS5 relay connect error {head[1]}")
                atyp = head[3]
                if atyp == 1:
                    await r.readexactly(6)
                elif atyp == 3:
                    ln = (await r.readexactly(1))[0]
                    await r.readexactly(ln + 2)
                elif atyp == 4:
                    await r.readexactly(18)
            else:
                auth_hdr = ""
                if relay.username:
                    tok = base64.b64encode(
                        f"{relay.username}:{relay.password}".encode("utf-8")
                    ).decode("ascii")
                    auth_hdr = f"Proxy-Authorization: Basic {tok}\r\n"
                req = (
                    f"CONNECT {target_host}:{target_port} HTTP/1.1\r\n"
                    f"Host: {target_host}:{target_port}\r\n"
                    f"{auth_hdr}"
                    "Proxy-Connection: keep-alive\r\n\r\n"
                ).encode("ascii")
                w.write(req)
                await w.drain()
                resp = b""
                while b"\r\n\r\n" not in resp and len(resp) < 4096:
                    chunk = await asyncio.wait_for(r.read(1024), timeout=3.0)
                    if not chunk:
                        break
                    resp += chunk
                first = resp.split(b"\r\n", 1)[0]
                if b" 200" not in first:
                    raise ConnectionError(f"HTTP relay rejected CONNECT: {first!r}")
            return r, w, f"{relay.country_code}:{relay.host}"
        except Exception:
            w.close()
            raise

    async def _connect_via_hedged_relays(
        self, host: str, port: int
    ) -> Tuple[asyncio.StreamReader, asyncio.StreamWriter, str]:
        """Hedged Parallel Relay Racing: races fastest relay + staggered backup (300ms) for instant failover."""
        relays = self._upstream_relays
        total = len(relays)
        if total == 1:
            return await self._open_via_relay(relays[0], host, port)

        # Pick top 3 relays ordered by active index and lowest failures
        ordered = [relays[(self._active_relay_idx + i) % total] for i in range(min(3, total))]

        async def attempt(idx_in_ordered: int, relay: CountryRelay, delay_s: float):
            if delay_s > 0:
                await asyncio.sleep(delay_s)
            t0 = time.perf_counter()
            res = await self._open_via_relay(relay, host, port)
            rtt = round((time.perf_counter() - t0) * 1000.0, 1)
            relay.ping_ms = rtt if relay.ping_ms is None else round(relay.ping_ms * 0.6 + rtt * 0.4, 1)
            relay.failures = 0
            return idx_in_ordered, relay, res

        # Stagger backup attempts by 300ms and 650ms so healthy primary wins without extra load,
        # while stalled primary is immediately overtaken!
        delays = [0.0, 0.30, 0.65]
        tasks = [
            asyncio.create_task(attempt(i, r, delays[i]))
            for i, r in enumerate(ordered)
        ]

        winner = None
        last_err: Optional[Exception] = None
        try:
            pending = set(tasks)
            while pending:
                done, pending = await asyncio.wait(
                    pending, timeout=4.0, return_when=asyncio.FIRST_COMPLETED
                )
                if not done:
                    break
                for t in done:
                    if t.cancelled():
                        continue
                    exc = t.exception()
                    if exc is None:
                        winner = t.result()
                        break
                    last_err = exc
                if winner is not None:
                    break
        finally:
            for t in tasks:
                if not t.done():
                    t.cancel()
                elif not t.cancelled() and t.exception() is None:
                    res_tuple = t.result()
                    if winner is None or res_tuple is not winner:
                        try:
                            res_tuple[2][1].close()
                        except Exception:
                            pass
            await asyncio.gather(*tasks, return_exceptions=True)

        if winner is None:
            # Rotate away from failing primary
            ordered[0].failures += 1
            self._active_relay_idx = (self._active_relay_idx + 1) % total
            raise ConnectionError(f"Máy chủ quốc gia tạm quá tải: {last_err}")

        _, win_relay, conn_tuple = winner
        # Promote winning fastest relay to primary!
        try:
            self._active_relay_idx = relays.index(win_relay)
        except ValueError:
            pass
        return conn_tuple

    async def _connect_upstream(
        self, host: str, port: int
    ) -> Tuple[asyncio.StreamReader, asyncio.StreamWriter, str]:
        """Connect either via Hedged Country Relay Racing or Direct Multi-IP Racing."""
        if self._upstream_relays:
            return await self._connect_via_hedged_relays(host, port)

        best_ip = self.doh.get_best_ip(host)
        if best_ip:
            try:
                r, w = await asyncio.wait_for(asyncio.open_connection(best_ip, port), timeout=5.0)
                _tune_socket(w.get_extra_info("socket"))
                return r, w, best_ip
            except Exception:
                pass

        ips = await self.doh.resolve_async(host)
        if not ips:
            r, w = await asyncio.wait_for(asyncio.open_connection(host, port), timeout=8.0)
            _tune_socket(w.get_extra_info("socket"))
            return r, w, host

        if len(ips) == 1:
            ip = ips[0]
            r, w = await asyncio.wait_for(asyncio.open_connection(ip, port), timeout=8.0)
            _tune_socket(w.get_extra_info("socket"))
            self.doh.remember_best_ip(host, ip)
            return r, w, ip

        # Race top 3 IPs in parallel (Happy Eyeballs) to pick the lowest-latency edge
        candidates = ips[:3]

        async def try_ip(ip: str):
            r, w = await asyncio.open_connection(ip, port)
            return r, w, ip

        tasks = [asyncio.create_task(try_ip(ip)) for ip in candidates]
        winner = None
        try:
            pending = set(tasks)
            while pending:
                done, pending = await asyncio.wait(
                    pending, timeout=6.0, return_when=asyncio.FIRST_COMPLETED
                )
                if not done:
                    break
                for t in done:
                    if not t.cancelled() and t.exception() is None:
                        winner = t.result()
                        break
                if winner is not None:
                    break
        finally:
            for t in tasks:
                if not t.done():
                    t.cancel()
                elif t.exception() is None:
                    res = t.result()
                    if winner is None or res is not winner:
                        res[1].close()

        if winner is None:
            raise TimeoutError(f"Không thể kết nối tới {host}:{port}")

        r, w, win_ip = winner
        _tune_socket(w.get_extra_info("socket"))
        self.doh.remember_best_ip(host, win_ip)
        return r, w, win_ip

    async def _relay_bidirectional(
        self,
        client_reader: asyncio.StreamReader,
        client_writer: asyncio.StreamWriter,
        remote_reader: asyncio.StreamReader,
        remote_writer: asyncio.StreamWriter,
        host: str,
        apply_dpi_bypass: bool,
    ) -> None:
        async def client_to_remote() -> None:
            first_packet = True
            while True:
                data = await client_reader.read(RELAY_CHUNK_SIZE)
                if not data:
                    break
                self.stats.bytes_up += len(data)
                if first_packet and apply_dpi_bypass:
                    first_packet = False
                    records = build_tls_fragmented_records(
                        data, host=host, split_pos=self.config.dpi_chunk_size
                    )
                    if records:
                        self.stats.bypassed_connections += 1
                        for rec in records:
                            remote_writer.write(rec)
                            await remote_writer.drain()
                        continue
                first_packet = False
                remote_writer.write(data)
                await remote_writer.drain()

        async def remote_to_client() -> None:
            while True:
                data = await remote_reader.read(RELAY_CHUNK_SIZE)
                if not data:
                    break
                self.stats.bytes_down += len(data)
                client_writer.write(data)
                await client_writer.drain()

        t1 = asyncio.create_task(client_to_remote())
        t2 = asyncio.create_task(remote_to_client())
        done, pending = await asyncio.wait({t1, t2}, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        await asyncio.gather(*done, *pending, return_exceptions=True)

    async def _handle_http(
        self,
        first_byte: bytes,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        rest_line = await asyncio.wait_for(reader.readline(), timeout=10.0)
        request_line = (first_byte + rest_line).decode("latin1", errors="ignore").strip()
        parts = request_line.split(" ")
        if len(parts) < 3:
            return
        method, target, version = parts[0].upper(), parts[1], parts[2]

        headers: List[bytes] = []
        host_header = ""
        while True:
            line = await asyncio.wait_for(reader.readline(), timeout=10.0)
            if not line or line in (b"\r\n", b"\n"):
                break
            headers.append(line)
            if line.lower().startswith(b"host:"):
                host_header = line.split(b":", 1)[1].decode("latin1", errors="ignore").strip()

        if method == "CONNECT":
            if ":" in target:
                host, port_s = target.rsplit(":", 1)
                port = int(port_s)
            else:
                host, port = target, 443

            bypass = self.should_dpi_bypass(host)
            try:
                r_reader, r_writer, resolved_ip = await self._connect_upstream(host, port)
            except Exception as exc:
                writer.write(b"HTTP/1.1 502 Bad Gateway\r\nConnection: close\r\n\r\n")
                await writer.drain()
                self._log(f"Không thể kết nối {host}:{port} ({exc})", "WARN")
                return

            writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            await writer.drain()
            if bypass:
                self._log(f"[FAST BYPASS] {host} -> {resolved_ip} (2-Rec SNI Split)", "BYPASS")
            try:
                await self._relay_bidirectional(reader, writer, r_reader, r_writer, host, bypass)
            finally:
                r_writer.close()
        else:
            path = target
            host = host_header
            port = 80
            if target.startswith("http://"):
                no_scheme = target[7:]
                slash_idx = no_scheme.find("/")
                if slash_idx == -1:
                    host = no_scheme
                    path = "/"
                else:
                    host = no_scheme[:slash_idx]
                    path = no_scheme[slash_idx:]
            if ":" in host:
                host, port_s = host.rsplit(":", 1)
                port = int(port_s)
            if not host:
                return

            try:
                r_reader, r_writer, _ = await self._connect_upstream(host, port)
            except Exception:
                writer.write(b"HTTP/1.1 502 Bad Gateway\r\nConnection: close\r\n\r\n")
                await writer.drain()
                return

            try:
                fwd = f"{method} {path} {version}\r\n".encode("latin1")
                for h in headers:
                    if not h.lower().startswith(b"proxy-"):
                        fwd += h
                fwd += b"\r\n"
                r_writer.write(fwd)
                await r_writer.drain()
                await self._relay_bidirectional(reader, writer, r_reader, r_writer, host, False)
            finally:
                r_writer.close()

    async def _handle_socks5(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        nmethods = (await asyncio.wait_for(reader.readexactly(1), timeout=10.0))[0]
        await asyncio.wait_for(reader.readexactly(nmethods), timeout=10.0)
        writer.write(b"\x05\x00")
        await writer.drain()

        header = await asyncio.wait_for(reader.readexactly(4), timeout=10.0)
        ver, cmd, _, atyp = header
        if ver != 5 or cmd != 1:
            writer.write(b"\x05\x07\x00\x01\x00\x00\x00\x00\x00\x00")
            await writer.drain()
            return

        if atyp == 1:
            host = socket.inet_ntoa(await reader.readexactly(4))
        elif atyp == 3:
            dlen = (await reader.readexactly(1))[0]
            host = (await reader.readexactly(dlen)).decode("utf-8", errors="ignore")
        elif atyp == 4:
            host = socket.inet_ntop(socket.AF_INET6, await reader.readexactly(16))
        else:
            return

        port = struct.unpack("!H", await reader.readexactly(2))[0]
        bypass = self.should_dpi_bypass(host)

        try:
            r_reader, r_writer, resolved_ip = await self._connect_upstream(host, port)
        except Exception:
            writer.write(b"\x05\x05\x00\x01\x00\x00\x00\x00\x00\x00")
            await writer.drain()
            return

        writer.write(b"\x05\x00\x00\x01\x00\x00\x00\x00\x00\x00")
        await writer.drain()
        if bypass:
            self._log(f"[SOCKS5 FAST] {host} -> {resolved_ip}", "BYPASS")
        try:
            await self._relay_bidirectional(reader, writer, r_reader, r_writer, host, bypass)
        finally:
            r_writer.close()
