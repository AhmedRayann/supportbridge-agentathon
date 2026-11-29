"""Hosted admission checks and real SQL persistence; no hosted/provider access."""

import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from uuid import uuid4

import httpx
import pytest
from pydantic import ValidationError

from backend.graph import workflow
from backend.main import app
from backend.storage import database as storage_database
from backend.storage import models as m
from backend.storage.database import (
    Conflict,
    Database,
    ExecutionDisabled,
    NotFound,
    Settings,
    StorageConfigurationError,
)
from backend.storage.repository import Store
from backend.storage.router import get_store
from backend.tests import test_react_repository as repository_tests
from backend.tests import test_react_reproduction as reproduction_tests
from backend.tests import test_react_support_workflow as support_tests
from backend.tests import test_react_verification as verification_tests
from backend.tests import test_storage_postgres as postgres_tests
from backend.tools._config import PRODUCTION_SANDBOX_ORIGIN

pg_store = postgres_tests.store
repository_http = repository_tests.repository_http
ORIGIN = PRODUCTION_SANDBOX_ORIGIN
HOST = "approved-postgres.example.com"
NAME = "supportbridge"
URL = (
    f"postgresql://offline:fixture-only@{HOST}/{NAME}"
    "?sslmode=verify-full&sslrootcert=system&channel_binding=require"
)
ENGINES = {
    "support": "react_v1",
    "repository": "react_v1",
    "reproduction": "react_v1",
    "verification": "react_v1",
}


@pytest.fixture
def hosted_settings(monkeypatch):
    for name, value in {
        "DATABASE_URL": URL,
        "PUBLIC_APP_ORIGIN": ORIGIN,
        "SANDBOX_API_BASE_URL": ORIGIN,
        "HOSTED_REACT_ENABLED": "true",
        "HOSTED_REACT_DATABASE_HOST": HOST,
        "HOSTED_REACT_DATABASE_NAME": NAME,
        "VERCEL": "1",
        "VERCEL_ENV": "production",
        "VERCEL_PROJECT_PRODUCTION_URL": ORIGIN.removeprefix("https://"),
        "MODEL_ACTION_MODE": "native",
        "AI_RUNS_ENABLED": "false",
        **{
            role.upper() + "_SPECIALIST_ENGINE": engine
            for role, engine in ENGINES.items()
        },
    }.items():
        monkeypatch.setenv(name, value)
    for name in ("PGHOSTADDR", "PGSERVICE", "PGSERVICEFILE", "PGOPTIONS"):
        monkeypatch.delenv(name, raising=False)
    return Settings.from_env()


def test_authorization_is_separate_from_ai_enablement_and_defaults(hosted_settings):
    database = Database(hosted_settings)
    database.require_hosted_react()
    database.require_react()
    assert not hosted_settings.ai_enabled
    assert hosted_settings.model_limit == 15 and hosted_settings.experiment_limit == 8
    assert not Settings(URL).hosted_react_enabled
    assert Settings(URL).support_engine == "custom"
    with pytest.raises(StorageConfigurationError):
        database.require_local_react()
    with pytest.raises(StorageConfigurationError):
        with Database.local_evaluation(hosted_settings):
            pytest.fail("Hosted config must not grant local authorization")


def test_percent_encoded_credentials_do_not_change_the_pinned_target(hosted_settings):
    settings = replace(
        hosted_settings, database_url=URL.replace("fixture-only", "fixture%40only")
    )
    Database(settings).require_react()


def test_hosted_opt_in_is_required_even_with_engines_and_deployment(
    monkeypatch, hosted_settings
):
    monkeypatch.delenv("HOSTED_REACT_ENABLED")
    settings = Settings.from_env()
    assert not settings.hosted_react_enabled
    monkeypatch.setattr(
        storage_database.psycopg,
        "connect",
        lambda *a, **kw: pytest.fail("Unexpected SQL"),
    )
    with pytest.raises(StorageConfigurationError):
        Store(Database(settings)).create_investigation(
            uuid4(), m.CreateInvestigation(complaint="Report"), "hosted_denied_001"
        )


@pytest.mark.parametrize("flag", ["", "TRUE", "1", "yes", "false "])
def test_hosted_flag_is_strict(monkeypatch, hosted_settings, flag):
    monkeypatch.setenv("HOSTED_REACT_ENABLED", flag)
    with pytest.raises(StorageConfigurationError):
        Settings.from_env()
    with pytest.raises(StorageConfigurationError):
        replace(hosted_settings, hosted_react_enabled=flag)


