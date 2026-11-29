"""Controlled ReAct decisions, real tools/HTTP and disposable PostgreSQL.

These fixtures do not establish genuine live-model investigative quality.
"""

import asyncio
import json
import multiprocessing
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from types import SimpleNamespace
from uuid import UUID, uuid4

import httpx
import pytest
from google.genai import types
from langchain.agents import create_agent
from langchain.agents.structured_output import (
    StructuredOutputValidationError,
    ToolStrategy,
)
from langchain_core.messages import HumanMessage
from langsmith import tracing_context
from pydantic import ValidationError

from backend.agents import react_runtime
from backend.agents.contracts import (
    RepositoryAssessment,
    ReproductionAssessment,
    SupportAssessment,
)
from backend.agents.react_reproduction import reproduction_spec
from backend.agents.reproduction_schemas import (
    ARGUMENTS,
    EvidenceArguments,
    ReproductionFindings,
)
from backend.graph import workflow
from backend.main import app
from backend.providers.model_factory import ModelAdapter, ProviderSettings
from backend.storage import models as m
from backend.storage.database import (
    Conflict,
    Database,
    ExecutionDisabled,
    Settings,
    StorageConfigurationError,
)
from backend.storage.execution import ExecutionContext
from backend.storage.migrate import migrate
from backend.storage.repository import Store
from backend.storage.router import get_store
from backend.storage.safety import content_hash
from backend.tests import test_react_repository as repository_tests
from backend.tests import test_react_support_workflow as support_tests
from backend.tests import test_storage_postgres as postgres_fixtures
from backend.tests.test_agent_http import loopback_checkout as loopback_checkout
from backend.tests.test_agents_postgres import ControlledModel
from backend.tests.test_react_support import (
    ControlledChat,
    adapter,
    calls,
    observations,
)
from backend.tools import _http

pg_store = postgres_fixtures.store
api = support_tests.api
repository_http = repository_tests.repository_http


@pytest.fixture
def local_store(pg_store):
    settings = replace(pg_store.settings, reproduction_engine="react_v1")
    with Database.local_evaluation(settings) as database:
        migrate(database)
        yield Store(database)


def initial_context(messages):
    return json.loads(next(m.content for m in messages if isinstance(m, HumanMessage)))


def reproduction_finish(messages, **updates):
    records = initial_context(messages)["evidence"] if messages else []
    records += [e for item in observations(messages) for e in item["evidence"]]
    result = {
        "summary": "Report observed checkout behavior within the tested scope.",
        "evidence_ids": list(dict.fromkeys(e["evidence_id"] for e in records)),
        "hypotheses": [],
        "limitations": ["Observations do not establish code causation."],
        "tested_scope": [],
        "contradictions": [],
        "hypothesis_updates": [],
    }
    result.update(updates)
    return calls(("ReproductionFindings", result))


def decision(subtotal=11000, discount=15, *, adaptive=False):
    """Explicit controlled model; selection branches on actual returned responses."""

    def decide(messages):
        context, seen = initial_context(messages), observations(messages)
        assert {"support", "repository"} <= set(context["handoffs"])
        quotes = [x["result"] for x in seen if "request" in x["result"]]
        arguments = {"subtotal_cents": subtotal, "discount_percent": discount}
        if not seen:
            ticket = next(
                e for e in context["evidence"] if e["category"] == "support_ticket"
            )
            return calls(
                ("read_evidence", {"evidence_id": ticket["evidence_id"]}),
                ("run_checkout_quote", {"release": "v1.0", **arguments}),
            )
        assert seen[0]["result"]["category"] == "support_ticket"
        assert seen[0]["result"]["payload"]["ticket_id"]
        if len(quotes) == 1 and quotes[0]["status"] == "success":
            return calls(("run_checkout_quote", {"release": "v1.1", **arguments}))
        valid = [x for x in quotes if x["status"] == "success"]
        differs = len({x["response"]["total_cents"] for x in valid[:2]}) > 1
        if adaptive and len(valid) == 2:
            # A changed input is selected only after inspecting the comparison.
            changed = 5 if differs else 0
            return calls(
                (
                    "run_checkout_quote",
                    {"release": "v1.1", **arguments, "discount_percent": changed},
                )
            )
        return reproduction_finish(
            messages,
            tested_scope=[
                f"Observed totals: {[x['response']['total_cents'] for x in valid]}"
            ],
            contradictions=["Observed release totals differ for equivalent inputs."]
            if differs
            else [],
            hypothesis_updates=["Revise the release-equivalence hypothesis."]
            if differs
            else ["Restrict the finding to the observations in this scope."],
            limitations=["HTTP failures do not establish a defect."]
            if len(valid) < 2
            else ["Source causation remains unproven."],
        )

    return decide


class ReproductionAdapter:
    def __init__(self, decide=None, *, subtotal=11000, discount=15, challenge=False):
        selected = adapter(
            ControlledChat(decide=decide or decision(subtotal, discount))
        )
        self.client, self.settings = selected.client, selected.settings
        self.custom = ControlledModel(subtotal, discount, challenge=challenge)

    async def propose(self, *args):
        return await self.custom.propose(*args)


async def step(api, inv, key="repro_step_001"):
    return await support_tests.step(api, inv, key)


