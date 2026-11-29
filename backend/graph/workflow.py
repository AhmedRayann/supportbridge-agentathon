"""One genuine LangGraph agent turn per owned, idempotent HTTP step."""

import asyncio
import hashlib
import json
import time
from dataclasses import replace
from datetime import UTC, datetime

from langgraph.graph import END, START, StateGraph
from langsmith import tracing_context
from pydantic import ValidationError

# Compatibility exports for existing callers; implementation lives independently.
from .execution import (
    argument_model as argument_model,
)
from .execution import (
    call_store as call_store,
)
from .execution import (
    citation_ids as citation_ids,
)
from .execution import (
    keep_lease as keep_lease,
)
from .execution import (
    model_context as model_context,
)
from .execution import (
    stop_heartbeat as stop_heartbeat,
)
from .state import GraphState, next_stage

if __package__ == "graph":
    from agents.react_repository import repository_instructions, repository_spec
    from agents.react_reproduction import reproduction_instructions, reproduction_spec
    from agents.react_verification import verification_instructions, verification_spec
else:
    from ..agents.react_repository import repository_instructions, repository_spec
    from ..agents.react_reproduction import reproduction_instructions, reproduction_spec
    from ..agents.react_verification import verification_instructions, verification_spec

if __package__ == "graph":
    from agents.contracts import VerificationAssessment
    from agents.react_runtime import InvocationDeadline, RuntimeFailure, run_specialist
    from agents.react_support import support_instructions, support_spec
    from agents.roles import COMMON, role_for
    from providers.model_factory import ModelFailure, get_model_adapter
    from storage import models as m
    from storage.database import ExecutionDisabled, NotFound, StorageUnavailable
    from storage.execution import ExecutionContext
    from storage.safety import canonical_json
else:
    from ..agents.contracts import VerificationAssessment
    from ..agents.react_runtime import (
        InvocationDeadline,
        RuntimeFailure,
        run_specialist,
    )
    from ..agents.react_support import support_instructions, support_spec
    from ..agents.roles import COMMON, role_for
    from ..providers.model_factory import ModelFailure, get_model_adapter
    from ..storage import models as m
    from ..storage.database import ExecutionDisabled, NotFound, StorageUnavailable
    from ..storage.execution import ExecutionContext
    from ..storage.safety import canonical_json


async def finalize(
    store,
    owner,
    lease,
    inv,
    findings,
    summary,
    context,
    ordinal,
    heartbeat,
    *,
    step_key=None,
):
    from .verification import evaluate

    if findings.challenge and lease.stage == "verification":
        await stop_heartbeat(store, owner, lease, heartbeat)
        await call_store(
            store,
            "append_event",
            owner,
            lease,
            "verification_challenged",
            {"challenge": findings.challenge},
            evidence_ids=summary.evidence_ids,
        )
        await call_store(
            store,
            "append_event",
            owner,
            lease,
            "follow_up_requested",
            {"request": findings.challenge},
            evidence_ids=summary.evidence_ids,
        )
        completion = {"step_key": step_key} if step_key is not None else {}
        await call_store(store, "complete_stage", owner, lease, summary, **completion)
        return
    if findings.replay_request:
        # Explicit model-selected input, never supplied or suggested by the oracle.
        replay = context.tools_for(f"action_{ordinal}_final_replay")[
            "run_checkout_quote"
        ]
        replay_result = await replay(**findings.replay_request.model_dump())
        if step_key is not None and (
            replay_result.replayed
            or replay_result.result.get("status") != "success"
            or replay_result.result.get("http_status") != 200
        ):
            # Multiple native turns share one fence. A successful preliminary
            # quote must not stand in for a failed or denied final fresh replay.
            raise RuntimeFailure("final_replay_unavailable")
    evidence, executions = await call_store(store, "execution_snapshot", owner, inv.id)
    if step_key is not None and findings.replay_request is not None:
        # Preserve every immutable observation and all gate rules. Native turns
        # share a fence: offer the explicitly selected final replay first rather
        # than allowing an earlier preliminary quote to win by retrieval order.
        evidence = tuple(
            sorted(evidence, key=lambda item: item.id not in replay_result.evidence_ids)
        )
    gate = evaluate(evidence, executions, lease, findings)
    if step_key is not None and gate.behavior in (
        "verified_regression",
        "not_reproduced_in_tested_scope",
    ):
        # Gate evidence order is policies, accepted replay, originals/baselines.
        # Fail closed if it fell through to a different current-fence quote.
        observations = {e.id for e in evidence if e.category == "checkout_observation"}
        accepted_replay = next(
            (i for i in gate.evidence_ids if i in observations), None
        )
        if (
            findings.replay_request is None
            or accepted_replay not in replay_result.evidence_ids
        ):
            raise RuntimeFailure("final_replay_not_verified")
    await stop_heartbeat(store, owner, lease, heartbeat)
    result = {
        "behavior": gate.behavior,
        "cause": "suspected" if gate.location else "unknown",
        "explanation": gate.explanation,
        "agent_assessment": findings.model_dump(mode="json"),
        "suspected_location": gate.location.model_dump(mode="json")
        if gate.location
        else None,
        "cause_limitation": "Source location is a hypothesis, not causal proof.",
        "evidence_ids": [str(i) for i in gate.evidence_ids],
        "checks": list(gate.checks),
        "duration_ms": max(
            0, round((datetime.now(UTC) - inv.created_at).total_seconds() * 1000)
        ),
    }
    host_findings = m.Findings(behavior=gate.behavior, cause=result["cause"])
    if gate.behavior == "verified_regression":
        assertion = await call_store(
            store,
            "record_assertion",
            owner,
            lease,
            m.VerifiedAssertion(
                independently_verified=True,
                statement=gate.explanation,
                evidence_ids=gate.evidence_ids,
            ),
        )
        description = (
            "Synthetic checkout investigation\n"
            + gate.explanation
            + "\n"
            + json.dumps(
                {
                    "checks": result["checks"],
                    "suspected_location": result["suspected_location"],
                }
            )
            + "\nProposed next action (agent): "
            + findings.next_action
            + "\nCustomer complaint (unverified report): "
            + inv.complaint
        )
        draft = m.EscalationDraft(
            title=findings.engineering_title or "Checkout investigation",
            description=description[:8000],
            evidence_ids=gate.evidence_ids,
        )
        await call_store(
            store,
            "prepare_review",
            owner,
            lease,
            draft,
            host_findings,
            assertion.id,
            summary=summary,
            result=result,
        )
    else:
        await call_store(
            store,
            "finish_investigation",
            owner,
            lease,
            summary,
            host_findings,
            result=result,
        )


