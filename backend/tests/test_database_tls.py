"""Packaged CA roots before libpq connects; no external database or credentials."""

import os
import ssl
from contextlib import contextmanager
from unittest.mock import MagicMock

import certifi
import httpx
import psycopg
import pytest
from psycopg.conninfo import conninfo_to_dict

from backend.main import app
from backend.storage import database as storage_database
from backend.storage.database import Database, Settings, StorageUnavailable
from backend.storage.repository import Store
from backend.storage.router import get_store

URL = (
    "postgresql://offline:fixture-only@approved-postgres.example.com/supportbridge"
    "?sslmode=verify-full&sslrootcert=system&channel_binding=require"
)


@pytest.fixture
def no_ca_override(monkeypatch):
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)


@pytest.fixture
def connection_spy(monkeypatch):
    attempts = []
    connection = MagicMock()

    @contextmanager
    def connect(url, **kwargs):
        attempts.append(
            {"url": url, "kwargs": kwargs, "ca": os.getenv("SSL_CERT_FILE")}
        )
        yield connection

    monkeypatch.setattr(storage_database.psycopg, "connect", connect)
    return attempts, connection


def test_packaged_default_is_available_before_connect_without_changing_tls(
    no_ca_override, connection_spy
):
    attempts, connection = connection_spy
    with Database(Settings(URL)).transaction() as result:
        assert result is connection
    assert len(attempts) == 1
    assert attempts[0]["ca"] == certifi.where()
    assert attempts[0]["url"] == URL
    options = conninfo_to_dict(attempts[0]["url"])
    assert options["sslmode"] == "verify-full"
    assert options["sslrootcert"] == "system"
    assert options["channel_binding"] == "require"
    assert attempts[0]["kwargs"]["connect_timeout"] == 3
    assert connection.execute.call_count == 3


def test_packaged_bundle_is_loadable_as_ca_roots():
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_verify_locations(cafile=certifi.where())
    assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname
    assert len(context.get_ca_certs()) > 0


@pytest.mark.parametrize("override", ["operator-bundle.pem", "missing-bundle.pem", ""])
def test_explicit_operator_trust_is_not_replaced(monkeypatch, connection_spy, override):
    monkeypatch.setenv("SSL_CERT_FILE", override)

    def forbidden():
        pytest.fail("Explicit operator CA configuration must not be replaced")

    monkeypatch.setattr(storage_database.certifi, "where", forbidden)
    with Database(Settings(URL)).transaction():
        pass
    assert connection_spy[0][0]["ca"] == override
    assert os.environ["SSL_CERT_FILE"] == override


def test_default_selection_is_idempotent(monkeypatch, no_ca_override, connection_spy):
    original = certifi.where()
    calls = []

    def where():
        calls.append(1)
        return original

    monkeypatch.setattr(storage_database.certifi, "where", where)
    database = Database(Settings(URL))
    for _ in range(2):
        with database.transaction():
            pass
    assert len(calls) == 1 and len(connection_spy[0]) == 2


@pytest.mark.parametrize("failure", ["missing_file", "resolver_error"])
def test_unavailable_packaged_bundle_fails_before_connect_and_releases_slot(
    monkeypatch, no_ca_override, tmp_path, failure
):
    if failure == "missing_file":
        monkeypatch.setattr(
            storage_database.certifi, "where", lambda: str(tmp_path / "missing.pem")
        )
    else:

        def unavailable():
            raise OSError("PRIVATE_CA_PATH_SENTINEL")

        monkeypatch.setattr(storage_database.certifi, "where", unavailable)
    connect = MagicMock(side_effect=AssertionError("Unexpected database access"))
    monkeypatch.setattr(storage_database.psycopg, "connect", connect)
    slots = MagicMock()
    slots.acquire.return_value = True
    monkeypatch.setattr(storage_database, "_CONNECTION_SLOTS", slots)
    with pytest.raises(StorageUnavailable) as error:
        with Database(Settings(URL)).transaction():
            pytest.fail("Missing CA roots yielded a connection")
    assert str(error.value) == "Database certificate authority bundle is unavailable"
    assert "PRIVATE" not in str(error.value)
    assert "SSL_CERT_FILE" not in os.environ
    connect.assert_not_called()
    slots.release.assert_called_once_with()


@pytest.mark.parametrize("override", [False, True])
def test_certificate_failure_is_sanitized_without_retry_or_tls_fallback(
    monkeypatch, no_ca_override, override
):
    if override:
        monkeypatch.setenv("SSL_CERT_FILE", "operator-missing.pem")
    attempts = []

    def reject(url, **kwargs):
        attempts.append((url, os.environ.get("SSL_CERT_FILE")))
        raise psycopg.OperationalError(
            "certificate verify failed PRIVATE_DRIVER_DETAIL"
        )

    monkeypatch.setattr(storage_database.psycopg, "connect", reject)
    with pytest.raises(StorageUnavailable) as error:
        with Database(Settings(URL)).transaction():
            pytest.fail("Certificate failure yielded a connection")
    assert len(attempts) == 1 and attempts[0][0] == URL
    assert attempts[0][1] == ("operator-missing.pem" if override else certifi.where())
    assert "PRIVATE" not in str(error.value) and "fixture-only" not in str(error.value)
    assert "unavailable" in str(error.value)


@pytest.mark.anyio
@pytest.mark.parametrize("failure", ["missing_bundle", "certificate_verification"])
async def test_session_tls_failure_returns_safe_503_while_health_remains_independent(
    monkeypatch, no_ca_override, tmp_path, failure
):
    count = []
    if failure == "missing_bundle":
        monkeypatch.setattr(
            storage_database.certifi,
            "where",
            lambda: str(tmp_path / "PRIVATE_MISSING.pem"),
        )

    def reject(*args, **kwargs):
        count.append(1)
        raise psycopg.OperationalError("PRIVATE_CERTIFICATE_DRIVER_DETAIL")

    monkeypatch.setattr(storage_database.psycopg, "connect", reject)
    store = Store(Database(Settings(URL, app_origin="http://localhost:3000")))
    before = app.dependency_overrides.copy()
    app.dependency_overrides[get_store] = lambda: store
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://localhost:3000"
        ) as client:
            health = await client.get("/svc/api/health")
            assert health.status_code == 200 and not count
            response = await client.post(
                "/svc/api/sessions", headers={"Origin": "http://localhost:3000"}
            )
        assert response.status_code == 503
        assert response.headers["cache-control"] == "no-store"
        assert "PRIVATE" not in response.text and "fixture-only" not in response.text
        assert len(count) == (0 if failure == "missing_bundle" else 1)
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(before)