async def prepared(api):
    """Host fixture seeds real investigator tools/typed handoffs, no model claims."""
    inv = await support_tests.create(api)
    owner = api.store.resolve_session(api.client.cookies.get("sb_session"))
    for role in ("support", "repository"):
        lease = api.store.acquire_stage(owner.id, inv["id"], role, "prepare_" + role)
        context = ExecutionContext(api.store, owner.id, lease)
        ids = []
        selections = (
            [
                ("get_support_ticket", {"ticket_id": "TKT-1001"}),
                ("get_policy_document", {"document_id": "POL-100"}),
                ("get_policy_document", {"document_id": "POL-110"}),
            ]
            if role == "support"
            else [("list_checkout_releases", {})]
        )
        for n, (tool, arguments) in enumerate(selections):
            result = await context.tools_for(f"prepare_{role}_{n:03}")[tool](
                **arguments
            )
            ids.extend(result.evidence_ids)
        details = {
            "summary": "Recorded evidence is available; hypotheses require testing.",
            "evidence_ids": [str(x) for x in ids],
            "limitations": ["No behavioral verification by investigators."],
        }
        if role == "support":
            details["symptom"] = (
                "Customer-reported checkout amount requires investigation."
            )
            details = SupportAssessment.model_validate_json(
                json.dumps(details)
            ).model_dump(mode="json")
        else:
            details = RepositoryAssessment.model_validate_json(
                json.dumps(details)
            ).model_dump(mode="json")
        api.store.complete_stage(
            owner.id,
            lease,
            m.StageSummary(
                explanation=details["summary"], evidence_ids=tuple(ids), details=details
            ),
        )
    return inv, owner


@pytest.fixture
def quote_http(monkeypatch):
    requests = []
    monkeypatch.setenv("SANDBOX_API_BASE_URL", "http://127.0.0.1:8000")

    async def respond(request):
        assert request.method == "POST"
        assert request.url.host == "127.0.0.1"
        assert request.url.path == "/svc/api/sandbox/quote"
        requests.append(json.loads(request.content))
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://localhost"
        ) as client:
            return await client.post(request.url.path, json=requests[-1])

    monkeypatch.setattr(
        _http,
        "_client",
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(respond),
            trust_env=False,
            follow_redirects=False,
        ),
    )
    return requests


def test_strict_findings_and_uuid_wire_contract():
    data = reproduction_finish([]).tool_calls[0]["args"]
    findings = ReproductionFindings.model_validate(data).internal()
    assert isinstance(findings, ReproductionAssessment)
    assert findings.model_dump(mode="json") == data
    for field, value in (
        ("tested_scope", ["x"] * 7),
        ("summary", "x" * 1501),
        ("evidence_ids", ["not-a-uuid"]),
        ("extra", True),
    ):
        with pytest.raises(ValidationError):
            ReproductionFindings.model_validate({**data, field: value})
    for invalid in (str(uuid4()) + "x", True, 123, "../oracle"):
        with pytest.raises(ValidationError):
            EvidenceArguments(evidence_id=invalid)


