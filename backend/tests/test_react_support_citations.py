"""Strict citation combinations through the real framework and PostgreSQL boundary."""

import hashlib
import json
from uuid import UUID, uuid4

import pytest
from langchain_core.messages import ToolMessage

from backend.experiments.react_support.agent import (
    CitationCategoryFailure,
    PrototypeFailure,
    SupportBoundary,
    run_support,
)
from backend.experiments.react_support.schemas import SupportFindings
from backend.providers.model_factory import ModelAdapter, ProviderSettings
from backend.storage import models as m
from backend.storage.database import NotFound
from backend.storage.execution import ExecutionContext
from backend.tests import test_storage_postgres as postgres_fixtures
from backend.tests.test_react_support import ControlledChat, adapter, calls, finish

pg_store = postgres_fixtures.store


def final_model(general, policy):
    def decide(messages):
        observations = [m for m in messages if isinstance(m, ToolMessage)]
        if not observations:
            return calls(
                ("get_support_ticket", {"ticket_id": "TKT-1001"}),
                ("get_order_payment_events", {"order_id": "ORD-4101"}),
                (
                    "search_policy_documents",
                    {"query": "promotion discount", "limit": 3},
                ),
            )
        records = [
            e
            for message in observations
            for e in json.loads(message.content)["evidence"]
        ]
        return finish(
            messages,
            evidence_ids=general(records),
            policy_evidence_ids=policy(records),
        )

    return ControlledChat(decide=decide)


def ids(records, category=None):
    return [
        r["evidence_id"]
        for r in records
        if category is None or r["category"] == category
    ]


def create(store):
    owner, _ = store.create_session()
    inv = store.create_investigation(
        owner.id,
        m.CreateInvestigation(complaint="Investigate the recorded evidence."),
        "cite_create_001",
    )
    return owner, inv


@pytest.mark.anyio
@pytest.mark.postgresql
@pytest.mark.parametrize(
    "combination", ["mixed", "separate", "overlap", "policy_only", "general_only"]
)
async def test_valid_general_and_policy_combinations_are_preserved(
    pg_store, combination
):
    def general(records):
        if combination == "policy_only":
            return []
        if combination == "separate":
            return [
                r["evidence_id"] for r in records if r["category"] != "policy_section"
            ]
        return ids(records)

    def policy(records):
        if combination == "general_only":
            return []
        result = ids(records, "policy_section")
        return result[:1] if combination == "mixed" else result

    owner, inv = create(pg_store)
    model = final_model(general, policy)
    result = await run_support(
        pg_store, owner.id, inv.id, "cite_valid_001", adapter=adapter(model)
    )
    assert result.outcome == "completed", result.error
    current = pg_store.get_investigation(owner.id, inv.id)
    evidence, executions = pg_store.execution_snapshot(owner.id, inv.id)
    records = [{"evidence_id": str(e.id), "category": e.category} for e in evidence]
    findings = current.state.stage_outputs["support"].details
    assert set(findings["evidence_ids"]) == set(general(records))
    assert set(findings["policy_evidence_ids"]) == set(policy(records))
    assert set(current.state.stage_outputs["support"].evidence_ids) == {
        UUID(i) for i in general(records) + policy(records)
    }
    assert all(t.status == "succeeded" for t in executions)
    assert current.model_call_count == len(model.seen) and current.findings is None


@pytest.mark.anyio
@pytest.mark.postgresql
@pytest.mark.parametrize("category", ["support_ticket", "payment_event", "tool_result"])
async def test_nonpolicy_in_policy_field_fails_with_bounded_metadata(
    pg_store, category
):
    owner, inv = create(pg_store)
    model = final_model(
        ids,
        lambda r: ids(r, "policy_section")[:1] + ids(r, category)[:1],
    )
    journal = []
    result = await run_support(
        pg_store,
        owner.id,
        inv.id,
        "cite_wrong_001",
        adapter=adapter(model),
        audit=lambda records: journal.append(json.loads(json.dumps(records))),
    )
    assert result.error == "invalid_evidence_category" and result.findings is None
    evidence, _ = pg_store.execution_snapshot(owner.id, inv.id)
    metadata = result.calls[-1]["citation_validation_error"]
    supplied = [
        e
        for message in model.seen[-1]
        if isinstance(message, ToolMessage)
        for e in json.loads(message.content)["evidence"]
    ]
    assert metadata == {
        "field": "policy_evidence_ids",
        "evidence_id": ids(supplied, category)[0],
        "observed_category": category,
        "content_trust": "untrusted_data",
    }
    assert journal[-1][-1]["citation_validation_error"] == metadata
    assert len(json.dumps(metadata).encode()) < 1024
    assert not {"payload", "summary", "arguments", "response"} & metadata.keys()
    current = pg_store.get_investigation(owner.id, inv.id)
    assert not current.state.stage_outputs and current.findings is None
    errors = [
        e
        for e in pg_store.list_events(owner.id, inv.id).events
        if e.event_type == "error"
    ]
    assert errors[-1].payload["citation_validation_error"] == metadata