async def record_assessment_updates(store, owner, lease, findings, ids):
    """Public observation updates, shared by custom and native stage completion."""
    for field, event in (
        ("hypothesis_updates", "hypothesis_revised"),
        ("contradictions", "contradiction_observed"),
    ):
        for text in getattr(findings, field, ()):
            await call_store(
                store,
                "append_event",
                owner,
                lease,
                event,
                {"public_update": text},
                evidence_ids=ids,
            )


async def react_investigator_turn(store, owner, lease, key, adapter, deadline):
    """One shared coordinator lifecycle for locally gated native specialists."""
    label = lease.stage.capitalize()
    definitions = {
        "support": (support_spec, support_instructions),
        "repository": (repository_spec, repository_instructions),
        "reproduction": (reproduction_spec, reproduction_instructions),
        "follow_up": (reproduction_spec, reproduction_instructions),
        "verification": (verification_spec, verification_instructions),
        "verification_recheck": (verification_spec, verification_instructions),
    }
    make_spec, make_instructions = definitions[lease.stage]
    try:
        async with keep_lease(store, owner, lease) as heartbeat:
            result = await run_specialist(
                store,
                owner,
                lease,
                key,
                spec=make_spec(),
                instructions=make_instructions(),
                deadline=deadline,
                adapter=adapter,
            )
            if result.outcome == "completed":
                findings = result.findings
                summary = m.StageSummary(
                    explanation=findings.summary,
                    evidence_ids=result.evidence_ids,
                    details=findings.model_dump(mode="json"),
                )
                if isinstance(findings, VerificationAssessment):
                    if findings.challenge and lease.stage == "verification_recheck":
                        raise RuntimeFailure("second_challenge_not_allowed")
                    if not findings.challenge and findings.replay_request is None:
                        # The unchanged gate recognizes current-fence observations;
                        # enforce the explicit final-replay contract before it runs.
                        _, executions = await call_store(
                            store, "execution_snapshot", owner, lease.investigation_id
                        )
                        if any(
                            t.stage == lease.stage
                            and t.fence == lease.fence
                            and t.tool_name == "run_checkout_quote"
                            and t.status == "succeeded"
                            and t.result.get("status") == "success"
                            for t in executions
                        ):
                            raise RuntimeFailure("final_replay_required")
                    inv = await call_store(
                        store, "get_investigation", owner, lease.investigation_id
                    )
                    await finalize(
                        store,
                        owner,
                        lease,
                        inv,
                        findings,
                        summary,
                        ExecutionContext(store, owner, lease),
                        result.calls[-1]["ordinal"],
                        heartbeat,
                        step_key=key,
                    )
                    if not findings.challenge:
                        # Existing terminal storage remains authoritative. A lost
                        # reply after its commit is already a no-op in advance().
                        await call_store(
                            store, "end_agent_step", owner, lease, key, findings.summary
                        )
                    return findings.summary
                await record_assessment_updates(
                    store, owner, lease, findings, result.evidence_ids
                )
                await stop_heartbeat(store, owner, lease, heartbeat)
                # Handoff and receipt commit together, including if the HTTP reply
                # is lost immediately after this transaction succeeds.
                await call_store(
                    store, "complete_stage", owner, lease, summary, step_key=key
                )
                return findings.summary
            update = (
                f"{label} paused safely; continue from recorded evidence "
                "with a new step key."
            )
            await call_store(
                store,
                "append_event",
                owner,
                lease,
                "hypothesis_proposed",
                {
                    "public_update": update,
                    "execution_outcome": "yielded",
                    "reason": result.reason,
                },
            )
        await call_store(store, "end_agent_step", owner, lease, key, update)
        return update
    except RuntimeFailure as error:
        code = str(error)
        payload = {"detail": code, "execution_outcome": "failed"}
        if hasattr(error, "diagnostics"):
            payload["validation_error"] = error.diagnostics
        await call_store(store, "append_event", owner, lease, "error", payload)
        if code in ("runtime_deadline_interrupted", "provider_failed_or_interrupted"):
            # An interrupted operation is not a clean yield. Keep the pending key
            # and fencing recovery semantics; never spend again on a browser retry.
            raise StorageUnavailable(
                f"{label} execution interrupted; inspect events and lease expiry "
                "before a new attempt"
            ) from None
        if code in ("model_budget_exhausted", "tool_budget_exhausted"):
            await call_store(
                store,
                "stop_agent_run",
                owner,
                lease,
                f"{label} exhausted its investigation budget.",
                environment_blocked=False,
            )
        await call_store(
            store,
            "end_agent_step",
            owner,
            lease,
            key,
            f"{label} findings rejected: " + code,
        )
        return f"{label} findings rejected: " + code
    except (ValueError, ValidationError, NotFound):
        update = f"{label} findings rejected: invalid payload or evidence citation."
        await call_store(
            store,
            "append_event",
            owner,
            lease,
            "error",
            {"detail": update, "execution_outcome": "failed"},
        )
        await call_store(store, "end_agent_step", owner, lease, key, update)
        return update


