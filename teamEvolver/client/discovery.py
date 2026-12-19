"""Discover an HTTPS entrypoint without sending a login, cookie or token over HTTP."""

import hashlib
import json
import re
import socket
import ssl
from ipaddress import ip_address, ip_network
from urllib.error import HTTPError
from urllib.parse import urlsplit, urlunsplit
from urllib.request import ProxyHandler, Request, build_opener

from .http import NoRedirect, ProbeError
from .local import ClientError, normalized_url

DISCOVERY_PATH = "/api/agent-connect"
DISCOVERY_PROTOCOL = "teamevolver.agent-connect.v1"


def discovery_https(origin, *, policy=None):
    """A single same-host hint, never authority to trust a certificate or another host."""
    try:
        parsed = urlsplit(origin)
        _ = parsed.port
        if (parsed.scheme != "http" or not parsed.hostname or parsed.username is not None
                or any(c.isspace() or ord(c) < 32 or ord(c) == 127 or c in "\\?#" for c in origin)):
            raise ValueError
    except ValueError as exc:
        raise ProbeError("INVALID_URL", "Provide the TE API base URL without credentials, query or fragment") from exc
    # Redirects are disabled even for discovery, and no authentication headers are constructed.
    opener = build_opener(ProxyHandler({}), NoRedirect())
    data, redirect = None, None
    try:
        with opener.open(Request(origin.rstrip("/") + DISCOVERY_PATH, headers={"Accept": "application/json"}),
                         timeout=4) as response:
            data = json.loads(response.read(4097))
    except HTTPError as exc:
        if exc.code in {301, 302, 307, 308}:
            location = exc.headers.get("Location", "")
            if location.endswith(DISCOVERY_PATH):
                redirect = location[:-len(DISCOVERY_PATH)]
        exc.close()
    except (OSError, ValueError):
        pass
    is_te_hint = isinstance(data, dict) and data.get("protocol") == DISCOVERY_PROTOCOL
    advertised = data.get("https_url") if is_te_hint else redirect
    if not advertised:
        if is_te_hint:
            # An HTTP-only TE endpoint explicitly advertises no HTTPS upgrade.
            return normalized_url(origin.rstrip("/")), False
        # For an older reverse proxy, try only the standard HTTPS port on the exact supplied host.
        host = f"[{parsed.hostname}]" if ":" in parsed.hostname else parsed.hostname
        return urlunsplit(("https", host, parsed.path.rstrip("/"), "", "")), False
    try:
        url = normalized_url(advertised)
        target = urlsplit(url)
        if target.scheme != "https":
            raise ValueError
    except (TypeError, ValueError) as exc:
        raise ProbeError("INVALID_HTTPS_ADVERTISEMENT", "TE advertised an invalid HTTPS address") from exc
    if target.hostname != parsed.hostname:
        raise ProbeError("CONFIRM_HTTPS_HOST", f"TE advertises {url} on a different host. Confirm the address with "
                         "the TE administrator and pass it explicitly before signing in")
    if policy is not None and is_te_hint:
        policy["trust_on_first_use"] = data.get("trust_on_first_use") is True
    return url, True


def eligible_for_first_use(url, policy):
    """Only an advertised private IP, never a public endpoint, may offer first-use confirmation."""
    if not policy.get("trust_on_first_use"):
        return False
    parsed = urlsplit(url)
    if parsed.scheme != "https":
        return False
    try:
        addr = ip_address(parsed.hostname)
    except ValueError:
        return False
    return any(addr in ip_network(net) for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7"))


def normalize_fingerprint(value):
    raw = re.sub(r"[:\s]", "", value.strip().upper().removeprefix("SHA256:")).lower()
    if not re.fullmatch(r"[a-f0-9]{64}", raw):
        raise ClientError("Enter the 64-hex SHA-256 certificate fingerprint supplied by your TE administrator")
    return raw


def peer_certificate(url):
    """Read the presented leaf without HTTP requests. This does not establish trust."""
    parsed = urlsplit(normalized_url(url))
    if parsed.scheme != "https":
        raise ClientError("A server fingerprint requires HTTPS")
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    try:
        with socket.create_connection((parsed.hostname, parsed.port or 443), timeout=4) as tcp:
            with ctx.wrap_socket(tcp, server_hostname=parsed.hostname) as tls:
                der = tls.getpeercert(binary_form=True)
    except OSError as exc:
        raise ProbeError("TE_UNREACHABLE", "Cannot read the TE HTTPS certificate from this machine") from exc
    if not der:
        raise ProbeError("TLS_CERTIFICATE", "The TE HTTPS endpoint did not present a certificate")
    return hashlib.sha256(der).hexdigest(), ssl.DER_cert_to_PEM_cert(der)


def pinned_certificate(url, fingerprint):
    expected = normalize_fingerprint(fingerprint)
    actual, pem = peer_certificate(url)
    if actual != expected:
        raise ProbeError("TE_FINGERPRINT_MISMATCH", "The certificate does not match the supplied fingerprint. "
                         "Do not sign in; ask the TE administrator to confirm the endpoint")
    return pem