def test_only_host_local_settings_can_select_reproduction(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://unused@127.0.0.1:5432/db")
    monkeypatch.setenv("REPRODUCTION_SPECIALIST_ENGINE", "react_v1")
    configured = Settings.from_env()
    assert configured.reproduction_engine == "react_v1"
    with pytest.raises(StorageConfigurationError):
        Store(Database(configured)).create_investigation(
            uuid4(), m.CreateInvestigation(complaint="Question"), "deny_ordinary_001"
        )
    for invalid in ("react", "custom ", True):
        with pytest.raises(StorageConfigurationError):
            replace(configured, reproduction_engine=invalid)
    assert Settings(configured.database_url).reproduction_engine == "custom"
    assert Settings(configured.database_url).model_limit == 15


def test_actual_sdk_declarations_for_uuid_and_checkout_arguments():
    selected = ModelAdapter(
        ProviderSettings("gemini", "gemini-2.5-flash", "offline-only")
    )
    boundary = react_runtime.ReActBoundary(
        None,
        None,
        None,
        "native_schema_001",
        selected.settings,
        15,
        lambda _: None,
        spec=reproduction_spec(),
    )
    bound = selected.client.bind_tools([*boundary.build_tools(), ReproductionFindings])
    prepared_request = selected.client._prepare_request(
        [HumanMessage("Inspect")], **bound.kwargs
    )
    functions = {
        d.name: d for d in prepared_request["config"].tools[0].function_declarations
    }
    assert set(functions) == {*ARGUMENTS, "ReproductionFindings"}
    quote = functions["run_checkout_quote"].parameters
    assert set(quote.properties) == {"release", "subtotal_cents", "discount_percent"}
    assert quote.properties["subtotal_cents"].type == types.Type.INTEGER
    assert quote.properties["release"].enum == ["v1.0", "v1.1"]
    read = functions["read_evidence"].parameters
    assert read.properties["evidence_id"].type == types.Type.STRING
    assert read.required == ["evidence_id"]
    final = functions["ReproductionFindings"].parameters
    assert set(final.required) == set(ReproductionFindings.model_fields)
    assert final.properties["evidence_ids"].items.type == types.Type.STRING


@pytest.mark.anyio
async def test_installed_sdk_preserves_native_evidence_uuid_argument(monkeypatch):
    selected = ModelAdapter(
        ProviderSettings("gemini", "gemini-2.5-flash", "offline-only")
    )
    evidence_id = str(uuid4())

    async def generate_content(**kwargs):
        return types.GenerateContentResponse(
            candidates=[
                types.Candidate(
                    content=types.Content(
                        role="model",
                        parts=[
                            types.Part.from_function_call(
                                name="read_evidence", args={"evidence_id": evidence_id}
                            )
                        ],
                    ),
                    finish_reason="STOP",
                )
            ]
        )

    monkeypatch.setattr(
        selected.client.async_client.models, "generate_content", generate_content
    )
    boundary = react_runtime.ReActBoundary(
        None,
        None,
        None,
        "native_uuid_001",
        selected.settings,
        15,
        lambda _: None,
        spec=reproduction_spec(),
    )
    with tracing_context(enabled=False):
        response = await selected.client.bind_tools(boundary.build_tools()).ainvoke(
            [HumanMessage("Inspect evidence")]
        )
    assert not response.invalid_tool_calls
    call = response.tool_calls[0]
    assert call["name"] == "read_evidence"
    assert EvidenceArguments.model_validate(call["args"]).evidence_id == evidence_id


@pytest.mark.anyio
@pytest.mark.parametrize("invalid", [False, True])
async def test_installed_sdk_framework_final_validation(monkeypatch, invalid):
    selected = ModelAdapter(
        ProviderSettings("gemini", "gemini-2.5-flash", "offline-only")
    )
    data = reproduction_finish([]).tool_calls[0]["args"]
    if invalid:
        data["contradictions"] = ["x"] * 7
    requested = []

    async def generate_content(**kwargs):
        requested.append(True)
        return types.GenerateContentResponse(
            candidates=[
                types.Candidate(
                    content=types.Content(
                        role="model",
                        parts=[
                            types.Part.from_function_call(
                                name="ReproductionFindings", args=data
                            )
                        ],
                    ),
                    finish_reason="STOP",
                )
            ]
        )

    monkeypatch.setattr(
        selected.client.async_client.models, "generate_content", generate_content
    )
    graph = create_agent(
        selected.client,
        tools=[],
        response_format=ToolStrategy(ReproductionFindings, handle_errors=False),
    )
    with tracing_context(enabled=False):
        if invalid:
            with pytest.raises(StructuredOutputValidationError):
                await graph.ainvoke({"messages": [HumanMessage("Inspect")]})
        else:
            result = await graph.ainvoke({"messages": [HumanMessage("Inspect")]})
            assert isinstance(
                result["structured_response"].internal(), ReproductionAssessment
            )
    assert len(requested) == 1


@pytest.mark.anyio
@pytest.mark.postgresql
@pytest.mark.parametrize(
    "native_support,native_repository",
    [(False, False), (True, False), (False, True), (True, True)],
)
async def test_actual_workflow_mixed_handoffs_and_custom_verifier(
    api,
    repository_http,
    native_support,
    native_repository,
):
    api.store.settings = replace(
        api.store.settings,
        support_engine="react_v1" if native_support else "custom",
        repository_engine="react_v1" if native_repository else "custom",
    )
    repro_decision = decision()

    def select(messages):
        stage = initial_context(messages)["stage"]
        if stage == "support":
            return support_tests.support_decision(messages)
        if stage == "repository":
            return repository_tests.repo_decision(messages)
        return repro_decision(messages)

    selected = ReproductionAdapter(select)
    api.selected[0] = selected
    inv = await support_tests.create(api)
    state = inv
    for n in range(12):
        response = await step(api, inv, f"mixed_repro_{n:03}")
        assert response.status_code == 200, response.text
        state = response.json()
        if state["findings"]:
            break
    assert state["status"] == "awaiting_review", state
    assert state["findings"]["behavior"] == "verified_regression"
    assert state["model_call_count"] == 10 and state["experiment_count"] == 3
    assert "VerificationDecision" in {c[0] for c in selected.custom.calls}
    assert "ReproductionDecision" not in {c[0] for c in selected.custom.calls}
    handoff = state["state"]["stage_outputs"]["reproduction"]["details"]
    assert handoff["contradictions"] and handoff["hypothesis_updates"]
    context = initial_context(selected.client.seen[-1])
    assert {"support", "repository"} <= set(context["handoffs"])
    assert not any(e["category"] == "verified_assertion" for e in context["evidence"])
    owner = api.store.resolve_session(api.client.cookies.get("sb_session"))
    events, after = [], 0
    while True:
        page = api.store.list_events(owner.id, inv["id"], after=after, limit=100)
        events.extend(page.events)
        if page.next_after is None:
            break
        after = page.next_after
    assert any(e.event_type == "hypothesis_revised" for e in events)
    assert any(e.event_type == "contradiction_observed" for e in events)
    count = state["model_call_count"]
    assert (await step(api, inv, "mixed_repro_000")).json()["model_call_count"] == count


@pytest.mark.anyio
@pytest.mark.postgresql
async def test_native_decisions_use_real_loopback_http_and_original_evidence(
    api, loopback_checkout
):
    inv, owner = await prepared(api)
    api.selected[0] = ReproductionAdapter()
    response = await step(api, inv)
    assert response.status_code == 200, response.text
    assert response.json()["model_call_count"] == 3
    evidence, tools = api.store.execution_snapshot(owner.id, inv["id"])
    actual = [e for e in evidence if e.category == "checkout_observation"]
    assert [e.payload["response"]["total_cents"] for e in actual] == [9350, 10100]
    for item in actual:
        assert item.payload["url"] == loopback_checkout + "/svc/api/sandbox/quote"
        assert item.payload["http_status"] == 200 and item.content_hash == content_hash(
            item.payload
        )
        assert item.execution_id in {t.id for t in tools}
    read = next(t for t in tools if t.tool_name == "read_evidence")
    assert read.status == "succeeded"
    assert read.result["id"] == read.arguments["evidence_id"]
    assert UUID(read.arguments["evidence_id"])
    assert (await step(api, inv)).json()["experiment_count"] == 2
    final = (await step(api, inv, "http_verify_001")).json()
    assert final["findings"]["behavior"] == "verified_regression"
    assert final["experiment_count"] == 3


@pytest.mark.anyio
@pytest.mark.postgresql
@pytest.mark.parametrize(
    "subtotal,discount,changed", [(11000, 15, 5), (11000, 5, 0), (8000, 15, 0)]
)
async def test_observations_drive_changed_input_and_hypothesis_updates(
    api, quote_http, subtotal, discount, changed
):
    inv, _ = await prepared(api)
    api.selected[0] = ReproductionAdapter(decision(subtotal, discount, adaptive=True))
    response = await step(api, inv)
    details = response.json()["state"]["stage_outputs"]["reproduction"]["details"]
    assert quote_http[-1]["discount_percent"] == changed
    assert len(quote_http) == response.json()["experiment_count"] == 3
    assert bool(details["contradictions"]) == (changed == 5)
    assert details["hypothesis_updates"] and details["tested_scope"]


@pytest.mark.anyio
@pytest.mark.postgresql
@pytest.mark.parametrize(
    "bad",
    [
        (
            "run_checkout_quote",
            {"release": "v1.0", "subtotal_cents": True, "discount_percent": 15},
        ),
        (
            "run_checkout_quote",
            {"release": "v1.0", "subtotal_cents": "11000", "discount_percent": 15},
        ),
        (
            "run_checkout_quote",
            {"release": "v1.0", "subtotal_cents": -1, "discount_percent": 15},
        ),
        (
            "run_checkout_quote",
            {"release": "v1.0", "subtotal_cents": 11000, "discount_percent": 101},
        ),
        (
            "run_checkout_quote",
            {"release": "HEAD", "subtotal_cents": 11000, "discount_percent": 15},
        ),
        (
            "run_checkout_quote",
            {
                "release": "v1.0",
                "subtotal_cents": 11000,
                "discount_percent": 15,
                "url": "https://example.invalid",
            },
        ),
        (
            "run_checkout_quote",
            {
                "release": "v1.0",
                "subtotal_cents": 11000,
                "discount_percent": 15,
                "reserve_experiment": 8,
            },
        ),
        ("read_evidence", {"evidence_id": "../oracle/shipping_contract.py"}),
        (
            "read_evidence",
            {"evidence_id": str(uuid4()), "investigation_id": str(uuid4())},
        ),
        ("get_policy_document", {"document_id": "POL-110"}),
        ("compare_quote", {}),
        ("write_file", {"path": "source.py"}),
    ],
)
async def test_full_batch_rejects_invalid_or_unauthorized_selections(
    api, quote_http, bad
):
    inv, owner = await prepared(api)
    before = api.store.execution_snapshot(owner.id, inv["id"])
    api.selected[0] = ReproductionAdapter(
        lambda _: calls(
            (
                "run_checkout_quote",
                {"release": "v1.0", "subtotal_cents": 11000, "discount_percent": 15},
            ),
            bad,
        )
    )
    result = await step(api, inv)
    assert result.status_code == 200 and not quote_http
    assert api.store.execution_snapshot(owner.id, inv["id"]) == before
    assert result.json()["experiment_count"] == 0
    assert "reproduction" not in result.json()["state"]["stage_outputs"]


@pytest.mark.anyio
@pytest.mark.postgresql
@pytest.mark.parametrize(
    "mode", ["http_failure", "malformed", "wrong_identity", "unexpected_total"]
)
async def test_http_failures_and_unexpected_observations_never_bypass_host_gate(
    api, monkeypatch, mode
):
    inv, owner = await prepared(api)
    monkeypatch.setenv("SANDBOX_API_BASE_URL", "http://127.0.0.1:8000")

    async def respond(request):
        if mode == "http_failure":
            return httpx.Response(503, json={"detail": "Unavailable"})
        if mode == "malformed":
            return httpx.Response(200, json={"unknown": 123})
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://localhost"
        ) as client:
            original = await client.post(
                request.url.path, json=json.loads(request.content)
            )
        value = original.json()
        if mode == "wrong_identity":
            value["subtotal_cents"] += 1
        else:
            value["total_cents"] += 100
        return httpx.Response(200, json=value)

    monkeypatch.setattr(
        _http,
        "_client",
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(respond), trust_env=False
        ),
    )
    api.selected[0] = ReproductionAdapter()
    result = await step(api, inv)
    assert result.status_code == 200
    evidence, _ = api.store.execution_snapshot(owner.id, inv["id"])
    quotes = [e.payload for e in evidence if e.category == "checkout_observation"]
    assert quotes and result.json()["experiment_count"] == len(quotes)
    if mode == "unexpected_total":
        assert all(q["status"] == "success" for q in quotes)
        assert quotes[0]["response"]["total_cents"] == 9450
    else:
        assert all(q["status"] != "success" and q["response"] is None for q in quotes)
    final = (await step(api, inv, "failed_http_verify")).json()
    assert final["findings"]["behavior"] != "verified_regression"
    assert api.store.read_review(owner.id, inv["id"])["draft"] is None


