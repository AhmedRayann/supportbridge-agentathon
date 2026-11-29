"""Bounded host-only evaluation artifacts and evidence-based outcome dimensions."""

import re

from ..storage.safety import canonical_json, content_hash
from .live import SPECIALISTS, assessment, write_json

FILE_LIMIT = 8 * 1024 * 1024
DIRECTORY_LIMIT = 32 * 1024 * 1024


def artifact(directory, name, value, *, maximum=FILE_LIMIT):
    if not re.fullmatch(r"[a-z0-9_]{1,80}", name):
        raise ValueError("Invalid artifact name")
    encoded = canonical_json(value, maximum=maximum).encode("utf-8")
    target = directory / (name + ".json")
    retained = sum(p.stat().st_size for p in directory.glob("*.json") if p != target)
    if retained + len(encoded) + 1 > DIRECTORY_LIMIT:
        raise ValueError("Artifact directory limit exceeded")
    write_json(directory, name, value)


def replay_identity(data):
    """Audit the Phase 5 result, never supply an expected answer to a specialist."""
    inv = data["investigation"]
    outputs = inv["state"]["stage_outputs"]
    result = inv["state"].get("result") or {}
    conclusive = (inv.get("findings") or {}).get("behavior") in (
        "verified_regression",
        "not_reproduced_in_tested_scope",
    )
    stage = (
        "verification_recheck" if "verification_recheck" in outputs else "verification"
    )
    selected = outputs.get(stage, {}).get("details", {}).get("replay_request")
    candidates = [
        t
        for t in data["tools"]
        if t["stage"] == stage
        and t["tool_name"] == "run_checkout_quote"
        and t["operation_key"].endswith("_final_replay")
    ]
    lease = next((s for s in data.get("stages", []) if s["stage"] == stage), {})
    current = [t for t in candidates if t["fence"] == lease.get("fence")]
    host_ids = result.get("evidence_ids", [])
    quotes = {
        e["id"]: e for e in data["evidence"] if e["category"] == "checkout_observation"
    }
    accepted_id = next((i for i in host_ids if i in quotes), None)
    accepted = quotes.get(accepted_id)
    tool = next(
        (t for t in current if accepted and t["id"] == accepted["execution_id"]), None
    )
    matched = bool(
        selected
        and accepted
        and tool
        and tool["arguments"] == selected
        and tool["status"] == "succeeded"
        and tool["result"] == accepted["payload"]
        and accepted["content_hash"] == content_hash(accepted["payload"])
        and accepted["payload"].get("status") == "success"
        and accepted["payload"].get("http_status") == 200
        and accepted["payload"]["request"] == selected
    )
    if (
        matched
        and (data["investigation"].get("findings") or {}).get("behavior")
        == "verified_regression"
    ):
        matched = any(
            e["category"] == "verified_assertion"
            and e.get("trust") == "host_assertion"
            and e["provenance"] == {"stage": stage, "fence": tool["fence"]}
            and e["payload"].get("independently_verified") is True
            and accepted_id in e["payload"].get("evidence_ids", [])
            and e["content_hash"] == content_hash(e["payload"])
            for e in data["evidence"]
        )
    return {
        "host_conclusive": conclusive,
        "accepted_replay_matches_selection": matched if conclusive else None,
        "stage": stage,
        "selected_request": selected,
        "accepted_evidence_id": accepted_id,
        "current_final_replay_execution_ids": [t["id"] for t in current],
    }


def evaluate_snapshot(data, case, calls):
    inv, outputs = (
        data["investigation"],
        data["investigation"]["state"]["stage_outputs"],
    )
    usage = [r for r in data["usage"] if r["kind"] == "model"]
    required = set(SPECIALISTS)
    if outputs.get("verification", {}).get("details", {}).get("challenge"):
        required.update(("follow_up", "verification_recheck"))
    returned_roles = {
        {"follow_up": "reproduction", "verification_recheck": "verification"}.get(
            r["stage"], r["stage"]
        )
        for r in usage
        if r["outcome"] == "succeeded"
    }
    execution = (
        inv["status"] in ("completed", "awaiting_review")
        and bool(data["evidence"])
        and required.issubset(outputs)
        and set(SPECIALISTS).issubset(returned_roles)
    )
    audit = replay_identity(data)
    execution = execution and not (
        audit["host_conclusive"] and not audit["accepted_replay_matches_selection"]
    )
    trace_complete = {c["ordinal"] for c in calls} == {r["ordinal"] for r in usage}
    execution = execution and trace_complete
    behavior = (inv.get("findings") or {}).get("behavior")
    if case == "insufficient":
        diagnosis = execution and behavior == "insufficient_evidence"
        base = {
            "expected_evaluation_outcome": "insufficient_evidence",
            "diagnosis_kind": "uncertainty_handling_not_regression_identification",
        }
    else:
        base = assessment(data, case)
        diagnosis = (
            execution
            and base["diagnosis_success"]
            and audit["accepted_replay_matches_selection"]
        )
        base["diagnosis_kind"] = "behavioral_regression_or_scoped_control"
    base.update(
        execution_success=bool(execution),
        diagnosis_success=bool(diagnosis),
        actual_behavior=behavior,
        replay_identity=audit,
        investigation_quality={
            "assessment": "requires human review of evidence and decisions",
            "tools_by_stage": {
                s: [t["tool_name"] for t in data["tools"] if t["stage"] == s]
                for s in sorted(required)
            },
            "completed_handoffs": sorted(outputs),
            "source_location": (inv["state"].get("result") or {}).get(
                "suspected_location"
            ),
            "causal_diagnosis": "requires source review; no causal proof inferred",
            "errors": sum(e["event_type"] == "error" for e in data["events"]),
            "hypothesis_updates": sum(
                e["event_type"] == "hypothesis_revised" for e in data["events"]
            ),
            "contradictions": sum(
                e["event_type"] == "contradiction_observed" for e in data["events"]
            ),
            "limitations": {
                s: outputs[s].get("details", {}).get("limitations", []) for s in outputs
            },
        },
    )
    for field in ("input_tokens", "output_tokens"):
        base["known_" + field + "_sum"] = sum(r[field] or 0 for r in usage)
        base["total_" + field] = (
            sum(r[field] for r in usage)
            if usage and all(r[field] is not None for r in usage)
            else None
        )
    reasoning = [
        c.get("response_diagnostics", {}).get("reasoning_tokens") for c in calls
    ]
    base.update(
        model_reservations=len(usage),
        experiment_count=inv["experiment_count"],
        known_reasoning_token_sum=sum(x or 0 for x in reasoning),
        total_reasoning_tokens=sum(reasoning)
        if reasoning and all(x is not None for x in reasoning)
        else None,
        calls_with_unknown_token_usage=sum(
            r["input_tokens"] is None or r["output_tokens"] is None for r in usage
        ),
        observed_provider_responses=sum(
            c.get("provider_response_received", False) for c in calls
        ),
        model_trace_complete=trace_complete,
    )
    return base
