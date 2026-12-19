"""Application and Worker composition root; every endpoint is owned by a module API."""

from __future__ import annotations

from .runtime.http_runtime import install_http_runtime

# Platform module routers composed into the single app. Each entry is imported
# lazily inside ``create_app`` and mounted via its ``create_router`` factory;
# the composition root is the only place these business/platform api packages
# are imported.
_PLATFORM_API_MODULES = (
    "teamEvolver.observability.api",
    "teamEvolver.operations.api",
    "teamEvolver.admin.api",
    "teamEvolver.tenants.api",
    "teamEvolver.platform_docs.api",
    "teamEvolver.context.api",
    "session_ingestion.api",
    "team_skills.api",
    "team_replay.api",
    "team_memory.api",
    "team_miner.api",
    "team_ma.api",
)


def create_app(
    *,
    services=None,
    lifecycle=None,
    tenant_resolver=None,
    authorizer=None,
    title: str = "teamEvolver",
):
    """Create the single FastAPI application and assemble all module routers.

    ``services`` is the runtime :class:`RuntimeServices` container; ``lifecycle``
    (optional) drives readiness and graceful drain. ``tenant_resolver`` /
    ``authorizer`` are injected into the HTTP runtime so this module stays free
    of identity logic. Static assets are mounted when present.
    """
    import importlib
    import os

    from fastapi import FastAPI

    from .platform_docs.openapi import install_parameter_docs

    app = FastAPI(title=title, swagger_ui_parameters={"defaultModelRendering": "model"})
    install_parameter_docs(app)

    # 1. common middleware (request_id/trace_id, TenantContext set+reset, RBAC
    #    hook, exception mapping, access log). Platform middleware.
    #    When no explicit authorizer is supplied but the services container
    #    carries the console session manager + config (api role), build the
    #    console authorizer + cookie-renewal response hook here so identity logic
    #    stays in teamEvolver/admin, not in this composition root.
    response_hook = None
    if authorizer is None:
        authorizer, response_hook = _build_console_identity(services)
    install_http_runtime(
        app,
        services,
        tenant_resolver=tenant_resolver,
        authorizer=authorizer,
        response_hook=response_hook,
    )

    _wire_domain_contracts(services)

    # 2. assemble each module router through its create_router factory. The
    #    composition root is the only importer of these packages.
    seen: dict[tuple[str, str], str] = {}
    for module_path in _PLATFORM_API_MODULES:
        module = importlib.import_module(module_path)
        options = {}
        if module_path == "teamEvolver.operations.api" and services is not None:
            from .operations.task_process import TaskProcess

            options = {"describe_job": _job_activity(services), "task_process": TaskProcess(services.tx)}
        router = module.create_router(services, lifecycle=lifecycle, **options)
        if module_path == "team_replay.api":
            from team_skills.api.store_scope import install
            install(router, services)
        _reject_duplicate_routes(router, module_path, seen)
        app.include_router(router)

    # 3. static assets: SPA console bundle + docs assets, mounted only if built.
    _mount_static(app, os)

    app.state.services = services
    app.state.lifecycle = lifecycle
    return app


def _job_activity(services):
    from team_replay.queries import replay_activity
    from team_skills.evolution.repository import EvolutionRepository

    async def describe(conn, job):
        if job["kind"] in {"replay.run", "dataset.run", "skill.validate"}:
            replay = await replay_activity(conn, services, job)
            if replay or job["kind"] != "skill.validate":
                return replay
        if job["kind"] in {"skill.evolve", "skill.experience", "skill.validate"}:
            return await EvolutionRepository(services.tx).activity(conn, job["task_id"])
        return {}

    return describe


