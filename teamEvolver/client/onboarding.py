"""Resolve user-supplied TE connection settings and return a read-only setup plan."""

import getpass
import re
import shlex
import ssl
import unicodedata
from urllib.parse import urlsplit

from . import discovery
from .http import ApiError, ProbeError, require_ready
from .local import ClientError, normalized_url, profile_key, project_path, read_json


class TargetError(ClientError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def is_remote_http(value):
    try:
        parsed = urlsplit(value)
        return parsed.scheme == "http" and parsed.hostname not in {None, "localhost", "127.0.0.1", "::1"}
    except ValueError:
        return False


def local_user_id(a, saved, *, allow_profile_change=False):
    requested = getattr(a, "user_id", None)
    if requested is None and saved.get("user_id"):
        return saved["user_id"]
    value = unicodedata.normalize("NFKC", requested if requested is not None else getpass.getuser()).strip()
    if requested is None:
        value = re.sub(r"\.{2,}", "-", "".join(c if c.isalnum() or c in "_-.@" else "-" for c in value))[:160]
        value = value if any(c.isalnum() for c in value) else "developer"
    if (not 1 <= len(value) <= 160 or value == "." or ".." in value
            or any(not (c.isalnum() or c in "_-.@") for c in value)):
        raise TargetError("INVALID_USER_ID", "Use a valid Agent user ID")
    if not allow_profile_change and saved.get("user_id", value) != value:
        raise TargetError("PROFILE_CONFLICT", "Use a new --profile for a different TE user ID")
    return value


def target_for(a, saved, *, policy=None, allow_profile_change=False):
    supplied = a.url or saved.get("url")
    url = None
    if supplied:
        try:
            url = normalized_url(supplied)
        except ClientError as exc:
            raise TargetError("INVALID_URL", "Use a TE base URL without credentials, query or fragment") from exc
        if is_remote_http(supplied) and policy is not None:
            # Older deployments expose an HTTPS hint on their HTTP port; an HTTP-only
            # TE endpoint advertises no HTTPS upgrade and is used directly when ready.
            url, advertised = discovery.discovery_https(supplied, policy=policy)
            if not advertised:
                try:
                    require_ready(url, "", None)
                except ApiError as probe:
                    if probe.code != "TLS_CERTIFICATE":
                        raise ProbeError("TE_HTTPS_NOT_CONFIGURED", "No reachable TE endpoint was discovered. "
                                         "Check the TE address and port, or ask the administrator for the "
                                         "HTTPS address") from probe
    tenant = a.tenant or saved.get("tenant")
    if tenant and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", tenant):
        raise TargetError("INVALID_TENANT", "Provide the TE tenant ID, not a display name")
    if getattr(a, "user_id", None) is not None:
        local_user_id(a, saved, allow_profile_change=allow_profile_change)
    if not allow_profile_change and saved and (url, tenant) != (saved["url"], saved["tenant"]):
        raise TargetError("PROFILE_CONFLICT", "Use a new --profile for a different TE instance or tenant")
    cert_path = a.certificate.expanduser().resolve() if a.certificate else None
    expected = getattr(a, "fingerprint", None)
    if expected and cert_path:
        raise TargetError("CHOOSE_TRUST_METHOD", "Supply either the certificate fingerprint or a CA file, not both")
    if expected and url:
        certificate = discovery.pinned_certificate(url, expected)
    else:
        certificate = public_certificate(cert_path) if cert_path else saved.get("certificate_pem")
    if url and certificate and urlsplit(url).scheme != "https":
        if cert_path or expected:
            raise TargetError("CERTIFICATE_REQUIRES_HTTPS", "Use --certificate with an HTTPS endpoint only")
        certificate = None
    return url, tenant, certificate, cert_path


def public_certificate(path):
    if not path.is_file():
        raise TargetError("INVALID_CERTIFICATE_FILE", "Provide a readable public TE certificate or CA PEM file")
    try:
        with path.open(encoding="ascii") as stream:
            pem = stream.read(32_769)
        if len(pem) > 32_768 or "PRIVATE KEY" in pem or "-----BEGIN CERTIFICATE-----" not in pem:
            raise ValueError
        ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT).load_verify_locations(cadata=pem)
    except (ValueError, OSError) as exc:
        raise TargetError("INVALID_CERTIFICATE_FILE",
                          "Provide a valid public TE certificate or CA PEM, not a private key") from exc
    return pem


def onboarding_plan(a, *, verify):
    from . import capture

    saved = read_json(profile_key(a.profile) / "config.json", {})
    policy = {}
    try:
        url, tenant, cert, cert_path = target_for(a, saved, policy=policy)
    except (TargetError, ProbeError) as exc:
        state = "invalid_target" if isinstance(exc, TargetError) else "target_unreachable"
        return {"state": state, "profile": a.profile, "issue_code": exc.code, "connection_issue": str(exc)}
    project = project_path(a.project) if a.project is not None else None
    plan = {"profile": a.profile, "tenant": tenant, "url": url, "capture_project": str(project) if project else None}
    missing = [key for key in ("url", "tenant") if not plan[key]]
    if missing:
        return {**plan, "state": "needs_target", "missing": missing}

    try:
        require_ready(url, tenant, cert)
    except ApiError as exc:
        if exc.code == "TLS_CERTIFICATE" and not (cert or saved):
            if discovery.eligible_for_first_use(url, policy):
                plan.update(state="needs_setup", first_use_confirmation=True)
            else:
                return {**plan, "state": "needs_fingerprint", "issue_code": exc.code,
                        "connection_issue": "Private HTTPS certificate. Ask the TE administrator for its SHA-256 "
                                            "fingerprint from a trusted channel; no certificate file is needed."}
        else:
            return {**plan, "state": "target_unreachable", "issue_code": exc.code, "connection_issue": str(exc)}
    else:
        plan["endpoint_ready"] = True
    credential = read_json(profile_key(a.profile) / "credential.json", {}) if saved else {}
    if saved and credential.get("token", "").startswith(("tevt_", "tevc_")):
        try:
            verify(a.profile, {**saved, "certificate_pem": cert})
        except ApiError as exc:
            if exc.status != 401:
                return {**plan, "state": "connection_issue", "issue_code": exc.code, "connection_issue": str(exc)}
        except ClientError:
            pass  # No local credential; setup can save the tenant Key.
        else:
            plan.update(state="connected", user_id=saved["user_id"])
            if not project and cert == saved.get("certificate_pem"):
                return plan
    plan.setdefault("state", "needs_setup")
    setup_url = a.url if plan.get("first_use_confirmation") else url
    args = ["setup", "--url", setup_url, "--tenant", tenant]
    if getattr(a, "user_id", None) is not None:
        args += ["--user-id", local_user_id(a, saved)]
    if cert_path:
        args += ["--certificate", str(cert_path)]
    if getattr(a, "fingerprint", None):
        args += ["--fingerprint", discovery.normalize_fingerprint(a.fingerprint)]
    if project is not None:
        args += ["--runtime", a.runtime, "--project", str(project)]
    plan["setup_command"] = shlex.join(capture.client_argv(a.profile, *args))
    return plan