async def agent_turn(store, owner, inv_id, stage, key, adapter, *, deadline=None):
    engine = await call_store(store, "specialist_engine", owner, inv_id, stage)
    lease = await call_store(
        store, "claim_agent_step", owner, inv_id, stage, key, engine=engine
    )
    if lease is None:
        return "Previously completed step; no network actions repeated."
    if engine == "react_v1":
        deadline = deadline or InvocationDeadline(cleanup_seconds=15)
        if lease.stage in ("verification", "verification_recheck"):
            deadline = replace(deadline, finalization_seconds=20)
        async with asyncio.timeout_at(deadline.started + deadline.seconds):
            return await react_investigator_turn(
                store, owner, lease, key, adapter, deadline
            )
    update = ""
    try:
        async with keep_lease(store, owner, lease) as heartbeat:
            inv = await call_store(store, "get_investigation", owner, inv_id)
            context = ExecutionContext(store, owner, lease)
            schema, allowed, instructions = role_for(stage)
            registry = context.tools_for("schema_inspection_only")
            args_models = {n: argument_model(n, registry[n]) for n in allowed}
            tool_schemas = {
                n: model.model_json_schema() for n, model in args_models.items()
            }
            evidence, executions = await call_store(
                store, "execution_snapshot", owner, inv_id
            )
            prompt_context = model_context(
                inv, evidence, executions, stage, tool_schemas
            )
            settings = adapter.settings
            reservation = await call_store(
                store,
                "reserve",
                owner,
                lease,
                "model",
                "model_" + hashlib.sha256(key.encode()).hexdigest(),
                provider=settings.provider,
                model=settings.model,
            )
            if reservation is None:
                raise ModelFailure("Model budget exhausted; no provider call made")
            try:
                reply = await adapter.propose(
                    schema, COMMON + instructions, prompt_context
                )
            except ModelFailure:
                await call_store(
                    store,
                    "record_usage",
                    owner,
                    lease,
                    reservation.id,
                    outcome="unknown",
                )
                raise
            await call_store(
                store,
                "record_usage",
                owner,
                lease,
                reservation.id,
                outcome="succeeded",
                input_tokens=reply.input_tokens,
                output_tokens=reply.output_tokens,
            )
            canonical_json(reply.proposal, maximum=16000)
            decision = schema.model_validate_json(json.dumps(reply.proposal))
            update = decision.public_update
            await call_store(
                store,
                "append_event",
                owner,
                lease,
                "hypothesis_proposed",
                {
                    "public_update": update,
                    "provider": settings.provider,
                    "requested_model": settings.model,
                    "observed_model": reply.observed_model,
                },
            )
            # Validate every selection before dispatching *any* batch action.
            validated = []
            for action in decision.actions:
                if action.tool not in allowed:
                    raise ValueError("Tool is not allowed for this specialist")
                arguments = (
                    args_models[action.tool]
                    .model_validate_json(json.dumps(action.arguments))
                    .model_dump()
                )
                validated.append((action, arguments))
            if heartbeat.done():
                heartbeat.result()
            for index, (action, arguments) in enumerate(validated):
                await call_store(
                    store,
                    "append_event",
                    owner,
                    lease,
                    "hypothesis_proposed",
                    {"purpose": action.purpose, "tool": action.tool},
                )
                await context.tools_for(f"action_{reservation.ordinal}_{index}")[
                    action.tool
                ](**arguments)
            if decision.findings:
                findings = decision.findings
                ids = citation_ids(findings)
                visible_ids = {e.id for e in evidence if e.trust == "untrusted_data"}
                if not set(ids).issubset(visible_ids):
                    raise ValueError("Citations must name supplied original evidence")
                await call_store(store, "validate_citations", owner, inv_id, ids)
                summary = m.StageSummary(
                    explanation=findings.summary,
                    evidence_ids=ids,
                    details=findings.model_dump(mode="json"),
                )
                await record_assessment_updates(store, owner, lease, findings, ids)
                if isinstance(findings, VerificationAssessment):
                    await finalize(
                        store,
                        owner,
                        lease,
                        inv,
                        findings,
                        summary,
                        context,
                        reservation.ordinal,
                        heartbeat,
                    )
                else:
                    await stop_heartbeat(store, owner, lease, heartbeat)
                    await call_store(store, "complete_stage", owner, lease, summary)
        await call_store(store, "end_agent_step", owner, lease, key, update)
    except (ModelFailure, TimeoutError) as error:
        update = "Model or execution unavailable; no verified result was produced."
        await call_store(
            store,
            "stop_agent_run",
            owner,
            lease,
            update,
            environment_blocked="budget" not in str(error).lower(),
        )
        await call_store(store, "end_agent_step", owner, lease, key, update)
    except (ValueError, ValidationError, NotFound):
        update = (
            "Model proposal rejected: invalid action, payload or evidence citation."
        )
        await call_store(
            store, "append_event", owner, lease, "error", {"detail": update}
        )
        await call_store(store, "end_agent_step", owner, lease, key, update)
    return update


