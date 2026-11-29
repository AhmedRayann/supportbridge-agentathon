"""Controlled choices test evidence handling, not live reasoning quality."""

import json
import re

import pytest
from langchain_core.messages import SystemMessage

from backend.experiments.react_support.agent import run_support
from backend.storage import models as m
from backend.tests import test_storage_postgres as postgres_fixtures
from backend.tests.test_react_support import (
    ControlledChat,
    adapter,
    calls,
    observations,
)

pg_store = postgres_fixtures.store
pytestmark = [pytest.mark.anyio, pytest.mark.postgresql]

COMPLAINTS = {
    "multiple_symptoms": "The amount differs and the bank shows multiple entries.",
    "partial_policy": "Which rules explain the components of the reported amount?",
    "contradicted_claim": "Do two bank entries mean two completed payments?",
    "missing_information": "The merchant has not supplied the amount-query details.",
    "straightforward": "How does the documented percentage discount round a half cent?",
}


def assessment(messages, case):
    """Test-only expectations; never supplied to the runtime model or its tools."""
    evidence = [e for o in observations(messages) for e in o["evidence"]]
    summaries = {
        "multiple_symptoms": (
            "Payment entries and the reported amount are separate questions. Recorded "
            "payment events do not establish duplicate captures; amount behavior still "
            "needs runtime reproduction against the retrieved business rules."
        ),
        "partial_policy": (
            "The initial document covered one component. Additional retrieved rules "
            "inform the amount assessment, but do not establish runtime behavior."
        ),
        "contradicted_claim": (
            "The records distinguish an authorization from a capture, contradicting "
            "the interpretation that every bank entry is a completed payment."
        ),
        "missing_information": (
            "The record is absent; the amount and its explanation remain unknown."
        ),
        "straightforward": (
            "The retrieved policy describes rounding the merchandise discount to cents "
            "with half-cent ties rounded up."
        ),
    }
    return calls(
        (
            "SupportFindings",
            {
                "summary": summaries[case],
                "symptom": COMPLAINTS[case],
                "evidence_ids": [e["evidence_id"] for e in evidence],
                "policy_evidence_ids": [
                    e["evidence_id"]
                    for e in evidence
                    if e["category"] == "policy_section"
                ],
                "hypotheses": [],
                "limitations": [
                    "This is a support assessment, not behavioral verification."
                ],
                "missing_information": ["Order details and the reported amounts."]
                if case == "missing_information"
                else [],
            },
        )
    )


def investigator(case, discovery):
    """Two permissible fixture paths; the application never chooses this plan."""

    def decide(messages):
        seen = observations(messages)
        results = [o["result"] for o in seen]
        documents = [
            d
            for r in results
            for d in (
                [r["document"]]
                if r.get("document")
                else [m["document"] for m in r.get("matches", []) if "document" in m]
            )
        ]
        document_ids = {d["document_id"] for d in documents}
        if case == "missing_information":
            return (
                assessment(messages, case)
                if seen
                else calls(("get_support_ticket", {"ticket_id": "TKT-9999"}))
            )
        if case == "straightforward":
            if documents:
                return assessment(messages, case)
            return calls(
                ("search_policy_documents", {"query": "rounding", "limit": 1})
                if discovery
                else ("get_policy_document", {"document_id": "POL-110"})
            )
        if case == "contradicted_claim":
            if any("events" in r for r in results):
                return assessment(messages, case)
            return calls(("get_order_payment_events", {"order_id": "ORD-4101"}))
        if case == "multiple_symptoms":
            ticket = any(r.get("ticket") for r in results)
            payments = any("events" in r for r in results)
            if not ticket or not payments:
                lookups = []
                if not ticket:
                    lookups.append(("get_support_ticket", {"ticket_id": "TKT-1001"}))
                if not payments:
                    lookups.append(
                        ("get_order_payment_events", {"order_id": "ORD-4101"})
                    )
                return calls(*(list(reversed(lookups)) if discovery else lookups))
        if "POL-110" not in document_ids:
            return calls(
                ("search_policy_documents", {"query": "promotion", "limit": 1})
                if discovery
                else ("get_policy_document", {"document_id": "POL-110"})
            )
        if "POL-100" not in document_ids:
            # The fixture reacts to actual text in the partial document. This is
            # controlled behavior, not a claim that the LLM learned the refinement.
            assert any(
                "delivery" in s["content"] for d in documents for s in d["sections"]
            )
            return calls(
                ("search_policy_documents", {"query": "delivery", "limit": 5})
                if discovery
                else ("get_policy_document", {"document_id": "POL-100"})
            )
        return assessment(messages, case)

    return decide


@pytest.mark.parametrize("case", COMPLAINTS)
@pytest.mark.parametrize("discovery", [True, False], ids=["search", "known-record"])
async def test_support_can_investigate_or_handoff_without_a_forced_plan(
    pg_store, case, discovery
):
    owner, _ = pg_store.create_session()
    inv = pg_store.create_investigation(
        owner.id,
        m.CreateInvestigation(complaint=COMPLAINTS[case]),
        "refinement_create_001",
    )
    model = ControlledChat(decide=investigator(case, discovery))
    result = await run_support(
        pg_store, owner.id, inv.id, "refinement_step_001", adapter=adapter(model)
    )
    assert result.outcome == "completed", result.error
    current = pg_store.get_investigation(owner.id, inv.id)
    evidence, executions = pg_store.execution_snapshot(owner.id, inv.id)
    assert set(current.state.stage_outputs) == {"support"}
    assert current.findings is None and current.experiment_count == 0
    assert current.model_call_count == len(model.seen) <= current.model_call_limit
    assert set(result.findings.evidence_ids).issubset(e.id for e in evidence)
    assert all(t.status == "succeeded" for t in executions)
    for message in model.seen[0]:
        if isinstance(message, SystemMessage):
            assert not re.search(r"\b(?:TKT|ORD|POL)-\d", message.content)
            assert "shipping eligibility" not in message.content.casefold()
    if case in ("multiple_symptoms", "partial_policy"):
        # Assess coverage and resolvable policy citations, not an exact tool order,
        # query, number of calls, or a universal requirement to retrieve one policy.
        policies = {
            e.payload["document"]["document_id"]
            for e in evidence
            if e.id in result.findings.policy_evidence_ids
        }
        assert len(policies) > 1
        assert result.findings.limitations and "runtime" in result.findings.summary
    elif case == "contradicted_claim":
        events = [e.payload for e in evidence if e.category == "payment_event"]
        assert {e["event_type"] for e in events} == {"authorization", "capture"}
        assert "contradicting" in result.findings.summary
    elif case == "missing_information":
        assert result.findings.missing_information and not result.findings.hypotheses
        assert any(t.result.get("ticket") is None for t in executions)
    else:
        assert result.findings.policy_evidence_ids
        assert {t.tool_name for t in executions}.issubset(
            {"search_policy_documents", "get_policy_document"}
        )
    assert all(r["response_diagnostics"]["tool_call_count"] <= 3 for r in result.calls)
    assert "SupportDecision" not in json.dumps(result.calls)
