"""SSRF validation guard for outbound user/admin-configured webhook URLs."""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlparse


class SSRFBlockedError(ValueError):
    """Raised when an outbound webhook target URL violates SSRF safety rules."""


_ALWAYS_BLOCKED_METADATA_HOSTS: frozenset[str] = frozenset(
    {
        "metadata.google.internal",
        "metadata.goog",
        "metadata.azure.internal",
        "instance-data",
    }
)

_ALWAYS_BLOCKED_METADATA_IPS: frozenset[str] = frozenset(
    {
        "169.254.169.254",  # AWS / GCP / Azure IMDS
        "169.254.170.2",  # AWS ECS task metadata
        "100.100.100.200",  # Alibaba Cloud metadata
        "fd00:ec2::254",  # AWS IMDSv2 IPv6
    }
)

_CGNAT_NET = ipaddress.ip_network("100.64.0.0/10")


def _check_ip_allowed(
    ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address,
    *,
    allow_private: bool,
) -> None:
    # Unwrap IPv4-mapped IPv6 addresses (e.g., ::ffff:169.254.169.254 or ::ffff:127.0.0.1)
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        ip_obj = ip_obj.ipv4_mapped

    ip_str = str(ip_obj).lower()
    if ip_str in _ALWAYS_BLOCKED_METADATA_IPS:
        raise SSRFBlockedError(
            f"Outbound webhook target IP {ip_str} is a blocked cloud metadata endpoint."
        )

    if allow_private:
        # Even when RFC1918 private targets are explicitly opted in, still block link-local/unspecified/multicast.
        if ip_obj.is_link_local or ip_obj.is_unspecified or ip_obj.is_multicast:
            raise SSRFBlockedError(
                f"Outbound webhook target IP {ip_str} is not permitted (link-local/unspecified/multicast)."
            )
        return

    if (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
        or (isinstance(ip_obj, ipaddress.IPv4Address) and ip_obj in _CGNAT_NET)
    ):
        raise SSRFBlockedError(
            f"Outbound webhook target IP {ip_str} is a private, loopback, or reserved address. "
            "Set ALLOW_PRIVATE_WEBHOOK_TARGETS=true only if running inside a trusted private VPC."
        )


def validate_outbound_webhook_url(
    url: str,
    *,
    allow_private: bool = False,
    resolve_dns: bool = True,
) -> str:
    """Validate that an outbound webhook URL is safe from SSRF before saving or dispatching."""
    cleaned = (url or "").strip()
    if not cleaned:
        raise SSRFBlockedError("Webhook target URL must not be empty.")

    parsed = urlparse(cleaned)
    scheme = (parsed.scheme or "").lower()
    if scheme not in {"http", "https"}:
        raise SSRFBlockedError(
            f"Unsupported webhook URL scheme '{scheme or 'none'}'; only http:// and https:// are allowed."
        )

    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        raise SSRFBlockedError("Webhook target URL is missing a valid hostname.")

    if host in _ALWAYS_BLOCKED_METADATA_HOSTS:
        raise SSRFBlockedError(
            f"Outbound webhook hostname '{host}' is a blocked cloud metadata endpoint."
        )

    if not allow_private and (
        host == "localhost" or host.endswith(".localhost") or host.endswith(".local")
    ):
        raise SSRFBlockedError(
            f"Outbound webhook hostname '{host}' resolves to a local/loopback host."
        )

    # Check literal IP hostname first
    try:
        literal_ip = ipaddress.ip_address(host)
    except ValueError:
        literal_ip = None

    if literal_ip is not None:
        _check_ip_allowed(literal_ip, allow_private=allow_private)
        return cleaned

    if resolve_dns:
        port = parsed.port or (443 if scheme == "https" else 80)
        try:
            infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise SSRFBlockedError(
                f"Failed to resolve outbound webhook hostname '{host}': {exc}"
            ) from exc

        for _fam, _socktype, _proto, _canon, sockaddr in infos:
            raw_ip = str(sockaddr[0]).split("%")[0]
            try:
                resolved_ip = ipaddress.ip_address(raw_ip)
            except ValueError:
                continue
            _check_ip_allowed(resolved_ip, allow_private=allow_private)

    return cleaned
