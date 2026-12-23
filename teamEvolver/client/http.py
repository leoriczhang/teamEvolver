"""TLS-only remote API transport. Credentials never go to redirected origins."""

import json
import ssl
from http.cookiejar import CookieJar
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPCookieProcessor, HTTPRedirectHandler, HTTPSHandler, ProxyHandler, Request, build_opener

from .local import ClientError, normalized_url


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class ApiError(ClientError):
    def __init__(self, status, data):
        self.status = status
        detail = data.get("detail") if isinstance(data, dict) else None
        # Don't echo arbitrary text, URLs, submitted material or tracebacks from an HTTP intermediary.
        code = detail if isinstance(detail, str) and detail.isidentifier() and detail.isupper() else None
        self.code = code or ("TE_UNREACHABLE" if status == 0 else f"HTTP_{status}")
        super().__init__(self.code if not status else f"TE request failed ({status}): {self.code}")


class API:
    def __init__(self, url, tenant, *, token="", cookies=None, certificate=None):
        self.url, self.tenant, self.token = normalized_url(url), tenant, token
        self.cookies = CookieJar() if cookies is None else cookies
        handlers = [NoRedirect(), HTTPCookieProcessor(self.cookies)]
        if certificate:
            if urlsplit(url).scheme != "https":
                raise ClientError("The TE profile certificate requires HTTPS")
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            context.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN  # a pinned leaf or intermediate is an explicit anchor
            try:
                context.load_verify_locations(cadata=certificate)
            except (ValueError, ssl.SSLError) as exc:
                raise ClientError("Invalid TE certificate in the connection profile") from exc
            handlers.append(HTTPSHandler(context=context))
        if certificate or urlsplit(url).hostname in {"localhost", "127.0.0.1", "::1"}:
            handlers.append(ProxyHandler({}))
        self.opener = build_opener(*handlers)

    def request(self, method, path, *, body=None, query=None, headers=None):
        if not path.startswith("/") or path.startswith("//") or "\\" in path or "?" in path or "#" in path:
            raise ClientError("Invalid TE API path")
        request_headers = {"Accept": "application/json", "X-Tenant-Id": self.tenant, **(headers or {})}
        if self.token:
            request_headers["Authorization"] = f"Bearer {self.token}"
        data = json.dumps(body, ensure_ascii=False, allow_nan=False).encode() if body is not None else None
        if data is not None:
            request_headers["Content-Type"] = "application/json"
        url = self.url + path + (("?" + urlencode(query, doseq=True)) if query else "")
        req = Request(url, data=data, method=method, headers=request_headers)
        try:
            with self.opener.open(req, timeout=12) as result:
                return result.status, result.headers, _json(result.read(128 * 1024 * 1024 + 1))
        except HTTPError as exc:
            if exc.code == 304:
                return 304, exc.headers, None
            try:
                data = _json(exc.read(4096))
            except ClientError:
                data = None
            finally:
                exc.close()
            raise ApiError(exc.code, data) from None
        except (URLError, TimeoutError, OSError) as exc:
            raise ApiError(0, None) from exc


def _json(raw):
    if len(raw) > 128 * 1024 * 1024:
        raise ClientError("TE response exceeds the client limit")
    try:
        return json.loads(raw) if raw else None
    except (UnicodeError, ValueError) as exc:
        raise ClientError("TE did not return JSON; check the configured API URL") from exc


class ProbeError(ApiError):
    def __init__(self, code, message):
        ClientError.__init__(self, message)
        self.code = code
        self.status = 0


def require_ready(url, tenant, certificate=None):
    """A credential-free check before requesting a human sign-in."""
    try:
        _, _, status = API(url, tenant, certificate=certificate).request("GET", "/readyz")
    except ApiError as exc:
        cause = exc.__cause__
        if isinstance(cause, URLError):
            cause = cause.reason
        if isinstance(cause, ssl.SSLCertVerificationError):
            if cause.verify_code in {62, 64}:
                raise ProbeError("TLS_NAME_MISMATCH", "Use a host name or IP on the TE certificate") from exc
            raise ProbeError("TLS_CERTIFICATE", "Verify the TE certificate and URL. For private TLS, supply the public "
                             "certificate or CA PEM from your TE operator with --certificate") from exc
        if isinstance(cause, ssl.SSLError):
            raise ProbeError("TLS_HANDSHAKE", "TLS handshake failed; check the exact HTTPS port and URL") from exc
        if exc.status:
            raise ProbeError("TE_HEALTH_HTTP",
                             f"Readiness returned HTTP {exc.status}; check the TE base URL and proxy") from exc
        raise ProbeError("TE_UNREACHABLE",
                         "Cannot reach TE from this machine; check the host, port and network") from exc
    except ClientError as exc:
        raise ProbeError("INVALID_TE_RESPONSE", "The endpoint did not return a TE API readiness response") from exc
    # Both the API-only and all-in-one TE processes serve Agent endpoints.
    if not isinstance(status, dict) or status.get("ready") is not True or status.get("role") not in ("api", "all"):
        raise ProbeError("TE_NOT_READY", "This endpoint is not a ready TE API")
