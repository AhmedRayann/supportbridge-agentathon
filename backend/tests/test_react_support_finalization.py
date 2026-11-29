"""Controlled framework failures: no reconstruction of missing live arguments."""

import json
from uuid import uuid4

import pytest
from langchain.agents.structured_output import StructuredOutputValidationError
from langchain_core.messages import AIMessage, ToolMessage
from pydantic import TypeAdapter

from backend.experiments.react_support.agent import run_support
from backend.experiments.react_support.diagnostics import finalization_diagnostics
from backend.experiments.react_support.schemas import SupportFindings
from backend.providers.model_factory import ModelAdapter, ProviderSettings
from backend.storage import models as m
from backend.storage.safety import canonical_json
from backend.tests import test_storage_postgres as postgres_fixtures
from backend.tests.test_react_support import ControlledChat, adapter, calls, finish

pg_store = postgres_fixtures.store

INVALID = [
    ("summary", "x" * 1501, "summary", "string_too_long"),
    ("symptom", "", "symptom", "string_too_short"),
    ("hypotheses", ["a"] * 7, "hypotheses", "too_long"),
    ("limitations", ["x" * 1501], "limitations", "string_too_long"),
    ("evidence_ids", [str(uuid4())] * 65, "evidence_ids", "too_long"),
    (
        "policy_evidence_ids",
        ["not-a-uuid"],
        "policy_evidence_ids",
        "string_pattern_mismatch",
    ),
    ("hypotheses", "not an array", "hypotheses", "list_type"),
    ("missing_information", None, "missing_information", "list_type"),
    (
        "hypotheses",
        [{"private_reasoning": "PRIVATE_CONTENT"}],
        "hypotheses",
        "string_type",
    ),
    ("PRIVATE_SECRET_FIELD", "PRIVATE_CONTENT", "$unrecognized", "extra_forbidden"),
    ("symptom", "DELETE_REQUIRED", "symptom", "missing"),
]


@pytest.mark.anyio
@pytest.mark.postgresql
@pytest.mark.parametrize("field,value,expected_field,error_type", INVALID)
async def test_framework_validation_failure_is_durable_bounded_and_not_retried(
    pg_store, field, value, expected_field, error_type
):
    owner, _ = pg_store.create_session()
    inv = pg_store.create_investigation(
        owner.id,
        m.CreateInvestigation(complaint="Public evidence question"),
        "final_create_001",
    )

    def decide(messages):
        if not any(isinstance(m, ToolMessage) for m in messages):
            return calls(("get_support_ticket", {"ticket_id": "TKT-1001"}))
        valid = finish(messages).tool_calls[0]["args"]
        if value == "DELETE_REQUIRED":
            del valid[field]
        else:
            valid[field] = value
        reply = calls(("SupportFindings", valid))
        reply.content = "PRIVATE_RAW_PROVIDER_CONTENT"
        return reply

    model = ControlledChat(decide=decide)
    journal = []
    result = await run_support(
        pg_store,
        owner.id,
        inv.id,
        "final_step_001",
        adapter=adapter(model),
        audit=lambda records: journal.append(json.dumps(records)),
    )
    assert result.error == "invalid_final_findings"
    diagnostic = result.calls[-1]["finalization_validation_error"]
    assert diagnostic["stage"] == "framework_structured_output"
    assert diagnostic["failure_class"] == "pydantic_validation"
    assert diagnostic["validation_schema"] == "SupportFindings"
    assert diagnostic["validation_error_count"] == 1
    assert diagnostic["errors"][0]["field"] == expected_field
    assert diagnostic["errors"][0]["type"] == error_type
    assert "PRIVATE" not in "".join(journal)
    assert len(canonical_json(diagnostic).encode()) < 4096
    current = pg_store.get_investigation(owner.id, inv.id)
    assert not current.state.stage_outputs and current.findings is None
    assert current.model_call_count == len(model.seen) == 2  # No repair model request.
    assert len(pg_store.execution_snapshot(owner.id, inv.id)[1]) == 1
    errors = [
        e
        for e in pg_store.list_events(owner.id, inv.id).events
        if e.event_type == "error"
    ]
    assert errors[-1].payload["finalization_validation_error"] == diagnostic
    with pg_store.database.transaction() as connection:
        usage = connection.execute(
            "SELECT outcome,input_tokens,output_tokens FROM sb_usage_reservations "
            "WHERE investigation_id=%s AND kind='model' ORDER BY ordinal",
            (inv.id,),
        ).fetchall()
    assert usage[-1] == {"outcome": "failed", "input_tokens": 30, "output_tokens": 12}


