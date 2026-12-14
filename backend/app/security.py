import ipaddress
import socket
from urllib.parse import urlparse


class UnsafeURL(ValueError):
    """Raised when a submitted URL could reach a non-public network destination."""


def validate_public_url(url: str) -> str:
    if not isinstance(url, str) or len(url) > 4096:
        raise UnsafeURL("URL is missing or too long.")

    parsed = urlparse(url)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        raise UnsafeURL("Only absolute HTTP(S) URLs are supported.")
    if parsed.username or parsed.password:
        raise UnsafeURL("URLs containing embedded credentials are not allowed.")

    host = parsed.hostname.rstrip(".").lower()
    if (
        host in {"localhost", "localhost.localdomain"}
        or host.endswith((".localhost", ".local", ".internal", ".test", ".invalid"))
    ):
        raise UnsafeURL("Local or reserved hostnames are not allowed.")

    try:
        port = parsed.port or (443 if parsed.scheme.lower() == "https" else 80)
    except ValueError as exc:
        raise UnsafeURL("URL contains an invalid port.") from exc

    try:
        literal = ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        try:
            records = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except (socket.gaierror, UnicodeError) as exc:
            raise UnsafeURL("The hostname could not be resolved.") from exc
        addresses = [record[4][0].split("%", 1)[0] for record in records]
    else:
        addresses = [str(literal)]

    if not addresses:
        raise UnsafeURL("The hostname did not resolve to an address.")

    for address in addresses:
        try:
            ip = ipaddress.ip_address(address)
        except ValueError as exc:
            raise UnsafeURL("The hostname resolved to an invalid address.") from exc
        if not ip.is_global:
            raise UnsafeURL("Private, loopback, link-local and reserved network destinations are not allowed.")

    return url