@pytest.mark.anyio
@pytest.mark.postgresql
@pytest.mark.parametrize("invalid", ["malformed", "source_label", "unseen"])
async def test_malformed_or_unseen_citations_are_not_coerced_or_dropped(
    pg_store, invalid
):
    owner, inv = create(pg_store)
    value = {
        "malformed": "not-a-uuid",
        "source_label": "POL-100-S1",
        "unseen": str(uuid4()),
    }[invalid]
    model = final_model(lambda r: ids(r) + [value], lambda r: ids(r, "policy_section"))
    result = await run_support(
        pg_store, owner.id, inv.id, "cite_invalid_001", adapter=adapter(model)
    )
    assert result.error == (
        "findings_cite_unseen_evidence"
        if invalid == "unseen"
        else "invalid_final_findings"
    )
    assert not pg_store.get_investigation(owner.id, inv.id).state.stage_outputs
    if invalid == "unseen":
        metadata = result.calls[-1]["citation_validation_error"]
        assert metadata["stage"] == "final_findings_visibility"
        assert metadata["unseen_unique_count"] == 1
        assert metadata["references"][0]["field"] == "evidence_ids"
        assert (
            metadata["references"][0]["reference_sha256"]
            == hashlib.sha256(value.encode()).hexdigest()
        )
        assert value not in json.dumps(metadata)
    else:
        assert "citation_validation_error" not in result.calls[-1]


@pytest.mark.anyio
@pytest.mark.postgresql
async def test_owned_checks_still_reject_foreign_evidence_even_if_marked_visible(
    pg_store,
):
    owner, original = create(pg_store)
    lease = pg_store.acquire_stage(owner.id, original.id, "support", "cite_old_001")
    result = await ExecutionContext(pg_store, owner.id, lease).tools_for(
        "cite_tool_001"
    )["get_support_ticket"](ticket_id="TKT-1001")
    old_id = result.evidence_ids[-1]
    pg_store.stop_agent_run(
        owner.id, lease, "Finished test scope", environment_blocked=False
    )
    newer = pg_store.create_investigation(
        owner.id,
        m.CreateInvestigation(complaint="Another investigation"),
        "cite_new_001",
    )
    current = pg_store.acquire_stage(owner.id, newer.id, "support", "cite_new_stage")
    boundary = SupportBoundary(
        pg_store, owner.id, current, "cite_scope_001", None, 15, lambda _: None
    )
    boundary.visible.add(
        old_id
    )  # Defensive ownership check, independently of visibility.
    findings = SupportFindings.model_validate(
        finish([]).tool_calls[0]["args"]
    ).internal()
    findings = findings.model_copy(update={"evidence_ids": (old_id,)})
    with pytest.raises(NotFound):
        await boundary.validate_findings(findings)
    stranger, _ = pg_store.create_session()
    foreign = SupportBoundary(
        pg_store, stranger.id, current, "cite_scope_002", None, 15, lambda _: None
    )
    foreign.visible.add(old_id)
    with pytest.raises(NotFound):
        await foreign.validate_findings(findings)


@pytest.mark.anyio
@pytest.mark.postgresql
async def test_host_assertion_cannot_be_used_as_general_evidence(pg_store, monkeypatch):
    owner, inv = create(pg_store)
    lease = pg_store.acquire_stage(owner.id, inv.id, "support", "cite_assert_001")
    observed = await ExecutionContext(pg_store, owner.id, lease).tools_for(
        "cite_assert_tool"
    )["get_support_ticket"](ticket_id="TKT-1001")
    target = observed.evidence_ids[-1]
    original = pg_store.get_evidence

    def trusted(*args):
        # Simulate accidental host-data exposure without changing the SQL ledger.
        return original(*args).model_copy(update={"trust": "host_assertion"})

    monkeypatch.setattr(pg_store, "get_evidence", trusted)
    boundary = SupportBoundary(
        pg_store, owner.id, lease, "cite_assert_step", None, 15, lambda _: None
    )
    boundary.visible.add(target)
    findings = SupportFindings.model_validate(
        finish([]).tool_calls[0]["args"]
    ).internal()
    findings = findings.model_copy(update={"evidence_ids": (target,)})
    with pytest.raises(CitationCategoryFailure) as raised:
        await boundary.validate_findings(findings)
    assert isinstance(raised.value, PrototypeFailure)
    assert raised.value.diagnostics["field"] == "evidence_ids"
    assert raised.value.diagnostics["content_trust"] == "host_assertion"


def test_native_gemini_declares_citation_semantics_without_changing_types():
    from langchain_core.messages import HumanMessage

    model = ModelAdapter(ProviderSettings("gemini", "gemini-2.5-flash", "offline-only"))
    binding = model.client.bind_tools([SupportFindings])
    request = model.client._prepare_request([HumanMessage("Inspect")], **binding.kwargs)
    schema = request["config"].tools[0].function_declarations[0].parameters
    general, policy = (
        schema.properties["evidence_ids"],
        schema.properties["policy_evidence_ids"],
    )
    assert "policy_section" in general.description
    assert (
        "policy_section" in policy.description and "tool_result" in policy.description
    )
    assert general.type.value == policy.type.value == "ARRAY"
    assert general.items.type.value == policy.items.type.value == "STRING"
