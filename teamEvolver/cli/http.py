"""Short authenticated API requests shared by operational commands."""
import json
import os

import click
import httpx

from ..bootstrap import load_bootstrap


def api_base_url(config, override=""):
    if override:
        return override
    if str(getattr(config, "api_tls_cert_file", "") or "").strip():
        advertised = os.environ.get("TEAMEVOLVER_AGENT_HTTPS_URL", "").strip().rstrip("/")
        if advertised.startswith("https://"):
            return advertised
        return f"https://127.0.0.1:{config.proxy_port}"
    return f"http://127.0.0.1:{config.proxy_port}"


def api_verify(config, url):
    if url.startswith("https://") and str(getattr(config, "api_tls_cert_file", "") or "").strip():
        return os.path.abspath(os.path.expanduser(config.api_tls_cert_file))
    return True


def api_request(ctx, method, path, body=None):
    config = load_bootstrap()
    url = api_base_url(config, ctx.obj.get("url"))
    key = os.environ.get("TEAMEVOLVER_ROOT_API_KEY", "")
    if not key:
        raise click.ClickException("TEAMEVOLVER_ROOT_API_KEY is required")
    try:
        response = httpx.request(method, url + path, json=body, timeout=20,
                                 verify=api_verify(config, url),
                                 headers={"Authorization": f"Bearer {key}", "X-Tenant-Id": ctx.obj["tenant"]})
        response.raise_for_status()
    except httpx.HTTPError as exc:
        raise click.ClickException("API request failed") from exc
    click.echo(json.dumps(response.json(), ensure_ascii=False, indent=2))
    return response.json()