@pytest.mark.anyio
@pytest.mark.postgresql
async def test_no_input_invention_when_evidence_is_insufficient(api, quote_http):
    inv, _ = await prepared(api)
    api.selected[0] = ReproductionAdapter(
        lambda messages: reproduction_finish(
            messages,
            limitations=["Cart inputs are missing; no checkout experiment selected."],
        )
    )
    result = await step(api, inv)
    assert result.status_code == 200 and not quote_http
    assert (
        result.json()["state"]["stage_outputs"]["reproduction"]["details"][
            "tested_scope"
        ]
        == []
    )
    assert result.json()["experiment_count"] == 0
    api.selected[0].custom.missing = True
    final = (await step(api, inv, "missing_verify_001")).json()
    assert final["findings"]["behavior"] == "insufficient_evidence"


@pytest.mark.anyio
@pytest.mark.postgresql
async def test_unapproved_host_checkout_target_is_denied_before_http(
    api, quote_http, monkeypatch
):
    inv, owner = await prepared(api)
    monkeypatch.setenv("SANDBOX_API_BASE_URL", "https://example.invalid")
    api.selected[0] = ReproductionAdapter(
        lambda messages: (
            calls(
                (
                    "run_checkout_quote",
                    {
                        "release": "v1.0",
                        "subtotal_cents": 11000,
                        "discount_percent": 15,
                    },
                )
            )
            if not observations(messages)
            else reproduction_finish(
                messages, limitations=["Checkout target is unavailable."]
            )
        )
    )
    result = await step(api, inv)
    assert result.status_code == 200 and not quote_http
    assert result.json()["experiment_count"] == 0
    evidence, executions = api.store.execution_snapshot(owner.id, inv["id"])
    assert executions[-1].status == "failed"
    assert not any(e.category == "checkout_observation" for e in evidence)