def _wire_domain_contracts(services):
    """Inject cross-domain contracts; modules never import each other's handlers."""
    if services is None or not services.extras.get("config_repo"):
        return
    from team_memory.changes import read_change
    from team_replay.commands import enqueue
    from team_replay.config import run_options
    from team_replay.handlers import run as replay_handler
    from team_replay.repository import ReplayRepository
    from team_skills.library.frontmatter import parse_skill_md_text

    from .context.usage import verify_usage
    from .tenants.registry import current_tenant_id

    services.extras.setdefault("context_usage_verifier", lambda p, turns: verify_usage(services, p, turns))
    services.extras.setdefault("skill_metadata_reader", parse_skill_md_text)
    from .openviking.settings import effective as openviking_config
    async def compile_client(payload, user=None):
        from .openviking import OpenVikingClient
        cfg = await openviking_config(services, current_tenant_id())
        return OpenVikingClient(endpoint=cfg.sharing_viking_endpoint, api_key=cfg.sharing_viking_api_key,
                                 account_id=payload["account_id"], user=user or payload["user_id"],
                                 deployment=cfg.sharing_viking_deployment)
    services.extras.setdefault("compile_client_factory", compile_client)

    async def accept_replay(spec, raw, tenant):
        async with services.tx.tenant_tx(tenant) as conn:
            record = await enqueue(conn, services, tenant_id=tenant, domain="memory",
                                   run_id=spec.run_id, subject_id=spec.subject_id, request=raw, spec=spec,
                                   options=run_options({k: raw[k] for k in
                                                        ("timeout_seconds", "max_interactions") if k in raw}))
            await conn.execute(
                f"UPDATE {services.tx.pool.schema}.worker_tasks SET kind='memory.replay' WHERE task_id=$1",
                spec.run_id,
            )
        return record

    async def list_replays(tenant, change_id, limit):
        async with services.tx.tenant_tx(tenant) as conn:
            return await ReplayRepository(services.tx).list(conn, "memory", subject_id=change_id, limit=limit)

    services.extras.setdefault("memory_replay_accept", accept_replay)
    services.extras.setdefault("memory_replay_list", list_replays)
    services.extras.setdefault("memory_replay_handler", replay_handler)
    services.extras.setdefault("memory_change_reader",
                               lambda change: read_change(services, current_tenant_id(), change))
    _wire_ma_contracts(services)


