"""Guarded extraction: controlled models, real tools and disposable PostgreSQL."""

import asyncio
import json
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from types import SimpleNamespace

import pytest
from langchain_core.messages import HumanMessage
from psycopg.types.json import Jsonb
from pydantic import TypeAdapter, ValidationError

from backend.agents import react_runtime as runtime
from backend.agents.react_schemas import ARGUMENTS, SupportFindings
from backend.experiments.react_support.instructions import TOOL_DESCRIPTIONS
from backend.graph.execution import keep_lease
from backend.storage import models as m
from backend.storage.database import (
    Conflict,
    ExecutionDisabled,
    NotFound,
    StorageUnavailable,
)
from backend.tests import test_storage_postgres as postgres_fixtures
from backend.tests.test_react_support import (
    ControlledChat,
    adapter,
    calls,
    create,
    finish,
)

pg_store = postgres_fixtures.store


def spec():
    return runtime.NativeSpec("support", SupportFindings, ARGUMENTS, TOOL_DESCRIPTIONS)


async def invoke(store, owner, lease, key, model, **kwargs):
    return await runtime.run_specialist(
        store,
        owner.id,
        lease,
        key,
        spec=spec(),
        instructions="Investigate using permitted tools and submit typed findings.",
        deadline=kwargs.pop("deadline", runtime.InvocationDeadline()),
        adapter=adapter(model),
        **kwargs,
    )


def test_missing_engine_mapping_never_serializes_even_when_nested():
    for state in (m.WorkflowState(), m.WorkflowState(role_engines={})):
        assert state.role_engines == {}
        assert "role_engines" not in state.model_dump()
        assert "role_engines" not in json.loads(state.model_dump_json())
        assert (
            "role_engines"
            not in json.loads(TypeAdapter(list[m.WorkflowState]).dump_json([state]))[0]
        )
        assert (
            "role_engines"
            not in m.WorkflowState.model_validate_json(
                state.model_dump_json()
            ).model_dump()
        )


@pytest.mark.parametrize(
    "mapping",
    [None, [], {"follow_up": "custom"}, {"support": "auto"}, {"support": True}],
)
def test_engine_mapping_is_strict(mapping):
    with pytest.raises(ValidationError):
        m.WorkflowState(role_engines=mapping)


def test_future_mapping_round_trip_and_no_public_creation_control():
    state = m.WorkflowState(
        role_engines={"support": "react_v1", "repository": "custom"}
    )
    assert m.WorkflowState.model_validate_json(state.model_dump_json()) == state
    with pytest.raises(ValidationError):
        m.CreateInvestigation(
            complaint="A report", role_engines={"support": "react_v1"}
        )
    with pytest.raises(TypeError):
        spec().arguments["shell"] = SupportFindings
    with pytest.raises(ValueError):
        runtime.NativeSpec("repository", SupportFindings, ARGUMENTS, TOOL_DESCRIPTIONS)


@pytest.mark.parametrize(
    "values",
    [
        {"seconds": 106},
        {"seconds": True},
        {"seconds": float("inf")},
        {"cleanup_seconds": 0},
        {"cleanup_seconds": 106},
        {"finalization_seconds": -1},
        {"finalization_seconds": 95},
    ],
)
def test_deadline_requires_finite_bounded_window_and_headroom(values):
    with pytest.raises(ValueError):
        runtime.InvocationDeadline(**values)


@pytest.mark.anyio
@pytest.mark.parametrize("invalid_mode", [True, False])
async def test_native_runtime_refuses_json_mode_and_sdk_retries(invalid_mode):
    selected = adapter(ControlledChat(decide=lambda _: finish([])))
    if invalid_mode:
        selected.settings = replace(selected.settings, action_mode="json")
    else:
        selected.client = SimpleNamespace(max_retries=1)
    with pytest.raises(runtime.RuntimeFailure, match="native_mode|retries"):
        await runtime.run_specialist(
            None,
            None,
            None,
            "runtime_mode_001",
            spec=spec(),
            instructions="Inspect",
            deadline=runtime.InvocationDeadline(),
            adapter=selected,
        )


