"""Guarded native ReAct loop. The caller owns leases, heartbeat and completion."""

import asyncio
import hashlib
import json
import math
import re
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Literal
from uuid import UUID

from langchain.agents import create_agent
from langchain.agents.middleware import AgentMiddleware
from langchain.agents.structured_output import StructuredOutputError, ToolStrategy
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import StructuredTool
from langsmith import tracing_context
from pydantic import BaseModel, ValidationError

if __package__ == "agents":
    from graph.execution import call_store, citation_ids, model_context
    from providers.model_factory import _diagnostics, get_model_adapter
    from storage.execution import ExecutionContext
    from storage.safety import canonical_json
else:
    from ..graph.execution import call_store, citation_ids, model_context
    from ..providers.model_factory import _diagnostics, get_model_adapter
    from ..storage.execution import ExecutionContext
    from ..storage.safety import canonical_json

from .diagnostics import finalization_diagnostics, provider_error_diagnostics
from .repository_views import repository_payload
from .roles import role_for


def role_name(stage):
    return {"follow_up": "reproduction", "verification_recheck": "verification"}.get(
        stage, stage
    )


@dataclass(frozen=True)
class NativeSpec:
    """Host-only definitions, restricted to the existing specialist allowlist."""

    role: str
    findings: type[BaseModel]
    arguments: Mapping[str, type[BaseModel]]
    descriptions: Mapping[str, str]

    def __post_init__(self):
        if self.role not in ("support", "repository", "reproduction", "verification"):
            raise ValueError("Unknown specialist")
        if set(self.arguments) != set(role_for(self.role)[1]) or set(
            self.descriptions
        ) != set(self.arguments):
            raise ValueError("Native definitions must match the specialist allowlist")
        object.__setattr__(self, "arguments", MappingProxyType(dict(self.arguments)))
        object.__setattr__(
            self, "descriptions", MappingProxyType(dict(self.descriptions))
        )


class SafeYield(Exception):
    """Only raised before starting another operation, never for cancellation."""


@dataclass(frozen=True)
class InvocationDeadline:
    """Host window with cleanup and optional verifier-finalization headroom."""

    seconds: float = 105
    cleanup_seconds: float = 10
    finalization_seconds: float = 0
    started: float = field(default_factory=time.monotonic)

    def __post_init__(self):
        values = (self.seconds, self.cleanup_seconds, self.finalization_seconds)
        if any(type(v) not in (int, float) or not math.isfinite(v) for v in values):
            raise ValueError("Deadline values must be finite numbers")
        if (
            not 0 < self.seconds <= 105
            or not 0 < self.cleanup_seconds < self.seconds
            or not 0 <= self.finalization_seconds < self.seconds - self.cleanup_seconds
        ):
            raise ValueError("Deadline must retain positive work and cleanup headroom")

    @property
    def work_end(self):
        return self.started + self.seconds - self.cleanup_seconds

    @property
    def remaining(self):
        return self.work_end - time.monotonic()

    def require(self, seconds, reason):
        if self.remaining <= seconds + self.finalization_seconds:
            raise SafeYield(reason)


@dataclass
class RuntimeResult:
    outcome: Literal["completed", "yielded"]
    findings: BaseModel | None = None
    evidence_ids: tuple[UUID, ...] = ()
    reason: str | None = None
    calls: list[dict] = field(default_factory=list)


class RuntimeFailure(RuntimeError):
    """A fixed public code, never a provider exception or arbitrary response text."""