@pytest.mark.anyio
@pytest.mark.postgresql
async def test_findings_byte_limit_cannot_create_handoff_or_automatic_repair(api):
    inv, _ = await prepared(api)
    api.selected[0] = ReproductionAdapter(
        lambda messages: reproduction_finish(
            messages, hypotheses=["x" * 1500] * 6, limitations=["y" * 1500] * 6
        )
    )
    result = await step(api, inv)
    assert result.status_code == 200
    assert "reproduction" not in result.json()["state"]["stage_outputs"]
    assert result.json()["model_call_count"] == len(api.selected[0].client.seen) == 1


@pytest.mark.anyio
@pytest.mark.postgresql
@pytest.mark.parametrize("failures", [False, True])
async def test_eight_attempts_include_failures_and_block_http_after_exhaustion(
    api, quote_http, monkeypatch, failures
):
    inv, owner = await prepared(api)
    original_dispatch = react_runtime.ReActBoundary.awrap_tool_call

    async def stagger(self, request, handler):
        # ToolNode dispatches a batch concurrently, while the host serializes
        # effects. Force the first listed call behind its siblings: return order
        # must never be assumed to identify the last reservation attempt.
        if request.tool_call["id"] == "test_0":
            await asyncio.sleep(0.05)
        return await original_dispatch(self, request, handler)

    monkeypatch.setattr(react_runtime.ReActBoundary, "awrap_tool_call", stagger)
    if failures:
        original_client = _http._client

        async def respond(request):
            if len(quote_http) % 2:
                quote_http.append(json.loads(request.content))
                return httpx.Response(503, json={"detail": "Unavailable"})
            async with original_client() as client:
                return await client.send(request)

        monkeypatch.setattr(
            _http,
            "_client",
            lambda: httpx.AsyncClient(
                transport=httpx.MockTransport(respond), trust_env=False
            ),
        )

    def select(messages):
        if len(observations(messages)) < 9:
            return calls(
                *[
                    (
                        "run_checkout_quote",
                        {"release": "v1.0", "subtotal_cents": n, "discount_percent": 0},
                    )
                    for n in range(3)
                ]
            )
        assert (
            sum(x["result"].get("status") == "blocked" for x in observations(messages))
            == 1
        )
        # Controlled dispatch puts the blocked result earlier in returned call
        # order, reproducing the assumption behind the intermittent failure.
        assert observations(messages)[-1]["result"]["status"] != "blocked"
        return reproduction_finish(
            messages, limitations=["Shared experiment budget exhausted."]
        )

    api.selected[0] = ReproductionAdapter(select)
    result = await step(api, inv)
    assert result.status_code == 200, (
        result.text,
        "".join(
            "B" if x["result"].get("status") == "blocked" else "S"
            for x in observations(api.selected[0].client.seen[-1])
        ),
    )
    assert result.json()["experiment_count"] == len(quote_http) == 8
    _, tools = api.store.execution_snapshot(owner.id, inv["id"])
    blocked = [t for t in tools if t.result.get("status") == "blocked"]
    assert len(blocked) == 1 and blocked[0].status == "failed"
    assert sum(t.result.get("status") == "http_error" for t in tools) == (
        4 if failures else 0
    )
    final = (await step(api, inv, "exhausted_verify_001")).json()
    assert final["experiment_count"] == 8 and len(quote_http) == 8
    assert final["findings"]["behavior"] != "verified_regression"