@pytest.mark.parametrize(
    "field,value",
    [
        ("summary", "x" * 1500),
        ("hypotheses", ["Public hypothesis"] * 6),
        ("limitations", ["x" * 1500]),
        ("evidence_ids", [str(uuid4())] * 64),
        ("policy_evidence_ids", [str(uuid4())] * 64),
    ],
)
def test_adjacent_valid_bounds_convert_without_weakening(field, value):
    data = finish([]).tool_calls[0]["args"]
    data[field] = value
    parsed = TypeAdapter(SupportFindings).validate_python(data)
    internal = parsed.internal()
    assert len(getattr(internal, field)) == len(value)
    canonical_json(internal.model_dump(mode="json"), maximum=16000)


def test_unknown_framework_error_does_not_fabricate_a_pydantic_cause():
    error = StructuredOutputValidationError(
        "SupportFindings",
        ValueError("PRIVATE_ERROR_TEXT"),
        AIMessage(content="PRIVATE_RESPONSE"),
    )
    result = finalization_diagnostics(error)
    assert result["failure_class"] == "structured_output_processing_error"
    assert result["validation_error_count"] is None and result["errors"] == []
    assert "PRIVATE" not in json.dumps(result)


def test_validation_metadata_is_bounded_even_for_many_unknown_fields():
    data = finish([]).tool_calls[0]["args"]
    data.update({f"PRIVATE_FIELD_{i}": "PRIVATE_INPUT" for i in range(30)})
    try:
        TypeAdapter(SupportFindings).validate_python(data)
    except Exception as source:
        error = StructuredOutputValidationError(
            "SupportFindings", source, AIMessage(content="")
        )
    result = finalization_diagnostics(error)
    assert result["validation_error_count"] == 30 and len(result["errors"]) == 8
    assert "PRIVATE" not in json.dumps(result)


def test_installed_gemini_declaration_omits_constraints_but_keeps_required_types():
    from langchain_core.messages import HumanMessage

    model = ModelAdapter(ProviderSettings("gemini", "gemini-2.5-flash", "offline-only"))
    binding = model.client.bind_tools([SupportFindings])
    request = model.client._prepare_request([HumanMessage("Inspect")], **binding.kwargs)
    native = request["config"].tools[0].function_declarations[0].parameters
    original = SupportFindings.model_json_schema()
    assert set(native.required) == set(original["required"])
    assert original["properties"]["summary"]["maxLength"] == 1500
    assert native.properties["summary"].max_length is None
    assert original["properties"]["hypotheses"]["maxItems"] == 6
    assert native.properties["hypotheses"].max_items is None
    assert native.properties["evidence_ids"].items.pattern is None
    assert original["additionalProperties"] is False


@pytest.mark.anyio
@pytest.mark.postgresql
async def test_valid_final_handoff_with_adjacent_bounds_still_completes(pg_store):
    owner, _ = pg_store.create_session()
    inv = pg_store.create_investigation(
        owner.id,
        m.CreateInvestigation(complaint="Evidence-backed handoff"),
        "final_valid_create",
    )

    def decide(messages):
        if not any(isinstance(m, ToolMessage) for m in messages):
            return calls(
                ("get_support_ticket", {"ticket_id": "TKT-1001"}),
                ("get_policy_document", {"document_id": "POL-110"}),
            )
        return finish(
            messages, summary="s" * 1500, hypotheses=["Public hypothesis"] * 6
        )

    result = await run_support(
        pg_store,
        owner.id,
        inv.id,
        "final_valid_step",
        adapter=adapter(ControlledChat(decide=decide)),
    )
    assert result.outcome == "completed", result.error
    assert result.findings.evidence_ids and result.findings.policy_evidence_ids
    assert len(result.findings.summary) == 1500 and len(result.findings.hypotheses) == 6
    assert pg_store.get_investigation(owner.id, inv.id).state.stage_outputs["support"]
    assert all("finalization_validation_error" not in c for c in result.calls)


@pytest.mark.anyio
@pytest.mark.postgresql
async def test_multiple_final_calls_are_distinguished_from_pydantic_failures(pg_store):
    owner, _ = pg_store.create_session()
    inv = pg_store.create_investigation(
        owner.id,
        m.CreateInvestigation(complaint="Public evidence question"),
        "final_multi_create",
    )
    data = finish([]).tool_calls[0]["args"]
    model = ControlledChat(
        decide=lambda _: calls(("SupportFindings", data), ("SupportFindings", data))
    )
    result = await run_support(
        pg_store, owner.id, inv.id, "final_multi_step", adapter=adapter(model)
    )
    assert result.error == "invalid_final_findings" and len(model.seen) == 1
    diagnostic = result.calls[-1]["finalization_validation_error"]
    assert diagnostic["failure_class"] == "multiple_structured_outputs"
    assert diagnostic["validation_error_count"] is None and not diagnostic["errors"]
