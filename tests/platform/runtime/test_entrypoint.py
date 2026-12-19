from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

import teamEvolver.app as application
import teamEvolver.runtime.entrypoint as entrypoint
from teamEvolver.config import TeamEvolverConfig


@pytest.mark.parametrize("role", ["worker", "api", "all"])
def test_runtime_honors_configured_database_pool_limits(monkeypatch, role):
    pool = SimpleNamespace(schema="test_schema")
    factory = Mock(return_value=pool)
    monkeypatch.setattr(entrypoint, "get_database_pool", factory)
    monkeypatch.setattr(application, "build_role_services", Mock(return_value=object()))
    monkeypatch.setattr(application, "create_app", Mock(return_value=object()))
    monkeypatch.setattr(entrypoint, "build_lifecycle", Mock(return_value=object()))
    monkeypatch.setattr(entrypoint, "build_health_app", Mock(return_value=object()))
    monkeypatch.setattr(entrypoint, "_serve_uvicorn", AsyncMock())
    config = TeamEvolverConfig(
        storage_pg_dsn="postgresql://localhost/example", storage_pg_schema="test_schema",
        storage_pg_pool_min=1, storage_pg_pool_max=3, storage_pg_command_timeout_seconds=12,
    )
    entrypoint.run_role(role=role, config=config)
    factory.assert_called_once_with(
        dsn=config.storage_pg_dsn, schema="test_schema", ssl=config.storage_pg_ssl,
        pool_min=1, pool_max=3, command_timeout=12,
    )


def test_api_serves_native_https_when_tls_files_are_configured(monkeypatch, tmp_path):
    cert = tmp_path / "server.crt"
    key = tmp_path / "server.key"
    cert.write_text("cert")
    key.write_text("key")
    pool = SimpleNamespace(schema="test_schema")
    monkeypatch.setattr(entrypoint, "get_database_pool", Mock(return_value=pool))
    monkeypatch.setattr(application, "build_role_services", Mock(return_value=object()))
    monkeypatch.setattr(application, "create_app", Mock(return_value=object()))
    monkeypatch.setattr(entrypoint, "build_lifecycle", Mock(return_value=object()))
    serve = AsyncMock()
    monkeypatch.setattr(entrypoint, "_serve_uvicorn", serve)
    config = TeamEvolverConfig(
        storage_pg_dsn="postgresql://localhost/example",
        api_tls_cert_file=str(cert), api_tls_key_file=str(key),
    )
    entrypoint.run_role(role="api", config=config)
    assert serve.call_args.kwargs["ssl_certfile"] == str(cert)
    assert serve.call_args.kwargs["ssl_keyfile"] == str(key)


def test_worker_health_listener_stays_http_when_api_tls_is_configured(monkeypatch, tmp_path):
    cert = tmp_path / "server.crt"
    key = tmp_path / "server.key"
    cert.write_text("cert")
    key.write_text("key")
    pool = SimpleNamespace(schema="test_schema")
    monkeypatch.setattr(entrypoint, "get_database_pool", Mock(return_value=pool))
    monkeypatch.setattr(application, "build_role_services", Mock(return_value=object()))
    monkeypatch.setattr(entrypoint, "build_lifecycle", Mock(return_value=object()))
    monkeypatch.setattr(entrypoint, "build_health_app", Mock(return_value=object()))
    serve = AsyncMock()
    monkeypatch.setattr(entrypoint, "_serve_uvicorn", serve)
    config = TeamEvolverConfig(
        storage_pg_dsn="postgresql://localhost/example",
        api_tls_cert_file=str(cert), api_tls_key_file=str(key),
    )
    entrypoint.run_role(role="worker", config=config)
    assert serve.call_args.kwargs.get("ssl_certfile") is None
    assert serve.call_args.kwargs.get("ssl_keyfile") is None


def test_tls_files_must_be_configured_as_a_pair(tmp_path):
    import pytest

    with pytest.raises(ValueError, match="configured together"):
        entrypoint._api_tls(SimpleNamespace(api_tls_cert_file=str(tmp_path / "cert"), api_tls_key_file=""))
    with pytest.raises(ValueError, match="readable files"):
        entrypoint._api_tls(SimpleNamespace(api_tls_cert_file=str(tmp_path / "missing.crt"),
                                           api_tls_key_file=str(tmp_path / "missing.key")))


# Tenant/lane concurrency is exercised with the task repository in
# test_tenant_isolation.py rather than mocking away the worker loop here.
