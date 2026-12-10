"""Intersect the credential's catalog with the provider's published MA model versions."""

import re

import httpx

from teamEvolver.managed_agents import MAError

from .prompt_context import client_for

SUPPORT_PAGES = {
    "volcengine-managed-agents": "https://ark.volcengine.com/docs/model-parameter-support.md",
    "byteplus-managed-agents": "https://ai.byteplus.com/ark/docs/model-parameter-support.md",
}


def supported_models(catalog, markdown):
    section = markdown.partition('id="support-list"')[2].split("<span", 1)[0]
    supported = set(re.findall(r"^\|\s*`([A-Za-z0-9_.-]+)`\s*\|", section, re.M))
    rows = catalog.get("data") if isinstance(catalog, dict) else None
    if not supported or not isinstance(rows, list):
        raise MAError(502, "InvalidModelCatalog")
    return sorted({row["id"] for row in rows if isinstance(row, dict) and isinstance(row.get("id"), str)
                   and row["id"] in supported})


async def replay_models(services, tenant, connection):
    async with client_for(services, tenant, connection) as client:
        catalog = await client.request("GET", "models", timeout=12)
    provider = connection["config"]["provider"]
    # The public support table never receives the MA credential.
    async with httpx.AsyncClient(timeout=12, follow_redirects=True) as public:
        page = await public.get(SUPPORT_PAGES[provider])
        page.raise_for_status()
    return supported_models(catalog, page.text)