def _wire_ma_contracts(services):
    from session_ingestion.commands import accept as accept_session
    from team_ma.prompt_context import current_skill_contract
    from team_ma.queries import freeze, required_targets, session_skill_names
    from team_ma.replay_support import capabilities
    from team_ma.skill_store import CloudSkillProvider
    from team_skills.config import load_skills_config
    from team_skills.library.repository import SkillLibraryRepository
    from team_skills.transfer.commands import TransferCommands

    services.extras.setdefault("cloud_skill_provider", CloudSkillProvider(services))
    services.extras.setdefault("ma_current_skill_prompt",
                               lambda tenant, head: current_skill_contract(services, tenant, head))
    services.tx.cloud_skill_provider = services.extras["cloud_skill_provider"]
    from team_skills.evolution.reset import retire_cloud_baseline
    services.extras.setdefault("cloud_skill_changed", lambda conn, tenant, name, item:
                               retire_cloud_baseline(conn, services.tx, tenant_id=tenant, name=name, item=item))
    from team_skills.candidates.repository import CandidateRepository
    services.extras.setdefault("cloud_skill_unmounted", lambda conn, tenant, connection, name, skill_id:
                               CandidateRepository(services.tx).archive_for_skill(
                                   conn, tenant_id=tenant, skill_name=name, actor="ma-cloud",
                                   reason="Cloud Skill is not mounted on the current MA Agent",
                                   cloud_identity={"backend": "managed-agents", "connection_id": connection,
                                                   "skill_id": skill_id},
                               ))
    from team_skills.evolution.cloud_publication import failed as cloud_failed
    from team_skills.evolution.cloud_publication import finalize as cloud_finalize
    from team_skills.evolution.cloud_publication import guard as cloud_guard
    services.extras.setdefault("cloud_candidate_guard", lambda conn, task, request:
                               cloud_guard(conn, services.tx, task, request))
    services.extras.setdefault("cloud_skill_committed", lambda conn, task, request, result, binding:
                               cloud_finalize(conn, services.tx, task, request, result, binding))
    services.extras.setdefault("cloud_skill_failed", lambda conn, task, request, code:
                               cloud_failed(conn, services.tx, task, request, code))

    async def import_bundle(task, **kwargs):
        async with services.tx.tenant_tx(task.tenant_id) as conn:
            await services.tasks.require_current(conn, task)
            config = await load_skills_config(services.extras["config_repo"], conn)
            return await TransferCommands(services).accept_bundle(conn, tenant_id=task.tenant_id,
                                                                  config=config, **kwargs)

    async def import_result(tenant, command_id, name, tree):
        async with services.tx.tenant_tx(tenant) as conn:
            head = await SkillLibraryRepository(services.tx).get_skill(conn, name)
            if head and head["tree_sha256"] == tree:
                return {"version": head["version"]}
            task = await services.tasks.get(conn, task_id=command_id)
            return {"failed": bool(task and task["status"] in {"failed", "cancelled"})}

    async def tombstones(tenant, names):
        async with services.tx.tenant_tx(tenant) as conn:
            library = SkillLibraryRepository(services.tx)
            removed = []
            for name in names:
                head = await library.get_skill(conn, name, include_deleted=True)
                if head and head["deleted"]:
                    removed.append(name)
            return removed

    async def publication_target(tenant, name, version, connection_id):
        from team_skills.candidates.repository import CandidateRepository

        current = next((t for t in await required_targets(services, tenant, name)
                        if t["connection_id"] == connection_id), None)
        async with services.tx.tenant_tx(tenant) as conn:
            library = SkillLibraryRepository(services.tx)
            meta = await library.get_version(conn, name, version)
            mutation = await library.get_mutation(conn, meta["mutation_id"]) if meta else None
            metadata = (mutation or {}).get("metadata") or {}
            if not metadata.get("candidate_id"):
                # Explicit console edit/rollback is already a direct administrator decision.
                return True
            candidate = await CandidateRepository(services.tx).require(conn, metadata["candidate_id"])
            evaluation = candidate.get("evaluation") or {}
            replay = evaluation.get("replay") or {}
            target = ((replay.get("runtime_gate") or {}).get("target_matrix") or {}).get(
                connection_id,
            )
            return bool(target and current and target.get("accepted") is True and
                        all(target.get(k) == current[k] for k in
                            ("connection_revision", "config_hash", "binding_hash", "runtime_hash")))

    services.extras.setdefault("ma_import_bundle", import_bundle)
    services.extras.setdefault("ma_import_result", import_result)
    services.extras.setdefault("ma_accept_session", lambda **kwargs: accept_session(services, **kwargs))
    from team_ma.queries import active_connections, automatic_fingerprints, disabled_replay_connections
    services.extras.setdefault(
        "ma_disabled_replay_connections", lambda conn: disabled_replay_connections(services, conn))
    services.extras.setdefault(
        "ma_active_connections", lambda tenant, **kw: active_connections(services, tenant, **kw))
    services.extras.setdefault(
        "ma_automatic_fingerprints", lambda tenant, **kw: automatic_fingerprints(services, tenant, **kw))
    services.extras.setdefault(
        "ma_freeze_replay", lambda tenant, cases, name="", **kw: freeze(services, tenant, cases, name, **kw))
    from team_ma.replay_preparation import prepare
    services.extras.setdefault(
        "ma_prepare_replay", lambda task, cases, name="", **kw: prepare(services, task, cases, name, **kw))
    from team_ma.replay_live_skills import check_live_skills
    services.extras.setdefault(
        "ma_check_live_replay_skills", lambda tenant, targets: check_live_skills(services, tenant, targets))
    from team_skills.evolution.model import model_for
    services.extras.setdefault("replay_input_model", lambda tenant: model_for(services, tenant))
    from team_ma.feishu_inputs import recover_images
    services.extras.setdefault("dataset_recover_images", lambda tenant, session:
                               recover_images(services, tenant, session))
    from team_ma.dataset_inputs import recover_documents, recover_uploads
    services.extras.setdefault("dataset_recover_documents", lambda tenant, session, urls:
                               recover_documents(services, tenant, session, urls))
    services.extras.setdefault("dataset_recover_uploads", lambda tenant, session:
                               recover_uploads(services, tenant, session))
    services.extras.setdefault(
        "ma_required_targets", lambda tenant, name, **kw: required_targets(services, tenant, name, **kw))
    services.extras.setdefault("ma_replay_capabilities", lambda tenant, task=None: capabilities(services, tenant, task))
    services.extras.setdefault("ma_skill_tombstones", tombstones)
    services.extras.setdefault("ma_session_skill_names", lambda tenant, connection, ids:
                               session_skill_names(services, tenant, connection, ids))
    services.extras.setdefault("ma_publication_target", publication_target)