@pytest.mark.parametrize(
    "name,value",
    [
        ("VERCEL", ""),
        ("VERCEL", "true"),
        ("VERCEL_ENV", "preview"),
        ("VERCEL_ENV", "development"),
        ("VERCEL_PROJECT_PRODUCTION_URL", "other.vercel.app"),
        ("VERCEL_PROJECT_PRODUCTION_URL", ""),
        ("SANDBOX_API_BASE_URL", "http://127.0.0.1:8000"),
        ("SANDBOX_API_BASE_URL", ORIGIN + "/svc/api"),
        ("MODEL_ACTION_MODE", "json"),
        ("PGHOSTADDR", "127.0.0.1"),
        ("PGSERVICE", "other"),
        ("PGSERVICEFILE", "other"),
        ("PGOPTIONS", "-c search_path=other"),
    ],
)
def test_deployment_checks_fail_before_connection(
    monkeypatch, hosted_settings, name, value
):
    monkeypatch.setenv(name, value)
    monkeypatch.setattr(
        storage_database.psycopg,
        "connect",
        lambda *a, **kw: pytest.fail("Unexpected SQL"),
    )
    with pytest.raises(StorageConfigurationError):
        Store(Database(hosted_settings)).create_investigation(
            uuid4(), m.CreateInvestigation(complaint="Report"), "hosted_denied_002"
        )


@pytest.mark.parametrize(
    "changes",
    [
        {"hosted_react_database_host": ""},
        {"hosted_react_database_host": "elsewhere.example.com"},
        {"hosted_react_database_host": "127.0.0.1"},
        {"hosted_react_database_host": "database.local"},
        {"hosted_react_database_name": "elsewhere"},
        {"hosted_react_database_name": ""},
        {"app_origin": "http://localhost:3000"},
        {"app_origin": "https://other.vercel.app"},
        {"database_url": URL.replace("verify-full", "require")},
        {"database_url": URL.replace("verify-full", "disable")},
        {"database_url": URL.split("?")[0]},
        {"database_url": URL + "&sslmode=disable"},
        {"database_url": URL + "&host=elsewhere.example.com"},
        {"database_url": URL + "&hostaddr=127.0.0.1"},
        {"database_url": URL + "&service=elsewhere"},
        {"database_url": URL + "&options=-csearch_path=other"},
        {"database_url": URL + "&dbname=elsewhere"},
        {"database_url": URL + "&port=1234"},
        {"database_url": URL + "&sslrootcert=other"},
        {"database_url": URL.replace("sslrootcert=system", "sslrootcert=other")},
        {
            "database_url": URL.replace(
                "channel_binding=require", "channel_binding=disable"
            )
        },
        {"database_url": URL + "#fragment"},
        {"database_url": URL.replace(HOST, HOST + ":bad")},
        {"database_url": URL.replace(HOST, HOST + ":5433")},
        {"database_url": URL.replace("offline:fixture-only@", "")},
        {"database_url": URL.replace("fixture-only", "fixture%00only")},
        {"database_url": URL.replace("fixture-only", "fixture%GGonly")},
        {"database_url": URL.replace("postgresql://", "https://")},
        {"database_url": URL.replace(HOST, "127.0.0.1")},
        {"database_url": URL.replace(HOST, "elsewhere.example.com")},
        {
            "database_url": URL.replace(
                "fixture-only@", "fixture-only@other.example.com@"
            )
        },
        {"database_url": URL.replace("/supportbridge", "/elsewhere")},
        {"database_url": URL.replace("/supportbridge", "/%73upportbridge")},
        {"database_url": " " + URL},
    ],
)
def test_storage_pins_and_tls_are_fail_closed(hosted_settings, changes):
    with pytest.raises(StorageConfigurationError) as error:
        Database(replace(hosted_settings, **changes)).require_react()
    assert "fixture-only" not in str(error.value) and HOST not in str(error.value)


@pytest.mark.parametrize("schema", ["sb_local_" + "a" * 32, "other"])
def test_hosted_authorization_does_not_authorize_alternate_schemas(
    hosted_settings, schema
):
    with pytest.raises(StorageConfigurationError):
        Database(hosted_settings, schema=schema).require_react()


@pytest.mark.parametrize(
    "field", ["role_engines", "hosted_react_enabled", "support_engine"]
)
def test_public_requests_cannot_select_engines_or_authorization(field):
    with pytest.raises(ValidationError):
        m.CreateInvestigation.model_validate({"complaint": "Report", field: "react_v1"})


@pytest.fixture
def hosted_store(pg_store, hosted_settings, monkeypatch):
    # Admission uses production-shaped settings. ONLY SQL transport is redirected
    # into the test fixture's owned disposable schema; no hosted/TLS connection.
    def connect(settings=None):
        database = Database(settings or replace(hosted_settings, ai_enabled=True))
        monkeypatch.setattr(database, "transaction", pg_store.database.transaction)
        return Store(database)

    return connect


