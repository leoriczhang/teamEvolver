"""Session value classification before entering skill evolution."""

from __future__ import annotations

import logging
from dataclasses import dataclass

from teamEvolver.llm import AsyncLLMClient
from teamEvolver.tenants.registry import current_tenant_id

logger = logging.getLogger(__name__)


@dataclass
class SessionValueClassifier:
    """Classify whether a session is worth entering the evolution queue."""

    client: AsyncLLMClient | None = None

    @classmethod
    def from_config(cls, config) -> "SessionValueClassifier":
        """Build the tenant-scoped LLM client used by ``analyze_session``.

        The standalone session-filter LLM stage was merged into
        ``stages/analyze.py``; this classifier no longer calls the model
        itself. ``from_config`` still constructs the client so ``analyze`` can
        reuse it. A full Prompt Studio connection override is also sufficient
        to construct the client when the tenant defaults are empty.
        """
        try:
            from team_skills.prompt_studio.catalog import stage_call_options

            stage_options = stage_call_options("analyze_session", config)
        except Exception:  # noqa: BLE001 - malformed overrides fail validation later
            stage_options = {}
        api_key = str(
            stage_options.get("api_key")
            or getattr(config, "llm_api_key", "")
            or ""
        ).strip()
        base_url = str(
            stage_options.get("base_url")
            or getattr(config, "llm_api_base", "")
            or ""
        ).strip()
        model = str(
            stage_options.get("model")
            or getattr(config, "llm_model_id", "")
            or ""
        ).strip()
        if not api_key or not base_url or not model:
            return cls(client=None)
        try:
            return cls(
                client=AsyncLLMClient(
                    api_key=api_key,
                    base_url=base_url,
                    model=model,
                    max_retries=1,
                    tenant_id=current_tenant_id(),
                )
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("[SessionFilter] classifier client unavailable: %s", exc)
            return cls(client=None)