@pytest.mark.anyio
async def test_deadline_interruption_is_not_misreported_as_a_safe_yield(monkeypatch):
    async def blocked(*args, **kwargs):
        await asyncio.sleep(5)

    monkeypatch.setattr(runtime, "call_store", blocked)
    with pytest.raises(runtime.RuntimeFailure, match="runtime_deadline_interrupted"):
        await runtime.run_specialist(
            None,
            None,
            SimpleNamespace(stage="support", investigation_id="unused"),
            "runtime_deadline_001",
            spec=spec(),
            instructions="Inspect",
            deadline=runtime.InvocationDeadline(seconds=0.1, cleanup_seconds=0.05),
            adapter=adapter(ControlledChat(decide=lambda _: finish([]))),
        )


@pytest.mark.anyio
@pytest.mark.postgresql
async def test_runtime_yields_and_resumes_without_owning_lifecycle(
    pg_store, monkeypatch
):
    owner, inv = create(pg_store)
    key = "runtime_first_001"
    lease = pg_store.claim_agent_step(owner.id, inv.id, "support", key)
    elapsed = [0]
    monkeypatch.setattr(
        runtime,
        "time",
        SimpleNamespace(monotonic=lambda: time.monotonic() + elapsed[0]),
    )

    def lookup(messages):
        elapsed[0] = 50
        return calls(("get_support_ticket", {"ticket_id": "TKT-1001"}))

    model = ControlledChat(decide=lookup)
    async with keep_lease(pg_store, owner.id, lease):
        result = await invoke(pg_store, owner, lease, key, model)
    assert result.outcome == "yielded" and result.reason == "deadline_before_model"
    assert result.findings is None and len(result.calls) == 1
    current = pg_store.get_investigation(owner.id, inv.id)
    assert current.state.agent_steps[key] == "pending"
    assert not current.state.stage_outputs and current.model_call_count == 1
    assert current.stages[0].fence == lease.fence
    pg_store.end_agent_step(owner.id, lease, key, "Yielded with recorded evidence")
    assert pg_store.get_investigation(owner.id, inv.id).status == "awaiting_stage"
    assert pg_store.claim_agent_step(owner.id, inv.id, "support", key) is None
    with pytest.raises(runtime.RuntimeFailure, match="active_caller_receipt"):
        await invoke(pg_store, owner, lease, key, model)

    elapsed[0] = 0
    next_key = "runtime_resume_001"
    next_lease = pg_store.claim_agent_step(owner.id, inv.id, "support", next_key)
    assert next_lease.fence > lease.fence
    # A new turn must not relabel an already ended yield as an interrupted key.
    assert (
        pg_store.get_investigation(owner.id, inv.id).state.agent_steps[key]
        == "completed"
    )
    assert pg_store.claim_agent_step(owner.id, inv.id, "support", key) is None

    def complete(messages):
        context = json.loads(
            next(m.content for m in messages if isinstance(m, HumanMessage))
        )
        assert context["remaining_model_calls"] == 9 and context["evidence"]
        return finish([], evidence_ids=[e["evidence_id"] for e in context["evidence"]])

    resumed = await invoke(
        pg_store, owner, next_lease, next_key, ControlledChat(decide=complete)
    )
    assert resumed.outcome == "completed" and resumed.evidence_ids
    assert not pg_store.get_investigation(owner.id, inv.id).state.stage_outputs
    pg_store.complete_stage(
        owner.id,
        next_lease,
        m.StageSummary(
            explanation=resumed.findings.summary,
            evidence_ids=resumed.evidence_ids,
            details=resumed.findings.model_dump(mode="json"),
        ),
    )
    pg_store.end_agent_step(owner.id, next_lease, next_key, resumed.findings.summary)
    evidence, tools = pg_store.execution_snapshot(owner.id, inv.id)
    assert len(tools) == 1 and evidence
    with pytest.raises(Conflict):
        pg_store.append_event(owner.id, lease, "error", {"detail": "stale"})
    with pg_store.database.transaction() as c:
        raw = c.execute(
            "SELECT state FROM sb_investigations WHERE id=%s", (inv.id,)
        ).fetchone()
    assert "role_engines" not in raw["state"]


