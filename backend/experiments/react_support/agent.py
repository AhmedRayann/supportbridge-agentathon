"""Isolated evaluator owns lifecycle; shared runtime owns guarded native turns."""

import asyncio
import json
from dataclasses import dataclass, field
from uuid import UUID

from langchain.agents import create_agent
from langchain.agents.structured_output import ToolStrategy
from langchain_core.messages import HumanMessage
from langsmith import tracing_context
from pydantic import ValidationError

from ...agents.contracts import SupportAssessment
from ...agents.react_runtime import (
    CitationCategoryFailure as CitationCategoryFailure,
)
from ...agents.react_runtime import (
    FinalFindingsFailure as FinalFindingsFailure,
)
from ...agents.react_runtime import (
    NativeSpec,
    ReActBoundary,
)
from ...agents.react_runtime import (
    RuntimeFailure as PrototypeFailure,
)
from ...agents.roles import COMMON, role_for
from ...graph.execution import call_store, keep_lease, model_context, stop_heartbeat
from ...providers.model_factory import get_model_adapter
from ...storage import models as m
from .instructions import SUPPORT_REFINEMENT, TOOL_DESCRIPTIONS
from .schemas import ARGUMENTS, SupportFindings


@dataclass
class Result:
    outcome: str
    findings: SupportAssessment | None = None
    error: str | None = None
    calls: list[dict] = field(default_factory=list)


class SupportBoundary(ReActBoundary):
    """Compatibility constructor for existing isolated evaluations."""

    def __init__(self, store, owner, lease, key, settings, max_tools, audit):
        super().__init__(
            store,
            owner,
            lease,
            key,
            settings,
            max_tools,
            audit,
            spec=NativeSpec("support", SupportFindings, ARGUMENTS, TOOL_DESCRIPTIONS),
        )


async def run_support(
    store,
    owner: UUID,
    investigation_id: UUID,
    key: str,
    *,
    adapter=None,
    max_tools=15,
    timeout=105,
    audit=lambda calls: None,
) -> Result:
    """Local host API only. Framework messages are ephemeral, never durability."""
    if type(max_tools) is not int or not 1 <= max_tools <= 60:
        raise ValueError("max_tools must be an integer from 1 through 60")
    if type(timeout) not in (int, float) or not 0 < timeout <= 105:
        raise ValueError("timeout must be positive and at most 105 seconds")
    inv = await call_store(store, "get_investigation", owner, investigation_id)
    adapter = adapter or get_model_adapter()
    if adapter.settings.action_mode != "native":
        raise PrototypeFailure("prototype_requires_explicit_native_mode")
    if getattr(adapter.client, "max_retries", 0) != 0:
        raise PrototypeFailure("provider_retries_must_be_disabled")
    lease = await call_store(
        store, "claim_agent_step", owner, investigation_id, "support", key
    )
    if lease is None:
        summary = inv.state.stage_outputs.get("support")
        findings = (
            SupportAssessment.model_validate_json(json.dumps(summary.details))
            if summary
            else None
        )
        return Result("already_completed", findings)
    boundary = SupportBoundary(
        store, owner, lease, key, adapter.settings, max_tools, audit
    )
    try:
        async with (
            asyncio.timeout(timeout),
            keep_lease(store, owner, lease) as heartbeat,
        ):
            evidence, executions = await call_store(
                store, "execution_snapshot", owner, investigation_id
            )
            context = model_context(inv, evidence, executions, "support", {})
            context.pop("tools")
            boundary.visible.update(UUID(e["evidence_id"]) for e in context["evidence"])
            instructions = (
                COMMON
                + role_for("support")[2]
                + SUPPORT_REFINEMENT
                + "\nUse the five native support tools to inspect evidence. "
                "After observing results, finish with SupportFindings, using only "
                "the immutable evidence_ids returned by the tools. Submit findings "
                "alone, never alongside a lookup. Do not claim a verified regression; "
                "your support assessment is a handoff for other specialists."
            )
            graph = create_agent(
                model=adapter.client,
                tools=boundary.build_tools(),
                system_prompt=instructions,
                middleware=[boundary],
                response_format=ToolStrategy(SupportFindings, handle_errors=False),
                name="support_investigator_experiment",
            )
            with tracing_context(enabled=False):
                output = await graph.ainvoke(
                    {"messages": [HumanMessage(json.dumps(context))]},
                    config={"callbacks": [], "recursion_limit": 100},
                )
            findings = output["structured_response"].internal()
            ids = await boundary.validate_findings(findings)
            await stop_heartbeat(store, owner, lease, heartbeat)
            await call_store(
                store,
                "complete_stage",
                owner,
                lease,
                m.StageSummary(
                    explanation=findings.summary,
                    evidence_ids=ids,
                    details=findings.model_dump(mode="json"),
                ),
            )
        await call_store(store, "end_agent_step", owner, lease, key, findings.summary)
        return Result("completed", findings, calls=boundary.calls)
    except (PrototypeFailure, ValidationError, TimeoutError) as error:
        code = (
            str(error) if isinstance(error, PrototypeFailure) else "bounded_run_failed"
        )
        payload = {"detail": code}
        if isinstance(error, CitationCategoryFailure):
            payload["citation_validation_error"] = error.diagnostics
            boundary.calls[-1]["citation_validation_error"] = error.diagnostics
            audit(boundary.calls)
        elif isinstance(error, FinalFindingsFailure):
            payload["finalization_validation_error"] = error.diagnostics
        await call_store(store, "append_event", owner, lease, "error", payload)
        await call_store(store, "end_agent_step", owner, lease, key, code)
        return Result("failed", error=code, calls=boundary.calls)