def build_graph(store, owner, inv_id, key, adapter, *, deadline=None):
    graph = StateGraph(GraphState)

    def coordinate(state):
        return {"stage": next_stage(state["completed"], state["requested_stage"])}

    graph.add_node("coordinate", coordinate)
    graph.add_edge(START, "coordinate")
    names = (
        "support",
        "repository",
        "reproduction",
        "verification",
        "follow_up",
        "verification_recheck",
    )
    for name in names:

        async def node(state, specialist=name):
            update = await agent_turn(
                store, owner, inv_id, specialist, key, adapter, deadline=deadline
            )
            return {"public_update": update}

        graph.add_node(name, node)
        graph.add_edge(name, END)
    graph.add_conditional_edges(
        "coordinate", lambda s: s["stage"], {**{n: n for n in names}, "done": END}
    )
    return graph.compile()


async def advance(store, owner, inv_id, key, requested_stage=None, *, adapter=None):
    request_started = time.monotonic()
    if not store.settings.ai_enabled:
        raise ExecutionDisabled("Investigation execution is disabled")
    inv = await call_store(store, "get_investigation", owner, inv_id)
    if inv.state.agent_steps.get(key) == "completed" or inv.status not in (
        "pending",
        "running",
        "awaiting_stage",
    ):
        return inv
    adapter = adapter or get_model_adapter()
    graph = build_graph(
        store,
        owner,
        inv_id,
        key,
        adapter,
        deadline=InvocationDeadline(started=request_started, cleanup_seconds=15),
    )
    try:
        with tracing_context(enabled=False):
            async with asyncio.timeout(105):
                await graph.ainvoke(
                    {
                        "completed": tuple(inv.state.stage_outputs),
                        "requested_stage": requested_stage,
                        "stage": "",
                        "public_update": "",
                    },
                    config={"recursion_limit": 4, "callbacks": []},
                )
    except TimeoutError:
        raise StorageUnavailable(
            "Step timed out; inspect events and lease expiry before a new attempt"
        ) from None
    return await call_store(store, "get_investigation", owner, inv_id)
