"""Actual /step integration with controlled LLMs and isolated PostgreSQL."""

import asyncio
import json
import multiprocessing
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from langchain_core.messages import HumanMessage

from backend.agents import react_runtime
from backend.graph import workflow
from backend.main import app
from backend.storage import database as storage_database
from backend.storage import models as m
from backend.storage.database import (
    Database,
    ExecutionDisabled,
    Settings,
    StorageConfigurationError,
    StorageUnavailable,
)
from backend.storage.migrate import migrate
from backend.storage.repository import Store
from backend.storage.router import get_store
from backend.tests import test_storage_postgres as postgres_fixtures
from backend.tests.test_agents_postgres import ControlledModel
from backend.tests.test_agents_postgres import backend_http as backend_http  # noqa: F401
from backend.tests.test_react_support import (
    ControlledChat,
    adapter,
    calls,
    finish,
    observations,
)

pg_store = postgres_fixtures.store


@pytest.fixture
def local_store(pg_store):
    settings = replace(pg_store.settings, support_engine="react_v1")
    with Database.local_evaluation(settings) as database:
        migrate(database)
        yield Store(database)


def support_decision(messages):
    seen = observations(messages)
    if not seen:
        return calls(
            ("get_support_ticket", {"ticket_id": "TKT-1001"}),
            ("get_policy_document", {"document_id": "POL-100"}),
            ("get_policy_document", {"document_id": "POL-110"}),
        )
    if len(seen) == 3:
        return calls(
            ("get_order_payment_events", {"order_id": "ORD-4101"}),
            ("search_support_tickets", {"query": "checkout", "limit": 2}),
            ("search_policy_documents", {"query": "promotion", "limit": 1}),
        )
    return finish(messages)


def resume_from_originals(messages):
    context = json.loads(
        next(m.content for m in messages if isinstance(m, HumanMessage))
    )
    assert context["remaining_model_calls"] == 9
    return finish(
        [],
        evidence_ids=[e["evidence_id"] for e in context["evidence"]],
        summary="The recorded ticket remains available after restart.",
        hypotheses=["Further investigation needs additional evidence."],
    )


def restarted_backend(database, credential, investigation_id, sender):
    async def run():
        store = Store(database)
        app.dependency_overrides[get_store] = lambda: store
        from backend.graph import workflow

        workflow.get_model_adapter = lambda: MixedAdapter(resume_from_originals)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url=store.settings.app_origin,
            headers={"Origin": store.settings.app_origin},
        ) as client:
            client.cookies.set("sb_session", credential, path="/svc/api")
            response = await client.post(
                f"/svc/api/investigations/{investigation_id}/step",
                headers={"Idempotency-Key": "phase2_resume_001"},
                json={},
            )
            sender.send({"status": response.status_code, "state": response.json()})

    try:
        asyncio.run(run())
    except Exception:
        sender.send({"status": 0, "error": "controlled_restart_failed"})
    finally:
        sender.close()


class MixedAdapter:
    def __init__(self, decide=support_decision):
        selected = adapter(ControlledChat(decide=decide))
        self.client, self.settings = selected.client, selected.settings
        self.custom = ControlledModel()

    async def propose(self, *args):
        return await self.custom.propose(*args)


@pytest.fixture
async def api(local_store, monkeypatch):
    selected = [MixedAdapter()]
    monkeypatch.setattr(workflow, "get_model_adapter", lambda: selected[0])
    before = app.dependency_overrides.copy()
    app.dependency_overrides[get_store] = lambda: local_store
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url=local_store.settings.app_origin,
            headers={"Origin": local_store.settings.app_origin},
        ) as client:
            assert (await client.post("/svc/api/sessions")).status_code == 200
            yield SimpleNamespace(client=client, selected=selected, store=local_store)
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(before)