@pytest.mark.anyio
@pytest.mark.postgresql
async def test_follow_up_uses_captured_engine_and_shared_budgets_after_real_challenge(
    api, quote_http
):
    inv, owner = await prepared(api)
    basic = decision()

    def select(messages):
        context = initial_context(messages)
        if context["stage"] == "reproduction":
            return basic(messages)
        assert context["stage"] == "follow_up"
        assert context["handoffs"]["verification"]["details"]["challenge"]
        assert context["remaining_experiments"] == 6
        if not observations(messages):
            original = next(
                e
                for e in context["evidence"]
                if e["category"] == "checkout_observation"
            )
            return calls(("run_checkout_quote", original["payload"]["request"]))
        return reproduction_finish(
            messages, tested_scope=["One requested replay observed."]
        )

    selected = ReproductionAdapter(select, challenge=True)
    api.selected[0] = selected
    with pytest.raises(Conflict):
        api.store.claim_agent_step(
            owner.id, inv["id"], "follow_up", "early_followup_001", engine="react_v1"
        )
    assert (await step(api, inv)).status_code == 200
    challenged = (await step(api, inv, "legitimate_challenge_001")).json()
    assert "verification" in challenged["state"]["stage_outputs"]
    api.store.settings = replace(api.store.settings, reproduction_engine="custom")
    followed = (await step(api, inv, "followup_native_001")).json()
    assert "follow_up" in followed["state"]["stage_outputs"], followed
    assert followed["model_call_count"] == 6 and followed["experiment_count"] == 3
    final = (await step(api, inv, "recheck_custom_001")).json()
    assert final["status"] == "awaiting_review" and final["experiment_count"] == 4
    assert final["model_call_count"] == 7
    assert (
        len([x for x in selected.custom.calls if x[1]["stage"] == "verification"]) == 1
    )
    assert final["state"]["role_engines"]["reproduction"] == "react_v1"


@pytest.mark.anyio
@pytest.mark.postgresql
@pytest.mark.parametrize(
    "mode", ["fabricated", "cross_investigation", "malformed", "host_assertion"]
)
async def test_bad_evidence_citations_do_not_complete_stage(api, mode):
    inv, owner = await prepared(api)
    evidence_id = str(uuid4())
    if mode == "cross_investigation":
        other, _ = api.store.create_session()
        other_inv = api.store.create_investigation(
            other.id, m.CreateInvestigation(complaint="Other"), "other_repro_create"
        )
        lease = api.store.acquire_stage(
            other.id, other_inv.id, "support", "other_support_stage"
        )
        result = await ExecutionContext(api.store, other.id, lease).tools_for(
            "other_ticket_001"
        )["get_support_ticket"](ticket_id="TKT-1001")
        evidence_id = str(result.evidence_ids[-1])
    elif mode == "malformed":
        evidence_id = "TKT-1001"
    elif mode == "host_assertion":
        # A host-only sentinel fixture, not a checkout observation or real verdict.
        with api.store.database.transaction() as connection:
            item = api.store._evidence(
                connection,
                SimpleNamespace(investigation_id=UUID(inv["id"]), stage="verification"),
                "verified_assertion",
                "host-only-sentinel",
                {"statement": "Host-only test sentinel"},
                trust="host_assertion",
            )
        evidence_id = str(item.id)
    api.selected[0] = ReproductionAdapter(
        lambda messages: reproduction_finish(messages, evidence_ids=[evidence_id])
    )
    result = await step(api, inv)
    assert result.status_code == 200
    assert "reproduction" not in result.json()["state"]["stage_outputs"]
    assert result.json()["findings"] is None


@pytest.mark.anyio
@pytest.mark.postgresql
@pytest.mark.parametrize("mode", ["absent", "cross_investigation", "host_assertion"])
async def test_read_evidence_denies_unavailable_or_protected_payloads(
    api, quote_http, mode
):
    inv, owner = await prepared(api)
    evidence_id = str(uuid4())
    if mode == "cross_investigation":
        other, _ = api.store.create_session()
        other_inv = api.store.create_investigation(
            other.id, m.CreateInvestigation(complaint="Other"), "other_read_create"
        )
        lease = api.store.acquire_stage(
            other.id, other_inv.id, "support", "other_read_stage"
        )
        result = await ExecutionContext(api.store, other.id, lease).tools_for(
            "other_read_ticket"
        )["get_support_ticket"](ticket_id="TKT-1001")
        evidence_id = str(result.evidence_ids[-1])
    elif mode == "host_assertion":
        with api.store.database.transaction() as connection:
            item = api.store._evidence(
                connection,
                SimpleNamespace(investigation_id=UUID(inv["id"]), stage="verification"),
                "verified_assertion",
                "protected-sentinel",
                {"statement": "Host-only test sentinel"},
                trust="host_assertion",
            )
        evidence_id = str(item.id)
    api.selected[0] = ReproductionAdapter(
        lambda messages: (
            calls(("read_evidence", {"evidence_id": evidence_id}))
            if not observations(messages)
            else reproduction_finish(
                messages, limitations=["Requested evidence was unavailable."]
            )
        )
    )
    result = await step(api, inv)
    assert result.status_code == 200
    _, tools = api.store.execution_snapshot(owner.id, inv["id"])
    assert tools[-1].status == "failed" and tools[-1].result["status"] == "error"
    assert "Host-only test sentinel" not in json.dumps(
        observations(api.selected[0].client.seen[-1])
    )
    assert not quote_http