@pytest.mark.anyio
@pytest.mark.postgresql
@pytest.mark.parametrize("before_model", [True, False])
async def test_deadline_yield_has_no_partially_dispatched_batch(
    pg_store, monkeypatch, before_model
):
    owner, inv = create(pg_store)
    key = "runtime_deadline_001"
    lease = pg_store.claim_agent_step(owner.id, inv.id, "support", key)
    elapsed = [0]
    monkeypatch.setattr(
        runtime,
        "time",
        SimpleNamespace(monotonic=lambda: time.monotonic() + elapsed[0]),
    )

    def batch(messages):
        elapsed[0] = 87
        return calls(
            ("get_support_ticket", {"ticket_id": "TKT-1001"}),
            ("get_policy_document", {"document_id": "POL-100"}),
        )

    model = ControlledChat(decide=batch)
    deadline = (
        runtime.InvocationDeadline(seconds=30, cleanup_seconds=5)
        if before_model
        else runtime.InvocationDeadline()
    )
    result = await invoke(pg_store, owner, lease, key, model, deadline=deadline)
    assert result.outcome == "yielded" and result.findings is None
    assert len(result.calls) == (0 if before_model else 1)
    assert pg_store.execution_snapshot(owner.id, inv.id) == ((), ())
    pg_store.end_agent_step(owner.id, lease, key, "Safe yield without tool dispatch")


