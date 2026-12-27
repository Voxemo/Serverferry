"""Which servers may be contacted. Names are resolved once and the checked IP is what we connect to."""

import asyncio
import ipaddress
import socket
from collections.abc import Collection
from fnmatch import fnmatchcase

from app.config import settings
from app.errors import AppError
from app.schemas import ErrorCode

IP = ipaddress.IPv4Address | ipaddress.IPv6Address


def _parse(allowed: str) -> tuple[list[ipaddress.IPv4Network | ipaddress.IPv6Network], list[str]]:
    networks, names = [], []
    for entry in filter(None, (part.strip().lower() for part in allowed.split(","))):
        try:
            networks.append(ipaddress.ip_network(entry, strict=False))
        except ValueError:
            names.append(entry.rstrip("."))
    return networks, names


def _unmapped(ip: IP) -> IP:
    return (ip.ipv4_mapped or ip) if isinstance(ip, ipaddress.IPv6Address) else ip


def _is_special(ip: IP) -> bool:
    ip = _unmapped(ip)
    return ip.is_loopback or ip.is_link_local or ip.is_unspecified or ip.is_multicast


def is_allowed(host: str, ip: IP, allowed: str | None = None) -> bool:
    networks, names = _parse(settings.allowed_hosts if allowed is None else allowed)
    ip, special = _unmapped(ip), _is_special(ip)
    host = host.lower().rstrip(".")
    for network in networks:
        # A broad range such as 0.0.0.0/0 does not count as listing loopback explicitly.
        explicit = network.is_loopback or network.is_link_local or network.num_addresses == 1
        if ip.version == network.version and ip in network and (explicit or not special):
            return True
    return host in names or (not special and any(fnmatchcase(host, name) for name in names))


def canonical(host: str) -> str:
    """One spelling per address: locks, limits, host keys and an admin's block all go by it. In particular
    ::ffff:10.0.0.5 is the same machine as 10.0.0.5. Names are returned unchanged."""
    try:
        return str(_unmapped(ipaddress.ip_address(host.split("%")[0])))
    except ValueError:
        return host


async def lookup(host: str, port: int) -> list[str]:
    """Addresses of a name, in canonical spelling. Raises host_unreachable."""
    try:
        found = await asyncio.wait_for(
            asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM), 10)
    except (OSError, ValueError):  # includes TimeoutError, and ValueError for impossible names
        raise AppError(ErrorCode.host_unreachable, f"The name {host} could not be found.",
                       hint="Check the spelling, or use the IP address.") from None
    return list(dict.fromkeys(canonical(str(address[0])) for *_, address in found))


def choose(host: str, addresses: list[str], *, registered: bool = False,
           registered_addresses: Collection[str] = ()) -> str:
    """The address to connect to. What an admin registered, the name itself or one of its addresses, needs no
    ALLOWED_HOSTS entry, but this machine itself and link-local addresses always do. Raises host_not_allowed."""
    for address in addresses:
        ip = ipaddress.ip_address(address)
        if is_allowed(host, ip) or (
                (registered or address in registered_addresses) and not _is_special(ip)):
            return address
    raise AppError(ErrorCode.host_not_allowed, f"{host} is not on the list of servers this app may connect to.",
                   hint="Ask an administrator to add it in the admin panel, or to ALLOWED_HOSTS.")