class CitationVisibilityFailure(RuntimeFailure):
    """Identify rejected fields and UUID fingerprints, never final arguments."""

    def __init__(self, findings, visible):
        super().__init__("findings_cite_unseen_evidence")
        cited = set(citation_ids(findings))
        unseen = cited - visible
        references = []
        fields = {
            "evidence_ids": findings.evidence_ids,
            "policy_evidence_ids": getattr(findings, "policy_evidence_ids", ()),
        }
        location = getattr(findings, "suspected_location", None)
        if location is not None:
            fields["suspected_location.evidence_id"] = (location.evidence_id,)
        for field_name, ids in fields.items():
            for index, evidence_id in enumerate(ids):
                if evidence_id in unseen:
                    references.append(
                        {
                            "field": field_name,
                            "index": index,
                            "reference_sha256": hashlib.sha256(
                                str(evidence_id).encode()
                            ).hexdigest(),
                        }
                    )
        self.diagnostics = {
            "stage": "final_findings_visibility",
            "visible_count": len(visible),
            "visible_set_sha256": hashlib.sha256(
                json.dumps(sorted(map(str, visible)), separators=(",", ":")).encode()
            ).hexdigest(),
            "cited_unique_count": len(cited),
            "unseen_unique_count": len(unseen),
            "references": references[:8],
            "references_truncated": len(references) > 8,
        }
        canonical_json(self.diagnostics, maximum=4096)


class CitationCategoryFailure(RuntimeFailure):
    """Bounded host metadata about one rejected citation; no observation payload."""

    def __init__(self, field, item):
        super().__init__("invalid_evidence_category")
        self.diagnostics = {
            "field": field,
            "evidence_id": str(item.id),
            "observed_category": item.category,
            "content_trust": item.trust,
        }
        canonical_json(self.diagnostics, maximum=1024)


class FinalFindingsFailure(RuntimeFailure):
    def __init__(self, diagnostics):
        super().__init__("invalid_final_findings")
        self.diagnostics = diagnostics