async def create(api):
    response = await api.client.post(
        "/svc/api/investigations",
        headers={"Idempotency-Key": "phase2_create_001"},
        json={
            "complaint": "Investigate the reported checkout amount.",
            "ticket_id": "TKT-1001",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def step(api, inv, key="phase2_step_001", **body):
    return await api.client.post(
        f"/svc/api/investigations/{inv['id']}/step",
        headers={"Idempotency-Key": key},
        json=body,
    )


@pytest.mark.parametrize(
    "url",
    [
        "postgresql://unused:private@remote.invalid:5432/db?sslmode=require",
        "postgresql://unused@localhost:5432/db",
        "postgresql://unused@127.0.0.1:5432/db?host=remote.invalid",
        "postgresql://unused@127.0.0.1:private/db",
    ],
)
def test_local_gate_rejects_other_targets_before_connecting(monkeypatch, url):
    def forbidden(*args, **kwargs):
        pytest.fail("Gate must reject before SQL connection")

    monkeypatch.setattr(storage_database.psycopg, "connect", forbidden)
    settings = Settings(
        url, app_origin="http://localhost:3000", support_engine="react_v1"
    )
    with pytest.raises(StorageConfigurationError) as error:
        with Database.local_evaluation(settings):
            pass
    assert "private" not in str(error.value)


@pytest.mark.parametrize("marker", ["VERCEL", "VERCEL_ENV"])
def test_hosted_environment_cannot_enable_local_factory(monkeypatch, marker):
    monkeypatch.setenv(marker, "1")
    settings = Settings(
        "postgresql://unused@127.0.0.1:5432/db", app_origin="http://localhost:3000"
    )
    with pytest.raises(StorageConfigurationError):
        with Database.local_evaluation(settings):
            pytest.fail("Hosted gate accepted")


def test_config_alone_cannot_write_mappings_to_normal_storage(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Unauthenticated storage must not connect")

    monkeypatch.setattr(storage_database.psycopg, "connect", forbidden)
    settings = Settings(
        "postgresql://unused@127.0.0.1:5432/db",
        app_origin="http://localhost:3000",
        support_engine="react_v1",
    )
    for schema in ("public", "sb_local_" + uuid4().hex):
        store = Store(Database(settings, schema=schema))
        with pytest.raises(StorageConfigurationError):
            store.create_investigation(
                uuid4(), m.CreateInvestigation(complaint="Report"), "gate_create_001"
            )


@pytest.mark.anyio
@pytest.mark.postgresql
async def test_support_via_step_and_three_custom_downstream_agents(api, backend_http):
    inv = await create(api)
    assert inv["state"]["role_engines"] == {
        "support": "react_v1",
        "repository": "custom",
        "reproduction": "custom",
        "verification": "custom",
    }
    result = await step(api, inv)
    assert result.status_code == 200, result.text
    state = result.json()
    assert set(state["state"]["stage_outputs"]) == {"support"}
    assert state["model_call_count"] == 3 and state["model_call_limit"] == 10
    assert state["experiment_count"] == 0 and state["experiment_limit"] == 8
    assert state["state"]["agent_steps"]["phase2_step_001"] == "completed"
    native = api.selected[0].client
    assert len(native.seen) == 3 and not api.selected[0].custom.calls
    for n in range(10):
        if state["findings"]:
            break
        response = await step(api, inv, f"phase2_downstream_{n:03}")
        assert response.status_code == 200, response.text
        state = response.json()
    assert state["findings"]["behavior"] == "verified_regression"
    assert state["status"] == "awaiting_review"
    assert state["experiment_count"] == 3
    assert (
        state["model_call_count"]
        == len(native.seen) + len(api.selected[0].custom.calls)
        == 9
    )
    assert len(native.seen) == 3
    assert {schema for schema, _ in api.selected[0].custom.calls} == {
        "RepositoryDecision",
        "ReproductionDecision",
        "VerificationDecision",
    }
    events = (
        await api.client.get(f"/svc/api/investigations/{inv['id']}/events?limit=100")
    ).json()["events"]
    assert {e["tool_name"] for e in events if e["event_type"] == "tool_result"} >= {
        "search_support_tickets",
        "get_support_ticket",
        "search_policy_documents",
        "get_policy_document",
        "get_order_payment_events",
    }


@pytest.mark.anyio
@pytest.mark.postgresql
@pytest.mark.parametrize("field", ["engine", "role_engines", "model_call_limit"])
async def test_public_requests_cannot_select_engines_or_budgets(api, field):
    response = await api.client.post(
        "/svc/api/investigations",
        headers={"Idempotency-Key": "phase2_forbidden_001"},
        json={"complaint": "Report", field: "custom"},
    )
    assert response.status_code == 422
    inv = await create(api)
    assert (await step(api, inv, **{field: "custom"})).status_code == 422
    assert not api.selected[0].client.seen


@pytest.mark.anyio
@pytest.mark.postgresql
async def test_clean_yield_restart_idempotency_and_captured_engine(api, monkeypatch):
    elapsed = [0]
    monkeypatch.setattr(
        react_runtime,
        "time",
        SimpleNamespace(monotonic=lambda: time.monotonic() + elapsed[0]),
    )

    def lookup(messages):
        elapsed[0] = 50
        return calls(("get_support_ticket", {"ticket_id": "TKT-1001"}))

    api.selected[0] = MixedAdapter(lookup)
    inv = await create(api)
    first = await step(api, inv)
    assert first.status_code == 200
    state = first.json()
    assert state["status"] == "awaiting_stage" and not state["state"]["stage_outputs"]
    assert state["model_call_count"] == 1
    assert (await step(api, inv)).json()["model_call_count"] == 1
    elapsed[0] = 0
    fresh = Store(api.store.database.local_reconnect())
    fresh.settings = replace(fresh.settings, support_engine="custom")
    app.dependency_overrides[get_store] = lambda: fresh

    fresh.database.settings = replace(fresh.database.settings, support_engine="custom")
    context = multiprocessing.get_context("spawn")
    receiver, sender = context.Pipe(duplex=False)
    process = context.Process(
        target=restarted_backend,
        args=(fresh.database, api.client.cookies.get("sb_session"), inv["id"], sender),
    )
    process.start()
    sender.close()
    try:
        assert await asyncio.to_thread(receiver.poll, 30), (
            "Restarted backend did not finish"
        )
        result = receiver.recv()
        assert result["status"] == 200, result
        resumed = result["state"]
    finally:
        receiver.close()
        await asyncio.to_thread(process.join, 10)
        if process.is_alive():
            process.terminate()
            await asyncio.to_thread(process.join, 5)
    assert process.exitcode == 0
    assert "support" in resumed["state"]["stage_outputs"]
    assert resumed["model_call_count"] == 2 and not api.selected[0].custom.calls
    owner = fresh.resolve_session(api.client.cookies.get("sb_session"))
    assert len(fresh.execution_snapshot(owner.id, inv["id"])[1]) == 1
    # A fresh connection without evaluation authorization is rollback/read-only:
    # it can read state but cannot choose a different engine for unfinished work.
    ordinary = Store(Database(fresh.settings, schema=fresh.database.schema))
    assert (
        ordinary.get_investigation(owner.id, inv["id"]).state.role_engines["support"]
        == "react_v1"
    )


@pytest.mark.anyio
@pytest.mark.postgresql
@pytest.mark.parametrize("failure", ["category", "unseen", "schema", "forbidden_batch"])
async def test_invalid_findings_and_batches_never_complete_or_retry(api, failure):
    def decide(messages):
        seen = observations(messages)
        if failure == "forbidden_batch":
            return calls(
                ("get_support_ticket", {"ticket_id": "TKT-1001"}),
                ("shell", {"command": "write source"}),
            )
        if not seen:
            return calls(("get_support_ticket", {"ticket_id": "TKT-1001"}))
        if failure == "category":
            return finish(messages, policy_evidence_ids=seen[0]["evidence_ids"])
        if failure == "unseen":
            return finish(messages, evidence_ids=[str(uuid4())])
        return calls(("SupportFindings", {"summary": "PRIVATE_INVALID_FINAL"}))

    api.selected[0] = MixedAdapter(decide)
    inv = await create(api)
    response = await step(api, inv)
    assert response.status_code == 200, response.text
    state = response.json()
    assert not state["state"]["stage_outputs"] and state["findings"] is None
    assert state["model_call_count"] == (1 if failure == "forbidden_batch" else 2)
    assert (await step(api, inv)).json()["model_call_count"] == state[
        "model_call_count"
    ]
    events = (
        await api.client.get(f"/svc/api/investigations/{inv['id']}/events?limit=100")
    ).json()
    assert any(e["event_type"] == "error" for e in events["events"])
    assert "PRIVATE_INVALID_FINAL" not in json.dumps(events)


@pytest.mark.anyio
@pytest.mark.postgresql
async def test_lost_response_after_atomic_handoff_is_not_reexecuted(api, monkeypatch):
    original = api.store.complete_stage

    def lost(*args, **kwargs):
        original(*args, **kwargs)
        raise StorageUnavailable("Simulated lost response after commit")

    monkeypatch.setattr(api.store, "complete_stage", lost)
    inv = await create(api)
    assert (await step(api, inv)).status_code == 503
    assert len(api.selected[0].client.seen) == 3
    retry = await step(api, inv)
    assert retry.status_code == 200
    assert retry.json()["state"]["agent_steps"]["phase2_step_001"] == "completed"
    assert len(api.selected[0].client.seen) == 3


@pytest.mark.anyio
@pytest.mark.postgresql
@pytest.mark.parametrize("kind", ["model", "tool"])
async def test_cancelled_step_stays_pending_until_explicit_recovery(
    api, monkeypatch, kind
):
    ready = asyncio.Event()
    if kind == "model":

        class BlockingChat(ControlledChat):
            async def _agenerate(self, *args, **kwargs):
                ready.set()
                await asyncio.sleep(60)

        api.selected[0].client = BlockingChat(decide=lambda _: finish([]))
    else:
        from backend.storage import execution

        async def blocked(ticket_id):
            ready.set()
            await asyncio.sleep(60)

        monkeypatch.setitem(execution.READ_TOOLS, "get_support_ticket", blocked)
        api.selected[0] = MixedAdapter(
            lambda _: calls(("get_support_ticket", {"ticket_id": "TKT-1001"}))
        )
    inv = await create(api)
    task = asyncio.create_task(step(api, inv))
    await asyncio.wait_for(ready.wait(), 5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert (await step(api, inv, "phase2_competing_001")).status_code == 409
    current = (await api.client.get(f"/svc/api/investigations/{inv['id']}")).json()
    assert current["state"]["agent_steps"]["phase2_step_001"] == "pending"
    assert current["model_call_count"] == 1
    with api.store.database.transaction() as c:
        c.execute(
            "UPDATE sb_stage_executions SET "
            "expires_at=clock_timestamp()-interval '1 second' "
            "WHERE investigation_id=%s",
            (inv["id"],),
        )
    assert (await step(api, inv)).status_code == 409

    def recovered(messages):
        context = json.loads(
            next(m.content for m in messages if isinstance(m, HumanMessage))
        )
        assert context["interrupted_step_count"] == 1
        if kind == "tool":
            assert context["interrupted_actions"]
        return finish([], limitations=["Interrupted observations remain uncertain."])

    api.selected[0] = MixedAdapter(recovered)
    response = await step(api, inv, "phase2_recover_001")
    assert response.status_code == 200, response.text
    assert response.json()["model_call_count"] == 2
    assert "support" in response.json()["state"]["stage_outputs"]


@pytest.mark.postgresql
@pytest.mark.parametrize("limit", [10, 20])
def test_local_support_and_repository_share_atomic_model_ceiling(local_store, limit):
    local_store.settings = replace(local_store.settings, model_limit=limit)
    owner, _ = local_store.create_session()
    inv = local_store.create_investigation(
        owner.id, m.CreateInvestigation(complaint="Report"), "phase2_budget_create"
    )
    support = local_store.claim_agent_step(
        owner.id, inv.id, "support", "phase2_budget_s", engine="react_v1"
    )
    repository = local_store.claim_agent_step(
        owner.id, inv.id, "repository", "phase2_budget_r"
    )

    def reserve(n):
        return local_store.reserve(
            owner.id,
            support if n % 2 else repository,
            "model",
            f"phase2_reserve_{n:03}",
            provider="test",
            model="controlled",
        )

    with ThreadPoolExecutor(max_workers=4) as executor:
        results = list(executor.map(reserve, range(limit + 8)))
    assert sum(x is not None for x in results) == limit
    assert local_store.get_investigation(owner.id, inv.id).model_call_count == limit


@pytest.mark.postgresql
def test_custom_only_rollback_refuses_pinned_support_and_scope_revocation(local_store):
    owner, _ = local_store.create_session()
    inv = local_store.create_investigation(
        owner.id, m.CreateInvestigation(complaint="Report"), "phase2_rollback_create"
    )
    with pytest.raises(ExecutionDisabled):
        local_store.claim_agent_step(
            owner.id, inv.id, "support", "phase2_rollback_step"
        )
    ordinary = Store(Database(local_store.settings, schema=local_store.database.schema))
    assert ordinary.get_investigation(owner.id, inv.id).state.role_engines
    with pytest.raises(StorageConfigurationError):
        ordinary.specialist_engine(owner.id, inv.id, "support")


@pytest.mark.anyio
@pytest.mark.postgresql
async def test_creation_capture_is_idempotent_and_custom_stays_default(api):
    first = await create(api)
    api.store.settings = replace(api.store.settings, support_engine="custom")
    again = await create(api)
    assert (
        again["id"] == first["id"]
        and again["state"]["role_engines"] == first["state"]["role_engines"]
    )
    owner, _ = api.store.create_session()
    new = api.store.create_investigation(
        owner.id, m.CreateInvestigation(complaint="New report"), "phase2_custom_create"
    )
    assert "role_engines" not in new.state.model_dump()
    with api.store.database.transaction() as connection:
        raw = connection.execute(
            "SELECT state FROM sb_investigations WHERE id=%s", (new.id,)
        ).fetchone()
    assert "role_engines" not in raw["state"]


@pytest.mark.anyio
@pytest.mark.postgresql
async def test_exhausted_budget_cannot_make_another_native_request(api):
    api.store.settings = replace(api.store.settings, model_limit=1)
    api.selected[0] = MixedAdapter(
        lambda _: calls(("get_support_ticket", {"ticket_id": "TKT-1001"}))
    )
    inv = await create(api)
    response = await step(api, inv)
    assert response.status_code == 200, response.text
    state = response.json()
    assert state["model_call_count"] == len(api.selected[0].client.seen) == 1
    assert not state["state"]["stage_outputs"]
    assert state["findings"]["behavior"] == "insufficient_evidence"
    assert state["status"] == "completed"


@pytest.mark.anyio
@pytest.mark.postgresql
async def test_provider_failure_is_not_yield_and_retry_cannot_spend_again(api):
    def broken(messages):
        raise RuntimeError("PRIVATE_PROVIDER_FAILURE")

    api.selected[0] = MixedAdapter(broken)
    inv = await create(api)
    response = await step(api, inv)
    assert response.status_code == 503 and "PRIVATE" not in response.text
    assert (await step(api, inv)).status_code == 409
    state = (await api.client.get(f"/svc/api/investigations/{inv['id']}")).json()
    assert state["model_call_count"] == 1 and not state["state"]["stage_outputs"]
    assert state["state"]["agent_steps"]["phase2_step_001"] == "pending"
    events = (
        await api.client.get(f"/svc/api/investigations/{inv['id']}/events?limit=100")
    ).json()
    assert "PRIVATE_PROVIDER_FAILURE" not in json.dumps(events)
    assert not any(
        e["payload"].get("execution_outcome") == "yielded" for e in events["events"]
    )


@pytest.mark.anyio
@pytest.mark.postgresql
async def test_json_mode_does_not_silently_select_custom_engine(api):
    api.selected[0].settings = replace(api.selected[0].settings, action_mode="json")
    inv = await create(api)
    response = await step(api, inv)
    assert response.status_code == 200
    assert not response.json()["state"]["stage_outputs"]
    assert response.json()["model_call_count"] == 0
    assert not api.selected[0].client.seen and not api.selected[0].custom.calls


@pytest.mark.anyio
@pytest.mark.postgresql
async def test_foreign_session_cannot_execute_or_read_native_handoff(api):
    inv = await create(api)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url=api.store.settings.app_origin,
        headers={"Origin": api.store.settings.app_origin},
    ) as stranger:
        assert (await stranger.post("/svc/api/sessions")).status_code == 200
        path = f"/svc/api/investigations/{inv['id']}"
        assert (await stranger.get(path)).status_code == 404
        assert (
            await stranger.post(
                path + "/step", headers={"Idempotency-Key": "phase2_foreign_step"}
            )
        ).status_code == 404
    assert not api.selected[0].client.seen


@pytest.mark.anyio
@pytest.mark.postgresql
async def test_only_one_live_native_stage_invocation_can_reserve(api):
    ready, release = asyncio.Event(), asyncio.Event()

    class HeldChat(ControlledChat):
        async def _agenerate(self, *args, **kwargs):
            ready.set()
            await release.wait()
            return await super()._agenerate(*args, **kwargs)

    api.selected[0].client = HeldChat(decide=lambda _: finish([]))
    inv = await create(api)
    first = asyncio.create_task(step(api, inv))
    await asyncio.wait_for(ready.wait(), 5)
    try:
        assert (await step(api, inv, "phase2_second_live")).status_code == 409
    finally:
        release.set()
    assert (await first).status_code == 200
    state = (await api.client.get(f"/svc/api/investigations/{inv['id']}")).json()
    assert state["model_call_count"] == 1


@pytest.mark.postgresql
def test_local_scope_is_revoked_and_owned_schema_removed(pg_store):
    with Database.local_evaluation(pg_store.settings) as database:
        clone = database.local_reconnect()
        schema = database.schema
        clone.require_local_react()
    with pytest.raises(StorageConfigurationError):
        clone.require_local_react()
    with pg_store.database.transaction() as connection:
        assert (
            connection.execute(
                "SELECT 1 FROM pg_namespace WHERE nspname=%s", (schema,)
            ).fetchone()
            is None
        )


def test_normal_api_store_cannot_enable_writer_from_environment(monkeypatch):
    from backend.storage.router import get_store

    monkeypatch.setenv("DATABASE_URL", "postgresql://unused@127.0.0.1:5432/db")
    monkeypatch.setenv("PUBLIC_APP_ORIGIN", "http://localhost:3000")
    monkeypatch.setenv("SUPPORT_SPECIALIST_ENGINE", "react_v1")

    def forbidden(*args, **kwargs):
        pytest.fail("Ordinary API storage must reject before SQL")

    monkeypatch.setattr(storage_database.psycopg, "connect", forbidden)
    with pytest.raises(StorageConfigurationError):
        get_store().create_investigation(
            uuid4(), m.CreateInvestigation(complaint="Report"), "phase2_no_public"
        )