@pytest.mark.anyio
@pytest.mark.postgresql
@pytest.mark.parametrize("cleanup_failure", [False, True])
async def test_external_cancellation_is_unknown_not_yield(
    pg_store, monkeypatch, cleanup_failure
):
    owner, inv = create(pg_store)
    key = "runtime_cancel_001"
    lease = pg_store.claim_agent_step(owner.id, inv.id, "support", key)
    if cleanup_failure:

        def failed(*args, **kwargs):
            raise StorageUnavailable("Unavailable")

        monkeypatch.setattr(pg_store, "record_usage", failed)
    started, journal = asyncio.Event(), []

    def audit(records):
        journal[:] = records
        if records and records[-1]["outcome"] == "started":
            started.set()

    model = ControlledChat(decide=lambda _: finish([]), delay=5)
    task = asyncio.create_task(invoke(pg_store, owner, lease, key, model, audit=audit))
    await asyncio.wait_for(started.wait(), 5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert journal[-1]["outcome"] == "unknown"
    current = pg_store.get_investigation(owner.id, inv.id)
    assert current.model_call_count == 1 and not current.state.stage_outputs
    assert current.state.agent_steps[key] == "pending"
    with pg_store.database.transaction() as c:
        usage = c.execute("SELECT outcome FROM sb_usage_reservations").fetchall()
    assert [r["outcome"] for r in usage] == [
        "reserved" if cleanup_failure else "unknown"
    ]
    with pytest.raises(Conflict):
        pg_store.claim_agent_step(owner.id, inv.id, "support", "runtime_other_001")


@pytest.mark.anyio
@pytest.mark.postgresql
async def test_interrupted_tool_is_not_replayed_on_fresh_context(pg_store, monkeypatch):
    from backend.storage import execution

    owner, inv = create(pg_store)
    key = "runtime_tool_cancel_001"
    lease = pg_store.claim_agent_step(owner.id, inv.id, "support", key)
    started = asyncio.Event()

    async def interrupted(ticket_id):
        started.set()
        await asyncio.sleep(60)

    monkeypatch.setitem(execution.READ_TOOLS, "get_support_ticket", interrupted)
    model = ControlledChat(
        decide=lambda _: calls(("get_support_ticket", {"ticket_id": "TKT-1001"}))
    )
    task = asyncio.create_task(invoke(pg_store, owner, lease, key, model))
    await asyncio.wait_for(started.wait(), 5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    with pg_store.database.transaction() as c:
        c.execute(
            "UPDATE sb_stage_executions SET "
            "expires_at=clock_timestamp()-interval '1 second'"
        )
    with pytest.raises(Conflict):
        pg_store.claim_agent_step(owner.id, inv.id, "support", key)
    new_key = "runtime_tool_resume_001"
    fresh = pg_store.claim_agent_step(owner.id, inv.id, "support", new_key)

    def decide(messages):
        context = json.loads(
            next(m.content for m in messages if isinstance(m, HumanMessage))
        )
        assert (
            context["interrupted_actions"][0]["status"]
            == "uncertain_do_not_assume_success"
        )
        assert context["remaining_model_calls"] == 9
        return finish([], limitations=["Prior ticket lookup is uncertain."])

    result = await invoke(
        pg_store, owner, fresh, new_key, ControlledChat(decide=decide)
    )
    assert result.outcome == "completed"
    assert len(pg_store.execution_snapshot(owner.id, inv.id)[1]) == 1
    assert pg_store.get_investigation(owner.id, inv.id).model_call_count == 2


@pytest.mark.anyio
@pytest.mark.postgresql
async def test_runtime_foreign_owner_and_stale_fence_cannot_reserve(pg_store):
    owner, inv = create(pg_store)
    key = "runtime_own_001"
    lease = pg_store.claim_agent_step(owner.id, inv.id, "support", key)
    stranger, _ = pg_store.create_session()
    model = ControlledChat(decide=lambda _: finish([]))
    with pytest.raises(NotFound):
        await invoke(pg_store, stranger, lease, key, model)
    with pg_store.database.transaction() as c:
        c.execute(
            "UPDATE sb_stage_executions SET "
            "expires_at=clock_timestamp()-interval '1 second'"
        )
    with pytest.raises(Conflict):
        await invoke(pg_store, owner, lease, key, model)
    assert not model.seen
    assert pg_store.get_investigation(owner.id, inv.id).model_call_count == 0


@pytest.mark.postgresql
def test_custom_rollback_preserves_mapping_without_executing_it(pg_store):
    owner, inv = create(pg_store)
    mapping = {"support": "react_v1", "repository": "custom"}
    with pg_store.database.transaction() as c:
        raw = c.execute(
            "SELECT state FROM sb_investigations WHERE id=%s", (inv.id,)
        ).fetchone()["state"]
        raw["role_engines"] = mapping
        c.execute(
            "UPDATE sb_investigations SET state=%s WHERE id=%s", (Jsonb(raw), inv.id)
        )
    assert pg_store.get_investigation(owner.id, inv.id).state.role_engines == mapping
    with pytest.raises(ExecutionDisabled):
        pg_store.claim_agent_step(owner.id, inv.id, "support", "runtime_pinned_001")
    lease = pg_store.claim_agent_step(
        owner.id, inv.id, "repository", "runtime_custom_001"
    )
    pg_store.end_agent_step(owner.id, lease, "runtime_custom_001", "Custom progress")
    with pg_store.database.transaction() as c:
        state = c.execute(
            "SELECT state FROM sb_investigations WHERE id=%s", (inv.id,)
        ).fetchone()["state"]
    assert state["role_engines"] == mapping


@pytest.mark.postgresql
def test_shared_concurrent_model_reservations_stop_at_twenty(pg_store):
    pg_store.settings = replace(pg_store.settings, model_limit=20)
    owner, inv = create(pg_store)
    support = pg_store.claim_agent_step(
        owner.id, inv.id, "support", "runtime_parallel_s"
    )
    repository = pg_store.claim_agent_step(
        owner.id, inv.id, "repository", "runtime_parallel_r"
    )

    def reserve(n):
        return pg_store.reserve(
            owner.id,
            support if n % 2 else repository,
            "model",
            f"runtime_reserve_{n:03}",
            provider="gemini",
            model="offline-only",
        )

    with ThreadPoolExecutor(max_workers=4) as executor:
        reservations = list(executor.map(reserve, range(28)))
    assert sum(r is not None for r in reservations) == 20
    assert pg_store.get_investigation(owner.id, inv.id).model_call_count == 20