class ReActBoundary(AgentMiddleware):
    """One middleware instance per fenced invocation; no shared mutable run state."""

    def __init__(
        self,
        store,
        owner,
        lease,
        key,
        settings,
        max_tools,
        audit,
        *,
        spec,
        deadline=None,
    ):
        self.spec, self.deadline = spec, deadline
        if lease is not None and role_name(lease.stage) != spec.role:
            raise RuntimeFailure("specialist_role_mismatch")
        if type(max_tools) is not int or not 1 <= max_tools <= 60:
            raise ValueError("max_tools must be an integer from 1 through 60")
        self.store, self.owner, self.lease = store, owner, lease
        self.context = ExecutionContext(store, owner, lease)
        self.prefix = hashlib.sha256(key.encode()).hexdigest()[:16]
        self.settings, self.max_tools, self.audit = settings, max_tools, audit
        self.calls, self.admitted, self.visible = [], {}, set()
        self.selected_count = 0
        self.dispatch_lock = asyncio.Lock()
        self.active_key = None

    def build_tools(self):

        def make(name):
            async def invoke(**arguments):
                if self.active_key is None:
                    raise RuntimeFailure("tool_execution_not_admitted")
                if name == "read_evidence":
                    # Native JSON carries a validated UUID string; the existing
                    # strict Python wrapper requires a UUID object. No other
                    # argument types or tool contracts are coerced.
                    arguments = {"evidence_id": UUID(arguments["evidence_id"])}
                result = await self.context.tools_for(self.active_key)[name](
                    **arguments
                )
                envelope = result.model_dump(mode="json")
                if self.spec.role == "repository":
                    envelope["result"] = repository_payload(
                        "tool_result", envelope["result"]
                    )
                envelope["evidence"] = []
                for evidence_id in result.evidence_ids:
                    item = await call_store(
                        self.store,
                        "get_evidence",
                        self.owner,
                        self.lease.investigation_id,
                        evidence_id,
                    )
                    if item.trust != "untrusted_data":
                        raise RuntimeFailure("invalid_evidence_category")
                    envelope["evidence"].append(
                        {
                            "evidence_id": str(item.id),
                            "category": item.category,
                            "source_id": item.source_id,
                        }
                    )
                canonical_json(envelope, maximum=262144)
                self.visible.update(result.evidence_ids)
                return envelope

            return StructuredTool.from_function(
                name=name,
                description=self.spec.descriptions[name],
                coroutine=invoke,
                args_schema=self.spec.arguments[name],
                infer_schema=False,
            )

        return [make(name) for name in sorted(self.spec.arguments)]

    def guard(self, message, ordinal):
        if not isinstance(message, AIMessage) or message.invalid_tool_calls:
            raise RuntimeFailure("invalid_native_tool_calls")
        calls = message.tool_calls
        if not calls:
            raise RuntimeFailure("missing_native_tool_call_or_findings")
        if len(calls) > 3:
            raise RuntimeFailure("too_many_actions_in_decision")
        seen, admitted = set(), {}
        final = any(c["name"] == self.spec.findings.__name__ for c in calls)
        if final and len(calls) != 1:
            raise RuntimeFailure("findings_mixed_with_actions")
        for index, call in enumerate(calls):
            call_id, name, args = call.get("id"), call.get("name"), call.get("args")
            if (
                not isinstance(call_id, str)
                or not 1 <= len(call_id) <= 200
                or call_id in seen
                or not isinstance(args, dict)
            ):
                raise RuntimeFailure("invalid_tool_call_identity_or_arguments")
            seen.add(call_id)
            if final:
                finding = self.spec.findings.model_validate(args).internal()
                canonical_json(finding.model_dump(mode="json"), maximum=16000)
            else:
                if name not in self.spec.arguments:
                    raise RuntimeFailure("unauthorized_tool")
                arguments = self.spec.arguments[name].model_validate(args).model_dump()
                canonical_json(arguments, maximum=2048)
                admitted[call_id] = (
                    name,
                    arguments,
                    f"react_tool_{self.prefix}_{ordinal}_{index}",
                )
        if self.selected_count + len(admitted) > self.max_tools:
            raise RuntimeFailure("tool_budget_exhausted")
        self.selected_count += len(admitted)
        self.admitted = admitted
        return [{"tool": n, "arguments": a} for n, a, _ in admitted.values()]

    async def awrap_model_call(self, request, handler):
        if self.deadline:
            self.deadline.require(48, "deadline_before_model")
        context_bytes = sum(
            len(str(m.content).encode())
            + len(json.dumps(getattr(m, "tool_calls", [])).encode())
            for m in request.messages
        )
        if context_bytes > 180000:
            raise RuntimeFailure("model_context_exceeds_bound")
        # Framework retries/format repairs must never create unreserved requests.
        reservation = await call_store(
            self.store,
            "reserve",
            self.owner,
            self.lease,
            "model",
            f"react_model_{self.prefix}_{len(self.calls) + 1}",
            provider=self.settings.provider,
            model=self.settings.model,
        )
        if reservation is None:
            raise RuntimeFailure("model_budget_exhausted")
        started = time.monotonic()
        record = {
            "ordinal": reservation.ordinal,
            "outcome": "started",
            "provider": self.settings.provider,
            "requested_model": self.settings.model,
            "input_metrics": {
                "guard_message_bytes": context_bytes,
                "message_count": len(request.messages),
                "tool_message_count": sum(
                    isinstance(m, ToolMessage) for m in request.messages
                ),
            },
        }
        self.calls.append(record)
        self.audit(self.calls)
        response = None
        failure = None
        handler_returned = False
        call_timeout = asyncio.timeout(
            min(48, self.deadline.remaining) if self.deadline else 48
        )
        try:
            async with call_timeout:
                response = await handler(request)
                handler_returned = True
            message = next(m for m in response.result if isinstance(m, AIMessage))
        except StructuredOutputError as error:
            message = error.ai_message
            failure = "invalid_final_findings"
            record["finalization_validation_error"] = finalization_diagnostics(
                error, self.spec.findings
            )
        except (Exception, asyncio.CancelledError) as error:
            record.update(
                outcome="unknown",
                error="provider_failed_or_interrupted",
                duration_seconds=round(time.monotonic() - started, 3),
                provider_error=provider_error_diagnostics(
                    error,
                    handler_returned=handler_returned,
                    timeout_expired=call_timeout.expired(),
                ),
            )
            self.audit(self.calls)
            try:
                async with asyncio.timeout(5):
                    await call_store(
                        self.store,
                        "record_usage",
                        self.owner,
                        self.lease,
                        reservation.id,
                        outcome="unknown",
                    )
            except Exception:
                # A reservation left 'reserved' is still consumed/uncertain.
                # Preserve cancellation rather than replacing it with a DB error.
                if not isinstance(error, asyncio.CancelledError):
                    raise
            self.audit(self.calls)
            if isinstance(error, asyncio.CancelledError):
                raise
            raise RuntimeFailure("provider_failed_or_interrupted") from None
        diagnostics = _diagnostics(message, self.spec.findings, "native")
        observed = message.response_metadata.get("model_name")
        if not isinstance(observed, str) or not re.fullmatch(
            r"[A-Za-z0-9_./:@-]{1,200}", observed
        ):
            observed = None
        canonical_json({"observed_model": observed}, maximum=512)
        record.update(
            outcome="returned",
            provider_response_received=True,
            duration_seconds=round(time.monotonic() - started, 3),
            observed_model=observed,
            response_diagnostics=diagnostics,
            # ToolStrategy offers only this specialist's tools and final function.
            allowed_functions=sorted(self.spec.arguments)
            + [self.spec.findings.__name__],
        )
        await call_store(
            self.store,
            "record_usage",
            self.owner,
            self.lease,
            reservation.id,
            outcome="failed" if failure else "succeeded",
            input_tokens=diagnostics["input_tokens"],
            output_tokens=diagnostics["output_tokens"],
        )
        self.audit(self.calls)
        if failure:
            raise FinalFindingsFailure(record["finalization_validation_error"])
        try:
            selected = self.guard(message, reservation.ordinal)
        except (ValidationError, ValueError):
            raise RuntimeFailure("invalid_tool_arguments_or_findings") from None
        record["selected_actions"] = selected
        record["final_findings_submitted"] = not bool(selected)
        self.audit(self.calls)
        await call_store(
            self.store,
            "append_event",
            self.owner,
            self.lease,
            "hypothesis_proposed",
            {"selected_actions": selected, "final_findings_submitted": not selected},
        )
        if self.deadline:
            try:
                # Full batch admission is all-or-none. Fifteen seconds is the
                # existing external-tool upper bound, not a new network timeout.
                self.deadline.require(15 * len(selected), "deadline_before_tools")
            except SafeYield:
                self.admitted.clear()
                record["dispatch_outcome"] = "not_dispatched_deadline"
                self.audit(self.calls)
                raise
        return response

    async def awrap_tool_call(self, request, handler):
        # ToolNode may dispatch in parallel. Serialize the admitted batch, keeping
        # host keys and validation outside model-controlled tool arguments.
        async with self.dispatch_lock:
            selected = self.admitted.pop(request.tool_call.get("id"), None)
            if selected is None:
                raise RuntimeFailure("tool_execution_not_admitted")
            name, arguments, key = selected
            if (
                request.tool_call.get("name") != name
                or self.spec.arguments[name]
                .model_validate(request.tool_call.get("args"))
                .model_dump()
                != arguments
            ):
                raise RuntimeFailure("tool_call_changed_after_validation")
            self.active_key = key
            try:
                if self.deadline:
                    async with asyncio.timeout(min(15, self.deadline.remaining)):
                        return await handler(request)
                return await handler(request)
            finally:
                self.active_key = None

    async def validate_findings(self, findings):
        ids = set(citation_ids(findings))
        policy_ids = getattr(findings, "policy_evidence_ids", ())
        if not ids.issubset(self.visible):
            error = CitationVisibilityFailure(findings, self.visible)
            if self.calls:
                self.calls[-1]["citation_validation_error"] = error.diagnostics
                self.audit(self.calls)
            raise error
        await call_store(
            self.store,
            "validate_citations",
            self.owner,
            self.lease.investigation_id,
            ids,
        )
        for evidence_id in sorted(ids, key=str):
            item = await call_store(
                self.store,
                "get_evidence",
                self.owner,
                self.lease.investigation_id,
                evidence_id,
            )
            if item.trust != "untrusted_data" or (
                evidence_id in policy_ids and item.category != "policy_section"
            ):
                field = (
                    "policy_evidence_ids"
                    if evidence_id in policy_ids
                    else "evidence_ids"
                )
                raise CitationCategoryFailure(field, item)
        location = getattr(findings, "suspected_location", None)
        if location is not None:
            # Reuse the host's unchanged provenance check; never expose this
            # function, oracle imports or assertion material as investigation tools.
            if __package__ == "agents":
                from graph.verification import check_location
            else:
                from ..graph.verification import check_location
            source = await call_store(
                self.store,
                "get_evidence",
                self.owner,
                self.lease.investigation_id,
                location.evidence_id,
            )
            if check_location(location, [source]) is None:
                raise RuntimeFailure("invalid_suspected_location")
        return tuple(sorted(ids, key=str))