def restart_decision(messages):
    context = initial_context(messages)
    assert {"support", "repository"} <= set(context["handoffs"])
    original = next(
        e for e in context["evidence"] if e["category"] == "checkout_observation"
    )
    assert original["payload"]["response"]
    if not observations(messages):
        return calls(("read_evidence", {"evidence_id": original["evidence_id"]}))
    assert observations(messages)[0]["result"]["payload"] == original["payload"]
    return reproduction_finish(
        messages,
        tested_scope=["Previously recorded observation inspected after restart."],
        limitations=["Only the recorded input was tested."],
    )


def restarted_backend(database, credential, investigation_id, sender):
    async def run():
        store = Store(database)
        app.dependency_overrides[get_store] = lambda: store
        workflow.get_model_adapter = lambda: ReproductionAdapter(restart_decision)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url=store.settings.app_origin,
            headers={"Origin": store.settings.app_origin},
        ) as client:
            client.cookies.set("sb_session", credential, path="/svc/api")
            result = await client.post(
                f"/svc/api/investigations/{investigation_id}/step",
                headers={"Idempotency-Key": "repro_restart_001"},
                json={},
            )
            sender.send({"status": result.status_code, "state": result.json()})

    try:
        asyncio.run(run())
    except Exception:
        sender.send({"status": 0, "error": "controlled_restart_failed"})
    finally:
        sender.close()


@pytest.mark.anyio
@pytest.mark.postgresql
async def test_safe_yield_separate_process_restart_and_completed_receipts(
    api, quote_http, monkeypatch
):
    inv, owner = await prepared(api)
    elapsed, basic = [0], decision()
    monkeypatch.setattr(
        react_runtime,
        "time",
        SimpleNamespace(monotonic=lambda: time.monotonic() + elapsed[0]),
    )

    def select(messages):
        result = basic(messages)
        elapsed[0] = 50
        return result

    api.selected[0] = ReproductionAdapter(select)
    paused = (await step(api, inv)).json()
    assert "reproduction" not in paused["state"]["stage_outputs"]
    assert paused["model_call_count"] == paused["experiment_count"] == 1
    assert len(quote_http) == 1
    assert (await step(api, inv)).json()["model_call_count"] == 1
    elapsed[0] = 0
    database = api.store.database.local_reconnect()
    database.settings = replace(database.settings, reproduction_engine="custom")
    spawn = multiprocessing.get_context("spawn")
    receiver, sender = spawn.Pipe(duplex=False)
    process = spawn.Process(
        target=restarted_backend,
        args=(database, api.client.cookies.get("sb_session"), inv["id"], sender),
    )
    process.start()
    sender.close()
    try:
        assert await asyncio.to_thread(receiver.poll, 30)
        received = receiver.recv()
        assert received["status"] == 200, received
        assert received["state"]["model_call_count"] == 3
        assert received["state"]["experiment_count"] == 1
        assert "reproduction" in received["state"]["state"]["stage_outputs"]
    finally:
        receiver.close()
        await asyncio.to_thread(process.join, 10)
        if process.is_alive():
            process.terminate()
            await asyncio.to_thread(process.join, 5)
    assert process.exitcode == 0
    api.selected[0] = ReproductionAdapter(
        lambda _: pytest.fail("Completed key replayed a model")
    )
    assert (await step(api, inv, "repro_restart_001")).json()["model_call_count"] == 3
    assert len(quote_http) == 1
    assert (
        api.store.get_investigation(owner.id, inv["id"]).state.role_engines[
            "reproduction"
        ]
        == "react_v1"
    )