def build_role_services(*, role, tx, config, handlers=None):
    """Assemble domain handlers only for Worker roles at the composition root."""
    from session_ingestion.payloads import SessionPayloads

    from .config_runtime import ConfigRepository
    from .observability.task_logs import TaskLogBuffer, TaskLogRepository
    from .runtime.services import build_services
    extras = {"config": config, "config_repo": ConfigRepository(tx), "session_payloads": SessionPayloads(tx)}
    extras["task_logs"] = TaskLogRepository(tx)
    if role in ("api", "all"):
        from .admin.console_session import ConsoleSessionManager
        extras["console_sessions"] = ConsoleSessionManager(config)
    domain_handlers = {}
    if role in ("worker", "all"):
        extras["task_log_buffer"] = TaskLogBuffer(extras["task_logs"])
        from session_ingestion.handlers import register_handlers as ingestion_handlers
        from team_ma.handlers import register_handlers as ma_handlers
        from team_memory.handlers import register_handlers as memory_handlers
        from team_miner.handlers import register_handlers as miner_handlers
        from team_replay.handlers import register_handlers as replay_handlers
        from team_skills.handlers import register_handlers as skill_handlers
        factories = (ingestion_handlers, skill_handlers, replay_handlers, memory_handlers, miner_handlers, ma_handlers)
        for factory in factories:
            for kind, handler in factory().items():
                if kind in domain_handlers:
                    raise RuntimeError(f"duplicate Worker Handler: {kind}")
                domain_handlers[kind] = handler
        if handlers is not None:
            domain_handlers = handlers
        else:
            from .runtime.tasks import build_task_registry
            build_task_registry(domain_handlers, require_complete=True)
    secrets = _secret_repository(tx)
    if secrets is not None:
        extras["secret_repo"] = secrets
    services = build_services(role=role, tx=tx, handlers=domain_handlers, extras=extras)
    from team_skills.prompt_studio.catalog import pin_prompts
    from teamEvolver.prompt_runtime import settings as current_prompt_settings

    async def session_prompt_config(conn):
        row = await extras["config_repo"].read_tenant_module(conn, "skills")
        stages = ("session_split", "analyze_session", "analyze_trace_badcase", "evidence_summary")
        return pin_prompts({
            "revision": row.revision,
            "model": row.config.get("model", {}),
            **{key: {s: v for s, v in row.config.get(key, {}).items() if s in stages}
               for key in ("stage_settings", "prompt_active", "prompt_overrides")},
        }, stages)

    services.extras["session_prompt_config"] = session_prompt_config
    if services.runs_worker:
        from session_ingestion.adapters.worker import AdapterSource
        from session_ingestion.handlers import SessionIngestionDeps
        from session_ingestion.split import split_session
        from session_ingestion.stages import SessionStages
        from team_skills.evolution.methodology import discover
        from team_skills.evolution.model import model_for
        from team_skills.evolution.planner import LLMSkillPlanner
        from team_skills.evolution.replay_case_synthesis import LLMCrossSessionCaseSynthesizer
        from team_skills.evolution.stages.analyze import analyze_session
        from team_skills.evolution.stages.trace_analyze import analyze_session_traces
        from team_skills.prompt_studio.context import prompt_context

        from .evidence import evidence_summary_cache
        from .tenants.registry import current_tenant_id

        async def analyze(s):
            tenant = current_tenant_id()
            config = current_prompt_settings()
            if not config:
                async with tx.tenant_tx(tenant) as conn:
                    config = await session_prompt_config(conn)
            with evidence_summary_cache(extras["session_payloads"]), prompt_context(config):
                client = await model_for(services, tenant, config.get("model", {}))
                return await analyze_session(client, s)

        async def split(s):
            async def client():
                return await model_for(services, current_tenant_id())

            return await split_session(config, s, client_factory=client)

        async def trace(s):
            tenant = current_tenant_id()
            config = current_prompt_settings()
            if not config:
                async with tx.tenant_tx(tenant) as conn:
                    config = await session_prompt_config(conn)
            with evidence_summary_cache(extras["session_payloads"]), prompt_context(config):
                client = await model_for(services, tenant, config.get("model", {}))
                return await analyze_session_traces(client, s)

        stages = SessionStages(extras["session_payloads"], split, analyze, trace)
        from team_skills.evolution.model import model_settings
        from teamEvolver.security.sensitive_audit import SecurityAuditor

        async def security_audit(session):
            tenant = current_tenant_id()
            client = None
            try:
                settings = await model_settings(services, tenant)
                if str(settings.get("api_key") or "").strip():
                    client = await model_for(services, tenant)
            except Exception:  # noqa: BLE001 - keep rule redaction available without model config
                client = None
            return await SecurityAuditor(llm_client=client).audit_session(session)

        services.extras["session_ingestion"] = SessionIngestionDeps(
            payloads=extras["session_payloads"], stage_runner=stages, adapter_source=AdapterSource(),
            security_audit=security_audit)
        async def planner(**kwargs):
            client = await model_for(services, current_tenant_id(), kwargs["config"].config.get("model", {}))
            with evidence_summary_cache(extras["session_payloads"]):
                return await LLMSkillPlanner(client)(**kwargs)
        services.extras["skill_planner"] = planner

        async def methodology(*, config, **kwargs):
            client = await model_for(services, current_tenant_id(), config.config.get("model", {}))
            return await discover(client, **kwargs)

        services.extras["skill_methodology_miner"] = methodology

        async def experience(*, config, **kwargs):
            from team_skills.evolution.experience.distillation import distill

            client = await model_for(services, current_tenant_id(), config.config.get("model", {}))
            return await distill(client, **kwargs)

        services.extras["skill_experience_distiller"] = experience

        async def experience_topics(*, config, **kwargs):
            from team_skills.evolution.experience.topics import merge_experience_topics

            client = await model_for(services, current_tenant_id(), config.config.get("model", {}))
            return await merge_experience_topics(
                client, planning_max_bytes=config.get("experience_topic_planning_max_bytes"), **kwargs,
            )

        services.extras["skill_experience_topic_merger"] = experience_topics

        async def merger(target, sources, *, context, config):
            client = await model_for(services, current_tenant_id(), config.config.get("model", {}))
            with evidence_summary_cache(extras["session_payloads"]):
                return await LLMSkillPlanner(client).merge(target, sources, context=context)
        services.extras["skill_merger"] = merger
        async def replay_case_synthesizer(**kwargs):
            client = await model_for(services, current_tenant_id())
            with evidence_summary_cache(extras["session_payloads"]):
                return await LLMCrossSessionCaseSynthesizer(client)(**kwargs)
        services.extras["replay_case_synthesizer"] = replay_case_synthesizer
        services.extras["scheduled_tasks"] = _scheduled_tasks(services)
    _wire_domain_contracts(services)
    return services