async def run_specialist(
    store,
    owner,
    lease,
    key,
    *,
    spec,
    instructions,
    deadline,
    adapter=None,
    max_tools=15,
    audit=lambda calls: None,
) -> RuntimeResult:
    """Run on a caller-owned lease. Never heartbeat, complete or end its receipt.

    Migrated specialists run only in authorized local evaluation storage. The
    caller awaits its heartbeat and finalizes/records outcomes under the same fence.
    """
    adapter = adapter or get_model_adapter()
    if adapter.settings.action_mode != "native":
        raise RuntimeFailure("runtime_requires_explicit_native_mode")
    if getattr(adapter.client, "max_retries", 0) != 0:
        raise RuntimeFailure("provider_retries_must_be_disabled")
    boundary = ReActBoundary(
        store,
        owner,
        lease,
        key,
        adapter.settings,
        max_tools,
        audit,
        spec=spec,
        deadline=deadline,
    )
    try:
        async with asyncio.timeout_at(deadline.work_end):
            inv = await call_store(
                store, "get_investigation", owner, lease.investigation_id
            )
            if (
                inv.state.active_steps.get(lease.stage) != key
                or inv.state.agent_steps.get(key) != "pending"
            ):
                raise RuntimeFailure("runtime_requires_active_caller_receipt")
            evidence, executions = await call_store(
                store,
                "execution_snapshot",
                owner,
                lease.investigation_id,
            )
            context = model_context(
                inv,
                evidence,
                executions,
                lease.stage,
                {},
                repository_view=spec.role == "repository",
            )
            context.pop("tools")
            boundary.visible.update(UUID(e["evidence_id"]) for e in context["evidence"])
            graph = create_agent(
                model=adapter.client,
                tools=boundary.build_tools(),
                system_prompt=instructions,
                middleware=[boundary],
                response_format=ToolStrategy(spec.findings, handle_errors=False),
                name=spec.role + "_investigator",
            )
            with tracing_context(enabled=False):
                output = await graph.ainvoke(
                    {"messages": [HumanMessage(json.dumps(context))]},
                    config={"callbacks": [], "recursion_limit": 100},
                )
            findings = output["structured_response"].internal()
            ids = await boundary.validate_findings(findings)
            if spec.role == "verification":
                deadline.require(0, "deadline_before_verifier_finalization")
            return RuntimeResult("completed", findings, ids, calls=boundary.calls)
    except SafeYield as error:
        return RuntimeResult("yielded", reason=str(error), calls=boundary.calls)
    except TimeoutError:
        # An operation was cancelled; never mislabel this as a clean yield.
        raise RuntimeFailure("runtime_deadline_interrupted") from None