def create(store):
    owner, credential = store.create_session()
    inv = store.create_investigation(
        owner.id,
        m.CreateInvestigation(complaint="Report", ticket_id="TKT-1001"),
        "hosted_create_001",
    )
    return owner, credential, inv


@pytest.mark.postgresql
def test_captured_engines_survive_new_store_and_defaults_change(hosted_store):
    store = hosted_store()
    owner, _, inv = create(store)
    assert inv.state.role_engines == ENGINES
    settings = replace(
        store.settings,
        support_engine="custom",
        repository_engine="custom",
        reproduction_engine="custom",
        verification_engine="custom",
    )
    restarted = hosted_store(settings)
    assert restarted.specialist_engine(owner.id, inv.id, "support") == "react_v1"
    assert restarted.specialist_engine(owner.id, inv.id, "follow_up") == "react_v1"
    assert (
        restarted.specialist_engine(owner.id, inv.id, "verification_recheck")
        == "react_v1"
    )
    with pytest.raises(ExecutionDisabled):
        restarted.claim_agent_step(owner.id, inv.id, "support", "hosted_wrong_engine")
    assert (
        restarted.create_investigation(
            owner.id,
            m.CreateInvestigation(complaint="Report", ticket_id="TKT-1001"),
            "hosted_create_001",
        ).state.role_engines
        == ENGINES
    )
    other, _ = restarted.create_session()
    custom = restarted.create_investigation(
        other.id, m.CreateInvestigation(complaint="Custom"), "hosted_custom_001"
    )
    assert "role_engines" not in custom.state.model_dump()
    denied = hosted_store(replace(settings, hosted_react_enabled=False))
    assert denied.get_investigation(owner.id, inv.id).state.role_engines == ENGINES
    with pytest.raises(StorageConfigurationError):
        denied.specialist_engine(owner.id, inv.id, "support")
    assert denied.get_investigation(other.id, custom.id).state.role_engines == {}
    assert denied.specialist_engine(other.id, custom.id, "support") == "custom"


@pytest.mark.postgresql
@pytest.mark.parametrize("limit", [10, 20])
def test_concurrent_roles_share_durable_model_and_experiment_limits(
    hosted_store, limit
):
    store = hosted_store()
    store.settings = replace(store.settings, model_limit=limit)
    owner, _, inv = create(store)
    leases = [
        store.claim_agent_step(
            owner.id, inv.id, stage, "hosted_claim_" + stage, engine="react_v1"
        )
        for stage in ("support", "repository")
    ]

    def reserve(n):
        return store.reserve(
            owner.id,
            leases[n % 2],
            "model",
            f"hosted_reserve_{n:03}",
            provider="controlled",
            model="offline",
        )

    with ThreadPoolExecutor(max_workers=4) as executor:
        results = list(executor.map(reserve, range(limit + 6)))
    assert sum(r is not None for r in results) == limit
    assert hosted_store().get_investigation(owner.id, inv.id).model_call_count == limit
    for lease in leases:
        store.complete_stage(owner.id, lease, m.StageSummary())
    lease = store.claim_agent_step(
        owner.id, inv.id, "reproduction", "hosted_quote_claim", engine="react_v1"
    )

    def reserve_experiment(n):
        key = f"hosted_experiment_{n:03}"
        execution, fresh = store.begin_tool(
            owner.id,
            lease,
            "run_checkout_quote",
            {"release": "v1.0", "subtotal_cents": 8000, "discount_percent": 0},
            key,
        )
        assert fresh
        return store.reserve(
            owner.id, lease, "experiment", key, execution_id=execution.id
        )

    with ThreadPoolExecutor(max_workers=4) as executor:
        results = list(executor.map(reserve_experiment, range(12)))
    assert sum(r is not None for r in results) == 8
    assert store.get_investigation(owner.id, inv.id).experiment_count == 8


@pytest.mark.postgresql
def test_concurrent_claims_continuation_and_stale_fences(hosted_store):
    store = hosted_store()
    owner, _, inv = create(store)

    def claim(n):
        try:
            return store.claim_agent_step(
                owner.id, inv.id, "support", f"hosted_claim_{n:03}", engine="react_v1"
            )
        except Conflict:
            return None

    with ThreadPoolExecutor(max_workers=4) as executor:
        leases = [lease for lease in executor.map(claim, range(4)) if lease]
    assert len(leases) == 1
    lease = leases[0]
    active = store.get_investigation(owner.id, inv.id).state.active_steps["support"]
    store.end_agent_step(owner.id, lease, active, "Safe yield, stage incomplete")
    restarted = hosted_store()
    assert (
        restarted.claim_agent_step(
            owner.id, inv.id, "support", active, engine="react_v1"
        )
        is None
    )
    current = restarted.claim_agent_step(
        owner.id, inv.id, "support", "hosted_resume_001", engine="react_v1"
    )
    assert current.fence > lease.fence
    with pytest.raises(Conflict):
        store.reserve(
            owner.id,
            lease,
            "model",
            "hosted_stale_model",
            provider="controlled",
            model="offline",
        )
    restarted.complete_stage(owner.id, current, m.StageSummary(explanation="Resumed"))
    assert (
        hosted_store()
        .get_investigation(owner.id, inv.id)
        .state.stage_outputs["support"]
        .explanation
        == "Resumed"
    )