def _secret_repository(tx):
    """Encrypted Secret Ref store, available when a master key is configured."""
    import os

    master = os.environ.get("TEAMEVOLVER_SECRET_MASTER_KEY") or os.environ.get("TEAMEVOLVER_ROOT_API_KEY")
    if not master:
        return None
    from .security import SecretBox, SecretRepository
    return SecretRepository(tx, SecretBox(master))


def _scheduled_tasks(services):
    """Per-tenant dispatch passes the Worker loop runs on each tenant refresh.

    Each pass is bounded and lease-guarded, so every Worker replica may run it:
    datasource pull, Skill evolution, Memory maintenance and MA dispatchers.
    One failing pass does not skip the others.
    """
    import logging

    from session_ingestion.schedule import enqueue_due
    from team_ma.schedule import tick as ma_tick
    from team_memory.schedule import memory_tick
    from team_replay.datasets.schedule import dataset_synthesis_tick
    from team_skills.evolution.schedule import evolution_tick, experience_tick
    from team_skills.evolution.source_datasets import candidate_source_tick
    from team_skills.reports.snapshot import daily_report_tick

    from .operations.workbench_usage import index_archives

    logger = logging.getLogger(__name__)
    passes = (
        ("skill_daily_report", lambda tenant: daily_report_tick(services, tenant_id=tenant)),
        ("datasource_schedule", lambda tenant: enqueue_due(services, tenant)),
        ("skill_evolution", lambda tenant: evolution_tick(services, tenant_id=tenant)),
        ("skill_experience", lambda tenant: experience_tick(services, tenant_id=tenant)),
        ("dataset_synthesis", lambda tenant: dataset_synthesis_tick(services, tenant_id=tenant)),
        ("candidate_source_synthesis", lambda tenant: candidate_source_tick(services, tenant_id=tenant)),
        ("memory_maintenance", lambda tenant: memory_tick(services, tenant_id=tenant)),
        ("managed_agents", lambda tenant: ma_tick(services, tenant_id=tenant)),
        ("workbench_usage", lambda tenant: index_archives(services, tenant_id=tenant)),
        ("task_log_retention", services.extras["task_logs"].prune),
    )
    tracing = _tracing_refresh(services)

    async def run(tenant):
        try:
            await tracing()
        except Exception:
            logger.exception("worker.dispatch_error", extra={"tenant": tenant, "dispatch": "tracing_config"})
        for name, dispatch in passes:
            try:
                await dispatch(tenant)
            except Exception:
                logger.exception("worker.dispatch_error", extra={"tenant": tenant, "dispatch": name})

    return run


