"""Controlled citations and exact tool-result visibility; never a paid replay."""

import hashlib
import json
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from backend.agents import react_runtime as runtime
from backend.agents.react_schemas import SupportFindings
from backend.agents.react_support import support_instructions, support_spec
from backend.graph import workflow
from backend.storage.safety import canonical_json
from backend.tests import test_react_support_workflow as support_workflow
from backend.tests.test_react_support import (
    ControlledChat,
    adapter,
    calls,
    finish,
    observations,
)
from backend.tools.support_corpus import search_policy_documents

pg_store = support_workflow.pg_store
local_store = support_workflow.local_store
api = support_workflow.api


def findings(**updates):
    return SupportFindings.model_validate(
        {
            "summary": "PRIVATE_FINDINGS_MUST_NOT_ENTER_DIAGNOSTICS",
            "symptom": "Reported amount needs investigation.",
            "evidence_ids": [],
            "policy_evidence_ids": [],
            "hypotheses": [],
            "limitations": [],
            "missing_information": [],
            **updates,
        }
    ).internal()


@pytest.mark.parametrize("limit", [3, 10])
def test_recorded_query_does_not_match_unrelated_policy_tokens(limit):
    result = search_policy_documents("promotion discount calculation", limit)
    assert [(m.document.document_id, m.score) for m in result.matches] == [
        ("POL-110", 2)
    ]
    broader = search_policy_documents("checkout", limit)
    assert "POL-100" in {m.document.document_id for m in broader.matches}


@pytest.mark.parametrize("source_id", ["POL-110-S2", "EVT-4101-01", "TKT-1001"])
def test_business_source_labels_cannot_reach_visibility_validation(source_id):
    with pytest.raises(ValidationError):
        findings(evidence_ids=[source_id])


def test_visibility_diagnostics_are_bounded_fingerprints_not_raw_findings():
    unseen = [str(uuid4()) for _ in range(20)]
    visible = {uuid4(), uuid4()}
    result = findings(evidence_ids=unseen[:10], policy_evidence_ids=unseen[10:])
    error = runtime.CitationVisibilityFailure(result, visible)
    metadata = error.diagnostics
    encoded = canonical_json(metadata, maximum=4096)
    assert str(error) == "findings_cite_unseen_evidence"
    assert metadata["visible_count"] == 2
    assert metadata["cited_unique_count"] == metadata["unseen_unique_count"] == 20
    assert len(metadata["references"]) == 8 and metadata["references_truncated"]
    assert metadata["references"][0] == {
        "field": "evidence_ids",
        "index": 0,
        "reference_sha256": hashlib.sha256(unseen[0].encode()).hexdigest(),
    }
    assert (
        metadata["visible_set_sha256"]
        == hashlib.sha256(
            json.dumps(sorted(map(str, visible)), separators=(",", ":")).encode()
        ).hexdigest()
    )
    assert not any(value in encoded for value in unseen + list(map(str, visible)))
    assert "PRIVATE_FINDINGS" not in encoded
    assert not {"summary", "arguments", "payload", "response"} & metadata.keys()


@pytest.mark.anyio
async def test_unseen_policy_reference_stops_before_owned_database_lookup(monkeypatch):
    known, missing = uuid4(), uuid4()
    boundary = runtime.ReActBoundary(
        None,
        None,
        None,
        "visibility_unit_001",
        None,
        15,
        lambda records: None,
        spec=support_spec(),
    )
    boundary.visible.add(known)

    async def forbidden(*args, **kwargs):
        pytest.fail("Visibility rejection must happen before a database lookup")

    monkeypatch.setattr(runtime, "call_store", forbidden)
    with pytest.raises(runtime.CitationVisibilityFailure) as rejected:
        await boundary.validate_findings(
            findings(evidence_ids=[str(known)], policy_evidence_ids=[str(missing)])
        )
    assert rejected.value.diagnostics["references"][0]["field"] == "policy_evidence_ids"
    assert rejected.value.diagnostics["unseen_unique_count"] == 1


def test_support_guidance_names_the_actual_citation_field_without_scenario_answers():
    text = support_instructions()
    assert "evidence[].evidence_id" in text
    assert (
        "source_id, execution_id and business record IDs are not citation IDs" in text
    )
    assert not any(value in text for value in ("POL-110", "TKT-1001", "ORD-4101"))


