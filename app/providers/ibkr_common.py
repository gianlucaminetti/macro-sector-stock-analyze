from concurrent.futures import ThreadPoolExecutor
import importlib.util
import socket
from typing import Any

IBKR_STANDARD_PORTS: tuple[int, ...] = (4001, 4002, 7496, 7497)

IBKR_PORT_INFO: dict[int, dict[str, str]] = {
    4001: {"client_type": "IB Gateway", "account_mode": "live", "label": "IB Gateway Live"},
    4002: {"client_type": "IB Gateway", "account_mode": "paper", "label": "IB Gateway Paper/Demo"},
    7496: {"client_type": "TWS", "account_mode": "live", "label": "TWS Live"},
    7497: {"client_type": "TWS", "account_mode": "paper", "label": "TWS Paper/Demo"},
}


def ibapi_installed() -> bool:
    return importlib.util.find_spec("ibapi") is not None


def market_data_label(value: int) -> str:
    return {1: "live", 2: "frozen", 3: "delayed", 4: "delayed-frozen"}.get(value, "unknown")


def ibkr_port_info(port: int) -> dict[str, str]:
    info = IBKR_PORT_INFO.get(int(port))
    if info:
        return dict(info)
    return {"client_type": "Custom", "account_mode": "custom", "label": f"Porta {port}"}


def candidate_ibkr_ports(configured_port: int, auto_detect: bool = True) -> list[int]:
    ports = [int(configured_port)]
    if auto_detect:
        for port in IBKR_STANDARD_PORTS:
            if port not in ports:
                ports.append(port)
    return ports


def is_tcp_port_open(host: str, port: int, timeout: float = 0.35) -> bool:
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def probe_ibkr_connection(
    host: str,
    configured_port: int,
    auto_detect: bool = True,
    timeout: float = 0.35,
) -> dict[str, Any]:
    candidates = candidate_ibkr_ports(configured_port, auto_detect=auto_detect)
    if len(candidates) == 1:
        open_map = {candidates[0]: is_tcp_port_open(host, candidates[0], timeout=timeout)}
    else:
        with ThreadPoolExecutor(max_workers=len(candidates), thread_name_prefix="ibkr-probe") as pool:
            futures = {port: pool.submit(is_tcp_port_open, host, port, timeout) for port in candidates}
            open_map = {port: future.result() for port, future in futures.items()}

    active_port = next((port for port in candidates if open_map.get(port)), None)
    info = ibkr_port_info(active_port) if active_port is not None else None
    return {
        "connected": active_port is not None,
        "host": host,
        "configured_port": int(configured_port),
        "active_port": active_port,
        "auto_detect_port": bool(auto_detect),
        "candidate_ports": candidates,
        "client_type": info["client_type"] if info else None,
        "account_mode": info["account_mode"] if info else None,
        "port_label": info["label"] if info else None,
    }


def resolve_ibkr_port(
    host: str,
    configured_port: int,
    auto_detect: bool = True,
    timeout: float = 0.35,
) -> int:
    if not auto_detect:
        return int(configured_port)
    probe = probe_ibkr_connection(host, configured_port, auto_detect=True, timeout=timeout)
    if probe["active_port"] is not None:
        return int(probe["active_port"])
    return int(configured_port)