@pytest.mark.postgresql
def test_authorization_does_not_grant_tenant_access_or_human_approval(hosted_store):
    store = hosted_store()
    owner, _, inv = create(store)
    stranger, _ = store.create_session()
    for action in (
        lambda: store.get_investigation(stranger.id, inv.id),
        lambda: store.specialist_engine(stranger.id, inv.id, "support"),
        lambda: store.claim_agent_step(
            stranger.id, inv.id, "support", "hosted_foreign_step", engine="react_v1"
        ),
        lambda: store.decide_review(stranger.id, inv.id, "approved"),
    ):
        with pytest.raises(NotFound):
            action()
    with pytest.raises(Conflict):
        store.decide_review(owner.id, inv.id, "approved")
    disabled = hosted_store(replace(store.settings, ai_enabled=False))
    with pytest.raises(ExecutionDisabled):
        disabled.claim_agent_step(
            owner.id, inv.id, "support", "hosted_ai_disabled", engine="react_v1"
        )


@pytest.mark.anyio
@pytest.mark.postgresql
async def test_four_hosted_authorized_roles_reach_verified_human_review(
    hosted_store, repository_http, monkeypatch
):
    # Fixture HTTP serves actual checkout calculations and real pinned Git blobs
    # through controlled transports. Never contact Vercel, GitHub or a provider.
    monkeypatch.setenv("SANDBOX_API_BASE_URL", ORIGIN)
    store = hosted_store()
    reproduce = reproduction_tests.decision()

    def select(messages):
        stage = reproduction_tests.initial_context(messages)["stage"]
        if stage == "support":
            return support_tests.support_decision(messages)
        if stage == "repository":
            return repository_tests.repo_decision(messages)
        if stage == "reproduction":
            return reproduce(messages)
        return verification_tests.finish(messages)

    selected = verification_tests.VerificationAdapter(select)
    monkeypatch.setattr(workflow, "get_model_adapter", lambda: selected)
    before = app.dependency_overrides.copy()
    app.dependency_overrides[get_store] = lambda: store
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url=ORIGIN,
            headers={"Origin": ORIGIN},
        ) as client:
            session = await client.post("/svc/api/sessions")
            assert session.status_code == 200
            cookie = session.headers["set-cookie"].lower()
            assert (
                "httponly" in cookie
                and "secure" in cookie
                and "samesite=strict" in cookie
            )
            created = await client.post(
                "/svc/api/investigations",
                json={
                    "complaint": "Investigate the checkout total.",
                    "ticket_id": "TKT-1001",
                },
                headers={"Idempotency-Key": "hosted_api_create"},
            )
            assert created.status_code == 201
            inv = created.json()
            assert inv["state"]["role_engines"] == ENGINES
            path = f"/svc/api/investigations/{inv['id']}"
            for n in range(4):
                # New store per request, using captured engines and shared SQL.
                app.dependency_overrides[get_store] = hosted_store
                response = await client.post(
                    path + "/step",
                    json={},
                    headers={"Idempotency-Key": f"hosted_api_step_{n:03}"},
                )
                assert response.status_code == 200, response.text
            result = response.json()
            assert result["status"] == "awaiting_review"
            assert result["findings"]["behavior"] == "verified_regression"
            assert set(result["state"]["stage_outputs"]) == set(ENGINES)
            assert result["model_call_count"] == 10 and result["experiment_count"] == 3
            assert not selected.custom.calls
            owner = store.resolve_session(client.cookies.get("sb_session"))
            evidence, executions = store.execution_snapshot(owner.id, inv["id"])
            assertion = next(e for e in evidence if e.category == "verified_assertion")
            replay = next(
                e for e in executions if e.operation_key.endswith("_final_replay")
            )
            assert assertion.provenance["fence"] == replay.fence
            assert store.read_review(owner.id, inv["id"])["review"] is None
            assert (
                await client.post(
                    path + "/approve",
                    json={},
                    headers={"Origin": "https://other.example.com"},
                )
            ).status_code == 403
            approved = await client.post(path + "/approve", json={})
            assert approved.status_code == 200 and approved.json()["escalation_id"]
            assert (
                await client.post(path + "/approve", json={})
            ).json() == approved.json()
            assert json.loads(json.dumps(result["state"]))["role_engines"] == ENGINES
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(before)