_TRACING_FIELDS = ("enabled", "host", "environment", "release", "sample_rate", "capture_content",
                   "flush_at", "flush_interval_seconds", "public_key")


def _tracing_refresh(services, *, min_interval=10.0):
    """Apply the global ``tracing`` config row over bootstrap values to the Langfuse runtime.

    The console saves outbound tracing settings to ``teamevolver_config``; the
    Worker, which issues the traced model calls, re-reads them on its refresh
    cadence. ``LANGFUSE_*`` environment variables still take precedence.
    """
    import time
    from types import SimpleNamespace

    from .observability import configure_langfuse

    config = services.extras.get("config")
    repo = services.extras.get("config_repo")
    state = {"at": None}

    async def refresh():
        now = time.monotonic()
        if repo is None or (state["at"] is not None and now - state["at"] < min_interval):
            return
        state["at"] = now
        async with services.tx.pool.admin_conn() as conn:
            raw = dict((await repo.read_global(conn)).config.get("tracing", {}))
        secret = getattr(config, "langfuse_tracing_secret_key", "")
        secrets = services.extras.get("secret_repo")
        if raw.get("secret_ref") and secrets is not None:
            async with services.tx.tenant_tx("default") as conn:
                secret = await secrets.resolve(conn, secret_ref=raw["secret_ref"])
        values = {name: getattr(config, name) for name in dir(config) if name.startswith("langfuse_tracing_")}
        values.update({f"langfuse_tracing_{k}": raw[k] for k in _TRACING_FIELDS if k in raw})
        values["langfuse_tracing_secret_key"] = secret
        configure_langfuse(SimpleNamespace(**values))

    return refresh