@pytest.mark.anyio
@pytest.mark.postgresql
async def test_cancelled_http_is_uncertain_consumed_and_never_automatically_replayed(
    api, monkeypatch
):
    inv, owner = await prepared(api)
    ready = asyncio.Event()
    monkeypatch.setenv("SANDBOX_API_BASE_URL", "http://127.0.0.1:8000")

    async def blocked(request):
        ready.set()
        await asyncio.sleep(60)

    monkeypatch.setattr(
        _http,
        "_client",
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(blocked), trust_env=False
        ),
    )
    api.selected[0] = ReproductionAdapter(
        lambda _: calls(
            (
                "run_checkout_quote",
                {"release": "v1.0", "subtotal_cents": 11000, "discount_percent": 15},
            )
        )
    )
    task = asyncio.create_task(step(api, inv))
    await asyncio.wait_for(ready.wait(), 5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert (await step(api, inv, "competing_repro_001")).status_code == 409
    with api.store.database.transaction() as connection:
        connection.execute(
            "UPDATE sb_stage_executions SET "
            "expires_at=clock_timestamp()-interval '1 second' "
            "WHERE investigation_id=%s AND stage='reproduction'",
            (inv["id"],),
        )
    assert (await step(api, inv)).status_code == 409

    def recover(messages):
        context = initial_context(messages)
        assert (
            context["interrupted_actions"][0]["status"]
            == "uncertain_do_not_assume_success"
        )
        assert context["remaining_experiments"] == 7
        return reproduction_finish(
            messages, limitations=["Interrupted HTTP attempt has an unknown result."]
        )

    api.selected[0] = ReproductionAdapter(recover)
    recovered = (await step(api, inv, "new_repro_attempt_001")).json()
    assert recovered["model_call_count"] == 2 and recovered["experiment_count"] == 1
    evidence, tools = api.store.execution_snapshot(owner.id, inv["id"])
    assert len([t for t in tools if t.tool_name == "run_checkout_quote"]) == 1
    assert not any(e.category == "checkout_observation" for e in evidence)


@pytest.mark.anyio
@pytest.mark.postgresql
async def test_model_budget_exhaustion_does_not_auto_retry_or_finish(api, quote_http):
    api.store.settings = replace(api.store.settings, model_limit=1)
    inv, _ = await prepared(api)
    api.selected[0] = ReproductionAdapter()
    result = (await step(api, inv)).json()
    assert result["model_call_count"] == len(api.selected[0].client.seen) == 1
    assert result["findings"]["behavior"] == "insufficient_evidence"
    assert "reproduction" not in result["state"]["stage_outputs"]


@pytest.mark.anyio
@pytest.mark.postgresql
async def test_mapping_capture_and_rollback_remain_local_only(api):
    inv, owner = await prepared(api)
    assert inv["state"]["role_engines"]["reproduction"] == "react_v1"
    assert inv["state"]["role_engines"]["verification"] == "custom"
    api.store.settings = replace(api.store.settings, reproduction_engine="custom")
    assert api.store.specialist_engine(owner.id, inv["id"], "follow_up") == "react_v1"
    with pytest.raises(ExecutionDisabled):
        api.store.claim_agent_step(
            owner.id, inv["id"], "reproduction", "rollback_repro_001"
        )
    ordinary = Store(Database(api.store.settings, schema=api.store.database.schema))
    assert (
        ordinary.get_investigation(owner.id, inv["id"]).state.role_engines[
            "reproduction"
        ]
        == "react_v1"
    )
    with pytest.raises(StorageConfigurationError):
        ordinary.specialist_engine(owner.id, inv["id"], "reproduction")


@pytest.mark.anyio
@pytest.mark.postgresql
async def test_concurrent_quote_attempts_share_sql_cap_and_stale_fences(
    api, quote_http
):
    inv, owner = await prepared(api)
    lease = api.store.claim_agent_step(
        owner.id, inv["id"], "reproduction", "racing_repro_001", engine="react_v1"
    )
    context = ExecutionContext(api.store, owner.id, lease)
    results = await asyncio.gather(
        *[
            context.tools_for(f"racing_quote_{n:03}")["run_checkout_quote"](
                release="v1.0", subtotal_cents=n * 1000, discount_percent=5
            )
            for n in range(12)
        ]
    )
    assert len(quote_http) == 8
    assert sum(r.result["status"] == "blocked" for r in results) == 4
    assert api.store.get_investigation(owner.id, inv["id"]).experiment_count == 8
    with api.store.database.transaction() as connection:
        connection.execute(
            "UPDATE sb_stage_executions SET "
            "expires_at=clock_timestamp()-interval '1 second' "
            "WHERE investigation_id=%s AND stage='reproduction'",
            (inv["id"],),
        )
    replacement = api.store.claim_agent_step(
        owner.id, inv["id"], "reproduction", "new_repro_fence_001", engine="react_v1"
    )
    assert replacement.fence == lease.fence + 1
    with pytest.raises(Conflict):
        await context.tools_for("stale_repro_quote")["run_checkout_quote"](
            release="v1.0", subtotal_cents=100, discount_percent=0
        )
    with pytest.raises(Conflict):
        api.store.complete_stage(owner.id, lease, m.StageSummary())
    assert len(quote_http) == 8


@pytest.mark.anyio
@pytest.mark.postgresql
@pytest.mark.parametrize("limit", [10, 20])
async def test_concurrent_model_reservations_cannot_exceed_shared_limit(api, limit):
    api.store.settings = replace(api.store.settings, model_limit=limit)
    inv, owner = await prepared(api)
    lease = api.store.claim_agent_step(
        owner.id, inv["id"], "reproduction", "reserve_repro_001", engine="react_v1"
    )

    def reserve(n):
        return api.store.reserve(
            owner.id,
            lease,
            "model",
            f"repro_reservation_{n:03}",
            provider="test",
            model="controlled",
        )

    with ThreadPoolExecutor(max_workers=4) as executor:
        results = list(executor.map(reserve, range(limit + 4)))
    assert sum(r is not None for r in results) == limit
    assert api.store.get_investigation(owner.id, inv["id"]).model_call_count == limit
