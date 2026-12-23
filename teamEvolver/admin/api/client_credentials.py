"""Issue client credentials under the caller's interactive console identity."""

from pathlib import Path as FilePath

from fastapi import APIRouter, Path, Request
from fastapi.responses import FileResponse
from starlette.exceptions import HTTPException

from teamEvolver.security.agent_principal import normalize_user_id

from ..client_credentials import TOKEN_HASH, ClientCredentialRepository


def create_router(services):
    router = APIRouter(tags=["client-credentials"])
    repo = ClientCredentialRepository(services.tx)

    def identity(request):
        user = getattr(request.state, "console_user", None) or {}
        if (getattr(request.state, "tenant_source", "") != "console" or not user.get("tenant_id")
                or "sessions.use" not in user.get("capabilities", [])):
            raise HTTPException(403, "TENANT_CONSOLE_LOGIN_REQUIRED")
        try:
            ident = normalize_user_id(user["id"])
        except ValueError as exc:
            raise HTTPException(400, "INVALID_CLIENT_USER_ID") from exc
        if ident != user["id"]:
            raise HTTPException(400, "INVALID_CLIENT_USER_ID")
        return user["tenant_id"], ident

    @router.get(
        "/api/client-credentials/skill-package", summary="下载通用 te-connect Skill",
        description="下载随当前版本发布的通用包，不包含租户、凭证、证书或部署地址。",
    )
    async def skill_package(request: Request):
        user = getattr(request.state, "console_user", None) or {}
        if getattr(request.state, "tenant_source", "") != "console" or not user.get("id"):
            raise HTTPException(403, "CONSOLE_LOGIN_REQUIRED")
        package_root = FilePath(__file__).resolve().parents[3]
        candidates = (package_root / "te-connect.zip", package_root / "dist/te-connect.zip")
        for candidate in candidates:
            if candidate.is_file():
                return FileResponse(candidate, filename="te-connect.zip", media_type="application/zip",
                                    headers={"Cache-Control": "private, no-store"})
        raise HTTPException(404, "TE_SKILL_PACKAGE_NOT_INSTALLED")

    @router.get(
        "/api/client-credentials", summary="列出自己的 TE 客户端凭证",
        description="控制台登录后按当前租户查询凭证编号和过期时间。不返回 Key 或摘要。",
    )
    async def list_credentials(request: Request):
        return {"items": await repo.list(*identity(request))}

    @router.post(
        "/api/client-credentials", status_code=201, summary="登记自己的 TE 客户端凭证",
        description=(
            "控制台登录后提交 label、token_hash 和可选 days（1–90，默认 90；null 为长期有效）。"
            "客户端保有原始凭证。"
        ),
    )
    async def issue_credential(request: Request):
        tenant_id, user_id = identity(request)
        try:
            body = await request.json()
        except ValueError as exc:
            raise HTTPException(400, "INVALID_CLIENT_CREDENTIAL") from exc
        if not isinstance(body, dict) or set(body) - {"label", "token_hash", "days"}:
            raise HTTPException(400, "INVALID_CLIENT_CREDENTIAL")
        label, digest, days = body.get("label"), body.get("token_hash"), body.get("days", 90)
        if (not isinstance(label, str) or not 1 <= len(label.strip()) <= 120
                or not isinstance(digest, str) or not TOKEN_HASH.fullmatch(digest)
                or (days is not None and (type(days) is not int or not 1 <= days <= 90))):
            raise HTTPException(400, "INVALID_CLIENT_CREDENTIAL")
        return {**await repo.issue(tenant_id, user_id, label.strip(), digest, days),
                "user_id": user_id, "tenant_id": tenant_id}

    @router.delete(
        "/api/client-credentials/{credential_id}", summary="撤销自己的 TE 客户端凭证",
        description="只撤销当前用户、当前租户内指定 ID 的客户端凭证。",
    )
    async def revoke_credential(request: Request, credential_id: str = Path(description="列表中的凭证 ID。")):
        if not await repo.revoke(*identity(request), credential_id):
            raise HTTPException(404, "CLIENT_CREDENTIAL_NOT_FOUND")
        return {"revoked": True}

    return router
