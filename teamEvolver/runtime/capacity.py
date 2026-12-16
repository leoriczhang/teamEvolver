"""Live tenant execution limits, separate from frozen business job inputs."""
from __future__ import annotations

from dataclasses import asdict, dataclass

from ..config_runtime import ConfigRepository
from ..llm import configure_tenant_model_capacity


@dataclass(frozen=True)
class TenantCapacity:
    collection_concurrency: int | None = None
    ingestion_concurrency: int | None = None
    analysis_concurrency: int | None = None
    evolution_concurrency: int | None = None
    experience_concurrency: int | None = None
    replay_concurrency: int | None = None
    background_concurrency: int | None = None
    llm_max_concurrency: int | None = None
    llm_queue_capacity: int | None = None
    llm_request_timeout_seconds: int | None = None
    llm_rpm: int | None = None
    llm_tpm: int | None = None
    evolution_parallel_groups: int | None = None
    evolution_stage_timeout_seconds: int | None = None

    @classmethod
    def parse(cls, raw: dict) -> TenantCapacity:
        values = asdict(cls())
        unknown = set(raw) - set(values)
        if unknown:
            raise ValueError(f"unknown runtime keys: {', '.join(sorted(unknown))}")
        values.update(raw)
        for key, value in values.items():
            if value is not None and (type(value) is not int or not 1 <= value <= 2**53 - 1):
                raise ValueError(f"{key} must be null or a positive safe integer")
        concurrency, queue = values["llm_max_concurrency"], values["llm_queue_capacity"]
        if concurrency is not None and queue is not None and queue < concurrency:
            raise ValueError("llm_queue_capacity must be at least llm_max_concurrency")
        return cls(**values)

    def apply_model_admission(self, tenant_id, revision):
        configure_tenant_model_capacity(tenant_id, self.llm_max_concurrency, self.llm_queue_capacity,
                                        self.llm_request_timeout_seconds, rpm=self.llm_rpm, tpm=self.llm_tpm,
                                        revision=revision)

    def lanes(self, kinds) -> dict[str, tuple[tuple[str, ...], int | None]]:
        """Each ingestion stage reserves its own capacity."""
        groups = {
            "collection": {"session.pull", "ma.discover", "ma.collect", "ma.reconcile", "ma.skill",
                           "ma.prompt_publish"},
            "normalize": {"session.normalize"},
            "split": {"session.split"},
            "archive": {"session.archive"},
            "analysis": {"session.analyze"},
            "evolution": {"skill.evolve", "skill.transfer", "ma.prompt"},
            "experience": {"skill.experience"},
            "replay": {"skill.validate", "replay.run", "dataset.run", "memory.replay"},
        }
        groups["background"] = set(kinds) - set.union(*groups.values())
        return {
            name: (tuple(sorted(group & set(kinds))), getattr(
                self, f"{'ingestion' if name in {'normalize', 'split', 'archive'} else name}_concurrency"))
            for name, group in groups.items() if group & set(kinds)
        }


async def read_capacity(services, tenant):
    repo = services.extras.get("config_repo") or ConfigRepository(services.tx)
    async with services.tx.tenant_tx(tenant) as conn:
        row = await repo.read_tenant_module(conn, "runtime")
    return row, TenantCapacity.parse(row.config)
