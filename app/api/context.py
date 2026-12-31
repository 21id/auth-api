"""Who is asking: client IP behind trusted proxies, device label and coarse location."""

from ipaddress import IPv4Address, IPv4Network, IPv6Address, IPv6Network, ip_address

from fastapi import Request

from app.api.ua import device_hint
from app.api.web import settings_of
from app.domain.attempt import RequestContext

Networks = tuple[IPv4Network | IPv6Network, ...]


def _parse(value: str) -> IPv4Address | IPv6Address | None:
    try:
        address = ip_address(value)
    except ValueError:
        return None
    return getattr(address, "ipv4_mapped", None) or address


def _trusted(address: IPv4Address | IPv6Address, networks: Networks) -> bool:
    return any(address in network for network in networks)


def client_ip(request: Request) -> str:
    """Return the address every limit and audit entry uses.

    `X-Forwarded-For` is read only when the peer is a configured proxy, from the right,
    and stops at the first hop that is not one: anything further left is client-supplied.
    """
    peer = request.client.host if request.client else ""
    address = _parse(peer)
    networks = settings_of(request).trusted_proxy_networks
    if address is None or not _trusted(address, networks):
        return str(address or peer)
    for hop in reversed(",".join(request.headers.getlist("x-forwarded-for")).split(",")):
        forwarded = _parse(hop.strip())
        if forwarded is None:
            break
        address = forwarded
        if not _trusted(address, networks):
            break
    return str(address)


def request_context(request: Request) -> RequestContext:
    ip = client_ip(request)
    city, country = request.app.state.geoip.locate(ip)
    return RequestContext(ip, device_hint(request.headers.get("user-agent")), city, country)