@pytest.mark.anyio
@pytest.mark.postgresql
@pytest.mark.parametrize(
    "case",
    [
        "valid",
        "valid_uppercase",
        "valid_no_policy",
        "execution_general",
        "execution_policy",
        "unknown_uuid",
        "business_label",
        "wrong_category",
    ],
)
async def test_recorded_three_turn_pattern_through_real_step_and_sql(
    api, monkeypatch, case
):
    seen_visibility, audit = [], []
    original_validate = runtime.ReActBoundary.validate_findings
    original_run = workflow.run_specialist

    async def validate(boundary, final):
        model_records = [
            e
            for observation in observations(model.seen[-1])
            for e in observation["evidence"]
        ]
        expected = {UUID(e["evidence_id"]) for e in model_records}
        assert expected == boundary.visible and len(expected) == 9
        seen_visibility.append(expected)
        return await original_validate(boundary, final)

    async def observed(*args, **kwargs):
        return await original_run(
            *args,
            **kwargs,
            audit=lambda records: audit.append(json.loads(json.dumps(records))),
        )

    def decide(messages):
        observed = observations(messages)
        if not observed:
            return calls(
                ("get_support_ticket", {"ticket_id": "TKT-1001"}),
                ("get_order_payment_events", {"order_id": "ORD-4101"}),
            )
        if len(observed) == 2:
            return calls(
                (
                    "search_policy_documents",
                    {"query": "promotion discount calculation", "limit": 3},
                )
            )
        updates = {}
        if case == "execution_general":
            updates["evidence_ids"] = [observed[-1]["execution_id"]]
        elif case == "execution_policy":
            updates["policy_evidence_ids"] = [observed[-1]["execution_id"]]
        elif case == "unknown_uuid":
            updates["evidence_ids"] = [str(uuid4())]
        elif case == "business_label":
            updates["policy_evidence_ids"] = ["POL-110-S2"]
        elif case == "wrong_category":
            updates["policy_evidence_ids"] = [
                e["evidence_id"]
                for observation in observed
                for e in observation["evidence"]
                if e["category"] == "support_ticket"
            ]
        elif case == "valid_no_policy":
            updates["policy_evidence_ids"] = []
        elif case == "valid_uppercase":
            updates["evidence_ids"] = [
                e["evidence_id"].upper()
                for observation in observed
                for e in observation["evidence"]
            ]
        return finish(messages, **updates)

    model = ControlledChat(decide=decide)
    api.selected[0] = adapter(model)
    monkeypatch.setattr(runtime.ReActBoundary, "validate_findings", validate)
    monkeypatch.setattr(workflow, "run_specialist", observed)
    inv = await support_workflow.create(api)
    response = await support_workflow.step(api, inv)
    assert response.status_code == 200
    current = response.json()
    owner = api.store.resolve_session(api.client.cookies.get("sb_session"))
    evidence, tools = api.store.execution_snapshot(owner.id, inv["id"])
    assert len(model.seen) == current["model_call_count"] == 3
    assert len(tools) == 3 and all(t.status == "succeeded" for t in tools)
    assert len(evidence) == 9 and current["experiment_count"] == 0
    events = api.store.list_events(owner.id, inv["id"], limit=100).events
    errors = [event for event in events if event.event_type == "error"]
    if case.startswith("valid"):
        assert seen_visibility and not errors
        output = current["state"]["stage_outputs"]["support"]
        assert len(output["evidence_ids"]) == 9
        assert current["findings"] is None
    else:
        assert not current["state"]["stage_outputs"] and current["findings"] is None
        assert not any(e.event_type == "stage_completed" for e in events)
        expected_error = {
            "business_label": "invalid_final_findings",
            "wrong_category": "invalid_evidence_category",
        }.get(case, "findings_cite_unseen_evidence")
        assert errors[-1].payload["detail"] == expected_error
        if expected_error == "findings_cite_unseen_evidence":
            metadata = errors[-1].payload["validation_error"]
            assert metadata == audit[-1][-1]["citation_validation_error"]
            assert metadata["visible_count"] == 9
            assert metadata["unseen_unique_count"] == 1
            assert metadata["references"][0]["field"] == (
                "policy_evidence_ids" if case == "execution_policy" else "evidence_ids"
            )
            if case.startswith("execution"):
                observed_id = observations(model.seen[-1])[-1]["execution_id"]
                assert (
                    metadata["references"][0]["reference_sha256"]
                    == hashlib.sha256(observed_id.encode()).hexdigest()
                )
                assert observed_id not in json.dumps(metadata)
        assert not (await support_workflow.step(api, inv)).json()["state"][
            "stage_outputs"
        ]
        assert len(model.seen) == 3
