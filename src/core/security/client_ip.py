import ipaddress
from functools import lru_cache

from starlette.requests import Request

from ..config.config import config

IpNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network


def normalize_ip(value: str | None) -> str | None:
    if not value:
        return None
    try:
        ip = ipaddress.ip_address(value.strip())
    except ValueError:
        return None
    mapped = getattr(ip, "ipv4_mapped", None)
    return str(mapped or ip)


def parse_networks(items: set[str] | list[str] | tuple[str, ...]) -> tuple[IpNetwork, ...]:
    """IPs sueltas o rangos CIDR. Las entradas invalidas se ignoran."""
    networks: list[IpNetwork] = []
    for item in items:
        try:
            networks.append(ipaddress.ip_network(item.strip(), strict=False))
        except ValueError:
            continue
    return tuple(networks)


@lru_cache(maxsize=1)
def _trusted_networks(items: frozenset[str]) -> tuple[IpNetwork, ...]:
    return parse_networks(items)


def is_trusted(ip: str | None, networks: tuple[IpNetwork, ...] | None = None) -> bool:
    if ip is None:
        return False
    nets = networks if networks is not None else _trusted_networks(frozenset(config.trusted_proxies))
    addr = ipaddress.ip_address(ip)
    return any(addr.version == net.version and addr in net for net in nets)


def ip_from_address_header(value: str | None) -> str | None:
    """Acepta "ip", "ip:puerto", "[ipv6]:puerto" o "ipv6:puerto" (formato de CloudFront-Viewer-Address)."""
    if not value:
        return None
    value = value.strip()
    direct = normalize_ip(value)
    if direct is not None:
        return direct
    if value.startswith("["):
        return normalize_ip(value[1:value.find("]")]) if "]" in value else None
    host, sep, port = value.rpartition(":")
    return normalize_ip(host) if sep and port.isdigit() else None


def client_ip(request: Request, networks: tuple[IpNetwork, ...] | None = None, header: str | None = None) -> str | None:
    """IP real del cliente. Solo se confia en encabezados si la conexion viene de un proxy de confianza:
    1) CLIENT_IP_HEADER (si esta configurado), 2) X-Forwarded-For recorrido de derecha a izquierda
    saltando los proxies de confianza; la primera IP que no es de confianza es el cliente."""
    raw = request.client.host if request.client else None
    peer = normalize_ip(raw)
    if peer is None or not is_trusted(peer, networks):
        return peer or raw

    header_name = config.client_ip_header if header is None else header
    if header_name:
        candidate = ip_from_address_header(request.headers.get(header_name))
        if candidate is not None:
            return candidate

    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        hops = [normalize_ip(part) for part in forwarded.split(",")]
        for hop in reversed(hops):
            if hop is None:
                break
            if not is_trusted(hop, networks):
                return hop
        valid = [hop for hop in hops if hop is not None]
        if valid and all(is_trusted(hop, networks) for hop in valid):
            return valid[0]
    return peer
