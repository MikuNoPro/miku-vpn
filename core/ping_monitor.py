"""Real-time Gaming Ping Monitor (<75ms guard), Node Benchmarking, and Steam Store Verifier."""

from __future__ import annotations

import socket
import ssl
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple, Any

from core.config import DEFAULT_GAMING_NODES, TARGET_PING_MS
from core.doh import DoHResolver


@dataclass
class NodePingResult:
    node_id: str
    name: str
    region: str
    ping_ms: Optional[float]
    jitter_ms: Optional[float]
    loss_pct: float
    under_target: bool
    note: str


@dataclass
class SteamCheckResult:
    store_ok: bool
    store_ms: Optional[float]
    store_status: str
    community_ok: bool
    community_ms: Optional[float]
    community_status: str


def tcp_ping_once(host: str, port: int = 443, timeout: float = 2.0) -> Optional[float]:
    """Measure TCP handshake RTT in milliseconds."""
    t0 = time.perf_counter()
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        sock.connect((host, port))
        return round((time.perf_counter() - t0) * 1000.0, 1)
    except Exception:
        return None
    finally:
        try:
            sock.close()
        except Exception:
            pass


def measure_node(
    node: Dict[str, Any],
    doh: DoHResolver,
    samples: int = 3,
    target_ms: int = TARGET_PING_MS,
) -> NodePingResult:
    """Measure average ping, jitter, and packet loss for a gaming node."""
    probe_host = node.get("tcp_probe_host") or node["host"]
    probe_port = int(node.get("tcp_probe_port") or node.get("port", 443))

    # Resolve hostname via DoH if not IP
    target_ip = probe_host
    if not DoHResolver.is_ip_address(probe_host):
        ips = doh.resolve_sync(probe_host, timeout=2.5)
        if ips:
            target_ip = ips[0]
        elif node.get("fallback_ip"):
            target_ip = node["fallback_ip"]

    rtts: List[float] = []
    for _ in range(samples):
        ms = tcp_ping_once(target_ip, probe_port, timeout=1.8)
        if ms is not None:
            rtts.append(ms)
        elif node.get("fallback_ip") and target_ip != node["fallback_ip"]:
            ms2 = tcp_ping_once(node["fallback_ip"], probe_port, timeout=1.8)
            if ms2 is not None:
                target_ip = node["fallback_ip"]
                rtts.append(ms2)
        time.sleep(0.05)

    loss_pct = round(((samples - len(rtts)) / samples) * 100.0, 0)
    if not rtts:
        return NodePingResult(
            node_id=node["id"],
            name=node["name"],
            region=node["region"],
            ping_ms=None,
            jitter_ms=None,
            loss_pct=100.0,
            under_target=False,
            note=node.get("note", ""),
        )

    avg_ms = round(sum(rtts) / len(rtts), 1)
    jitter_ms = round(statistics.pstdev(rtts), 1) if len(rtts) > 1 else 0.0
    return NodePingResult(
        node_id=node["id"],
        name=node["name"],
        region=node["region"],
        ping_ms=avg_ms,
        jitter_ms=jitter_ms,
        loss_pct=loss_pct,
        under_target=avg_ms < target_ms,
        note=node.get("note", ""),
    )


def benchmark_all_nodes(
    doh: DoHResolver,
    nodes: Optional[List[Dict[str, Any]]] = None,
    samples: int = 3,
    target_ms: int = TARGET_PING_MS,
) -> List[NodePingResult]:
    """Benchmark all configured SEA/VN gaming nodes in parallel."""
    target_nodes = nodes or DEFAULT_GAMING_NODES
    with ThreadPoolExecutor(max_workers=len(target_nodes)) as pool:
        futures = [pool.submit(measure_node, n, doh, samples, target_ms) for n in target_nodes]
        results = [f.result() for f in futures]
    # Sort by ping ascending (None at the end)
    results.sort(key=lambda r: (r.ping_ms is None, r.ping_ms if r.ping_ms is not None else 9999.0))
    return results


def pick_fastest_under_target(
    results: List[NodePingResult], target_ms: int = TARGET_PING_MS
) -> Optional[NodePingResult]:
    """Return the lowest-ping node strictly under target_ms (or lowest available)."""
    valid = [r for r in results if r.ping_ms is not None]
    if not valid:
        return None
    under = [r for r in valid if r.ping_ms < target_ms]
    return under[0] if under else valid[0]


def test_https_via_proxy(
    domain: str,
    proxy_host: str,
    proxy_port: int,
    use_proxy: bool = True,
    timeout: float = 5.0,
) -> Tuple[bool, Optional[float], str]:
    """Test real HTTPS connectivity to a Steam domain (via local DPI proxy or direct)."""
    t0 = time.perf_counter()
    ctx = ssl.create_default_context()
    try:
        if use_proxy:
            sock = socket.create_connection((proxy_host, proxy_port), timeout=timeout)
            connect_req = (
                f"CONNECT {domain}:443 HTTP/1.1\r\n"
                f"Host: {domain}:443\r\n"
                "Proxy-Connection: keep-alive\r\n\r\n"
            ).encode("ascii")
            sock.sendall(connect_req)
            resp = b""
            while b"\r\n\r\n" not in resp:
                chunk = sock.recv(1024)
                if not chunk:
                    break
                resp += chunk
            if b"200" not in resp.split(b"\r\n", 1)[0]:
                sock.close()
                return False, None, "Proxy từ chối kết nối"
        else:
            sock = socket.create_connection((domain, 443), timeout=timeout)

        with ctx.wrap_socket(sock, server_hostname=domain) as ssock:
            http_req = (
                f"HEAD / HTTP/1.1\r\n"
                f"Host: {domain}\r\n"
                "User-Agent: Mozilla/5.0 (Windows NT 10.0; Win64; x64)\r\n"
                "Connection: close\r\n\r\n"
            ).encode("ascii")
            ssock.sendall(http_req)
            first_line = ssock.recv(512).split(b"\r\n", 1)[0].decode("latin1", errors="ignore")
            ms = round((time.perf_counter() - t0) * 1000.0, 1)
            if first_line.startswith("HTTP/"):
                return True, ms, f"OK ({first_line.split(' ', 1)[-1].strip()})"
            return False, ms, "Phản hồi không hợp lệ"
    except Exception as exc:
        return False, None, f"Bị chặn / Lỗi ({type(exc).__name__})"


def verify_steam_access(
    proxy_host: str, proxy_port: int, use_proxy: bool = True
) -> SteamCheckResult:
    """Verify both Steam Store and Steam Community access in parallel."""
    with ThreadPoolExecutor(max_workers=2) as pool:
        f_store = pool.submit(
            test_https_via_proxy, "store.steampowered.com", proxy_host, proxy_port, use_proxy
        )
        f_comm = pool.submit(
            test_https_via_proxy, "steamcommunity.com", proxy_host, proxy_port, use_proxy
        )
        s_ok, s_ms, s_msg = f_store.result()
        c_ok, c_ms, c_msg = f_comm.result()
    return SteamCheckResult(
        store_ok=s_ok,
        store_ms=s_ms,
        store_status=s_msg,
        community_ok=c_ok,
        community_ms=c_ms,
        community_status=c_msg,
    )
