"""Credential-free discovery of an operator-configured Agent HTTPS endpoint."""

import os
import re
from urllib.parse import urlsplit

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse


def configured_https_url():
    raw = os.environ.get("TEAMEVOLVER_AGENT_HTTPS_URL", "").strip().rstrip("/")
    if not raw:
        return None
    parsed = urlsplit(raw)
    _ = parsed.port
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
            or any(c.isspace() or ord(c) < 32 or ord(c) == 127 or c in "\\?#" for c in raw)):
        raise ValueError("TEAMEVOLVER_AGENT_HTTPS_URL must be an HTTPS base URL without credentials")
    return raw


def configured_certificate_pin():
    pin = os.environ.get("TEAMEVOLVER_AGENT_CERTIFICATE_SHA256", "").strip().replace(":", "").lower()
    if pin and not re.fullmatch(r"[0-9a-f]{64}", pin):
        raise ValueError("TEAMEVOLVER_AGENT_CERTIFICATE_SHA256 must be a SHA-256 certificate fingerprint")
    return pin


def create_router():
    router = APIRouter(tags=["agent-connect"])
    url = configured_https_url()
    first_use = os.environ.get("TEAMEVOLVER_AGENT_TRUST_ON_FIRST_USE", "").strip() == "1"
    pin = configured_certificate_pin()

    @router.get(
        "/api/agent-connect",
        summary="发现开发 Agent 的 HTTPS 接入地址",
        description="无需身份验证。返回 HTTPS 地址和首次人工确认策略。HTTPS 控制台可读取配置的公开证书指纹。",
    )
    async def agent_connect(request: Request):
        result = {
            "protocol": "teamevolver.agent-connect.v1", "https_url": url,
            "client_connections": {"version": 1, "routing": "project-first", "credential_scope": "instance-tenant"},
        }
        if url and first_use:
            result["trust_on_first_use"] = True
        if url and pin and request.url.scheme == "https" and request.url.netloc == urlsplit(url).netloc:
            result["certificate_sha256"] = pin
        return JSONResponse(result, headers={"Cache-Control": "no-store"})

    return router