def _build_console_identity(services):
    """Build the console authorizer + cookie-renewal hook from ``services``.

    Returns ``(authorizer, response_hook)`` when the services container carries
    the console session manager and config in ``extras`` (api role); otherwise
    ``(None, None)`` so a minimal/worker app installs no identity logic. Keeping
    this wiring here (and the logic in ``teamEvolver/admin``) means the HTTP
    runtime stays business-free.

    The authorizer resolves the full tenant identity (console ``X-Tenant-Id``
    selector + ``tevt_`` Agent token) via the process-wide ``TenantRegistry``.
    ``extras['tenant_registry']`` may inject a prebuilt/fake registry (tests,
    single shared control pool); otherwise one is lazily built from ``config``.
    """
    extras = getattr(services, "extras", None) or {}
    sessions = extras.get("console_sessions")
    config = extras.get("config")
    if sessions is None or config is None:
        return None, None

    from .admin.authn import build_console_authorizer, set_console_cookie

    registry_provider = _tenant_registry_provider(extras, config)
    authorizer = build_console_authorizer(
        sessions, config=config, registry_provider=registry_provider,
    )

    # Endpoints that issue/clear their own cookie must not be overwritten by the
    # renewal hook with the previous session .
    _COOKIE_OWNED = {
        "/api/auth/login", "/api/auth/register", "/api/auth/bootstrap", "/api/auth/logout",
    }

    def response_hook(request, response):
        token = (
            getattr(request.state, "renew_console_session", "")
            or getattr(request.state, "migrate_console_session", "")
        )
        if token and request.url.path not in _COOKIE_OWNED:
            set_console_cookie(response, request, token)

    return authorizer, response_hook


def _tenant_registry_provider(extras, config):
    """Return a zero-arg provider yielding the process-wide ``TenantRegistry``.

    Prefers an injected ``extras['tenant_registry']`` (tests / a shared control
    pool); otherwise lazily builds (and memoises) a ``TenantRegistry(config)``
    so a PG control pool is only created on first use.
    """
    injected = extras.get("tenant_registry")
    if injected is not None:
        return lambda: injected

    cache: dict[str, object] = {}

    def provider():
        registry = cache.get("registry")
        if registry is None:
            from .tenants.registry import TenantRegistry

            registry = TenantRegistry(config)
            cache["registry"] = registry
        return registry

    return provider


def _reject_duplicate_routes(router, module_path: str, seen: dict[tuple[str, str], str]) -> None:
    """Fail startup when two modules declare the same method and path."""
    for route in router.routes:
        path = getattr(route, "path", None)
        methods = getattr(route, "methods", None) or set()
        if path is None:
            continue
        for method in methods:
            key = (method, path)
            if key in seen:
                raise RuntimeError(
                    f"application composition: duplicate route {method} {path} "
                    f"declared by both {seen[key]} and {module_path}"
                )
            seen[key] = module_path


def _mount_static(app, os) -> None:
    from fastapi.staticfiles import StaticFiles

    here = os.path.dirname(__file__)
    dist_assets = os.path.abspath(os.path.join(here, "web", "dist", "assets"))
    if os.path.isdir(dist_assets):
        app.mount("/assets", StaticFiles(directory=dist_assets), name="assets")
    docs_assets = os.path.abspath(os.path.join(here, "..", "docs", "assets"))
    if os.path.isdir(docs_assets):
        app.mount("/docs-assets", StaticFiles(directory=docs_assets), name="docs-assets")
