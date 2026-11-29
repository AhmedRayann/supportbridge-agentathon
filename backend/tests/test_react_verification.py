"""Controlled native verification; actual tools/HTTP/SQL, never paid reasoning."""

import asyncio
import json
import multiprocessing
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from types import SimpleNamespace
from uuid import uuid4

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
from backend.agents.contracts import ReproductionAssessment, VerificationAssessment
from backend.agents.react_verification import verification_spec
from backend.agents.verification_schemas import ARGUMENTS, VerificationFindings
from backend.graph import workflow
from backend.main import app
from backend.providers.model_factory import ModelAdapter, ProviderSettings
from backend.storage import models as m
from backend.storage.database import (
    Database,
    ExecutionDisabled,
    NotFound,
    Settings,
    StorageConfigurationError,
    StorageUnavailable,
)
from backend.storage.execution import ExecutionContext
from backend.storage.migrate import migrate
from backend.storage.repository import Store
from backend.storage.router import get_store
from backend.storage.safety import content_hash
from backend.tests import test_react_repository as repository_tests
from backend.tests import test_react_reproduction as reproduction_tests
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
quote_http = reproduction_tests.quote_http
repository_http = repository_tests.repository_http
initial_context = reproduction_tests.initial_context


@pytest.fixture
def local_store(pg_store):
    settings = replace(pg_store.settings, verification_engine="react_v1")
    with Database.local_evaluation(settings) as database:
        migrate(database)
        yield Store(database)


def finish(messages, **updates):
    context = (
        initial_context(messages) if messages else {"evidence": [], "handoffs": {}}
    )
    records = [
        *context["evidence"],
        *[e for o in observations(messages) for e in o["evidence"]],
    ]
    quotes = [e for e in context["evidence"] if e["category"] == "checkout_observation"]
    request = (
        max(quotes, key=lambda e: e["payload"]["request"]["release"])["payload"][
            "request"
        ]
        if quotes
        else None
    )
    result = {
        "summary": "Original observations inspected; host evaluation is independent.",
        "evidence_ids": list(dict.fromkeys(e["evidence_id"] for e in records)),
        "hypotheses": [],
        "limitations": ["Code causation remains unproven."],
        "proposed_behavior": "verified_regression",
        "tested_scope": ["Recorded input scope only."],
        "challenge": None,
        "suspected_location": context["handoffs"]
        .get("repository", {})
        .get("details", {})
        .get("suspected_location"),
        "engineering_title": "Checkout investigation",
        "next_action": "Inspect the evidence within its tested scope.",
        "replay_request": request,
    }
    result.update(updates)
    return calls(("VerificationFindings", result))


def decision(*, preliminary=False):
    def select(messages):
        seen, context = observations(messages), initial_context(messages)
        assert {"support", "repository", "reproduction"} <= set(context["handoffs"])
        if not seen:
            quote = next(
                e
                for e in context["evidence"]
                if e["category"] == "checkout_observation"
            )
            actions = [
                ("read_evidence", {"evidence_id": quote["evidence_id"]}),
                ("get_policy_document", {"document_id": "POL-110"}),
            ]
            if preliminary:
                actions.append(
                    (
                        "run_checkout_quote",
                        {**quote["payload"]["request"], "release": "v1.1"},
                    )
                )
            return calls(*actions)
        assert seen[0]["result"]["category"] == "checkout_observation"
        assert seen[0]["result"]["payload"]["request"]
        return finish(messages)

    return select


class VerificationAdapter:
    def __init__(self, select=None, *, subtotal=11000, discount=15):
        selected = adapter(ControlledChat(decide=select or decision()))
        self.client, self.settings = selected.client, selected.settings
        self.custom = ControlledModel(subtotal, discount)

    async def propose(self, *args):
        return await self.custom.propose(*args)


async def step(api, inv, key="verify_step_001"):
    return await support_tests.step(api, inv, key)


async def prepared(api, *, subtotal=11000, discount=15, releases=("v1.0", "v1.1")):
    """Host fixture: real tools and typed handoffs, no prefilled host verdict."""
    inv, owner = await reproduction_tests.prepared(api)
    lease = api.store.acquire_stage(
        owner.id, inv["id"], "reproduction", "prepare_repro_stage"
    )
    ids = []
    for n, release in enumerate(releases):
        result = await ExecutionContext(api.store, owner.id, lease).tools_for(
            f"prepare_quote_{n:03}"
        )["run_checkout_quote"](
            release=release, subtotal_cents=subtotal, discount_percent=discount
        )
        ids.extend(result.evidence_ids)
    details = ReproductionAssessment.model_validate_json(
        json.dumps(
            {
                "summary": "HTTP observations are available for independent review.",
                "evidence_ids": [str(i) for i in ids],
                "tested_scope": [f"{subtotal} cents, {discount} percent."],
            }
        )
    )
    api.store.complete_stage(
        owner.id,
        lease,
        m.StageSummary(
            explanation=details.summary,
            evidence_ids=tuple(ids),
            details=details.model_dump(mode="json"),
        ),
    )
    return inv, owner


def review_absent(api, inv, owner):
    assert api.store.read_review(owner.id, inv["id"])["draft"] is None
    evidence, _ = api.store.execution_snapshot(owner.id, inv["id"])
    assert not any(e.category == "verified_assertion" for e in evidence)


def test_strict_verification_wire_and_internal_semantics():
    data = finish([]).tool_calls[0]["args"]
    value = VerificationFindings.model_validate(data).internal()
    assert isinstance(value, VerificationAssessment)
    assert value.model_dump(mode="json") == data
    for field, bad in (
        ("proposed_behavior", "inconclusive"),
        ("challenge", 1),
        ("tested_scope", ["x"] * 7),
        ("evidence_ids", ["POL-110"]),
        (
            "replay_request",
            {"release": "v1.1", "subtotal_cents": True, "discount_percent": 15},
        ),
        ("suspected_location", {}),
        ("extra", "value"),
    ):
        with pytest.raises(ValidationError):
            VerificationFindings.model_validate({**data, field: bad})


def test_installed_gemini_declarations_keep_nullable_fields_and_statuses():
    selected = ModelAdapter(
        ProviderSettings("gemini", "gemini-2.5-flash", "offline-only")
    )
    boundary = react_runtime.ReActBoundary(
        None,
        None,
        None,
        "verify_native_schema",
        selected.settings,
        15,
        lambda _: None,
        spec=verification_spec(),
    )
    binding = selected.client.bind_tools(
        [*boundary.build_tools(), VerificationFindings]
    )
    request = selected.client._prepare_request(
        [HumanMessage("Inspect")], **binding.kwargs
    )
    declarations = {d.name: d for d in request["config"].tools[0].function_declarations}
    assert set(declarations) == {*ARGUMENTS, "VerificationFindings"}
    schema = declarations["VerificationFindings"].parameters
    for field in ("challenge", "replay_request", "suspected_location"):
        assert schema.properties[field].nullable is True
    assert (
        schema.properties["replay_request"].properties["subtotal_cents"].type
        == types.Type.INTEGER
    )
    assert (
        schema.properties["suspected_location"].properties["evidence_id"].type
        == types.Type.STRING
    )
    assert set(schema.properties["proposed_behavior"].enum) == {
        "verified_regression",
        "not_reproduced_in_tested_scope",
        "insufficient_evidence",
        "environment_blocked",
    }


@pytest.mark.anyio
@pytest.mark.parametrize(
    "behavior",
    [
        "verified_regression",
        "not_reproduced_in_tested_scope",
        "insufficient_evidence",
        "environment_blocked",
    ],
)
async def test_installed_sdk_framework_roundtrip_nullable_structures(
    monkeypatch, behavior
):
    selected = ModelAdapter(
        ProviderSettings("gemini", "gemini-2.5-flash", "offline-only")
    )
    data = finish([], proposed_behavior=behavior).tool_calls[0]["args"]
    if behavior == "verified_regression":
        data["replay_request"] = {
            "release": "v1.1",
            "subtotal_cents": 11000,
            "discount_percent": 15,
        }
        data["suspected_location"] = {
            "evidence_id": str(uuid4()),
            "path": "example.py",
            "commit_sha": "a" * 40,
            "start_line": 1,
            "end_line": 1,
            "permalink": "https://example.invalid/source#L1",
            "limitation": "Unproven.",
        }
    if behavior == "insufficient_evidence":
        data["challenge"] = "Inspect missing original evidence."
    requests = []

    async def generate_content(**kwargs):
        requests.append(True)
        return types.GenerateContentResponse(
            candidates=[
                types.Candidate(
                    content=types.Content(
                        role="model",
                        parts=[
                            types.Part.from_function_call(
                                name="VerificationFindings", args=data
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
        response_format=ToolStrategy(VerificationFindings, handle_errors=False),
    )
    with tracing_context(enabled=False):
        output = await graph.ainvoke({"messages": [HumanMessage("Inspect")]})
    assert output["structured_response"].internal().model_dump(mode="json") == data
    assert len(requests) == 1


def test_verifier_environment_cannot_authorize_ordinary_storage(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://unused@127.0.0.1:5432/db")
    monkeypatch.setenv("VERIFICATION_SPECIALIST_ENGINE", "react_v1")
    settings = Settings.from_env()
    assert settings.verification_engine == "react_v1"
    with pytest.raises(StorageConfigurationError):
        Store(Database(settings)).create_investigation(
            uuid4(), m.CreateInvestigation(complaint="Question"), "deny_verifier_create"
        )
    for invalid in (True, "react_v2", None):
        with pytest.raises(StorageConfigurationError):
            replace(settings, verification_engine=invalid)
    assert Settings(settings.database_url).verification_engine == "custom"


@pytest.mark.anyio
async def test_sdk_invalid_final_findings_have_no_automatic_repair(monkeypatch):
    selected = ModelAdapter(
        ProviderSettings("gemini", "gemini-2.5-flash", "offline-only")
    )
    data = finish([], tested_scope=["too many notes"] * 7).tool_calls[0]["args"]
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
                                name="VerificationFindings", args=data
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
        response_format=ToolStrategy(VerificationFindings, handle_errors=False),
    )
    with tracing_context(enabled=False), pytest.raises(StructuredOutputValidationError):
        await graph.ainvoke({"messages": [HumanMessage("Inspect")]})
    assert len(requested) == 1


@pytest.mark.anyio
@pytest.mark.postgresql
@pytest.mark.parametrize(
    "native_others,tools,limit,expected_calls",
    [
        (False, True, 10, 10),
        (True, False, 10, 10),
        (True, True, 20, 11),
        (True, True, 10, None),
    ],
)
async def test_four_specialists_mixed_and_all_native_workflows(
    api, repository_http, native_others, tools, limit, expected_calls
):
    api.store.settings = replace(
        api.store.settings,
        support_engine="react_v1" if native_others else "custom",
        repository_engine="react_v1" if native_others else "custom",
        reproduction_engine="react_v1" if native_others else "custom",
        model_limit=limit,
    )
    repro = reproduction_tests.decision()
    verifier = decision() if tools else finish

    def select(messages):
        stage = initial_context(messages)["stage"]
        if stage == "support":
            return support_tests.support_decision(messages)
        if stage == "repository":
            return repository_tests.repo_decision(messages)
        if stage == "reproduction":
            return repro(messages)
        return verifier(messages)

    selected = VerificationAdapter(select)
    api.selected[0] = selected
    inv = await support_tests.create(api)
    state = inv
    for n in range(14):
        result = await step(api, inv, f"all_roles_step_{n:03}")
        assert result.status_code == 200, result.text
        state = result.json()
        if state["findings"]:
            break
    if expected_calls is None:
        assert state["findings"]["behavior"] == "insufficient_evidence"
        assert state["model_call_count"] == 10 and state["experiment_count"] == 2
        assert "verification" not in state["state"]["stage_outputs"]
        owner = api.store.resolve_session(api.client.cookies.get("sb_session"))
        review_absent(api, inv, owner)
        return
    assert state["status"] == "awaiting_review", state
    assert state["findings"]["behavior"] == "verified_regression"
    assert (
        state["model_call_count"] == expected_calls and state["experiment_count"] == 3
    )
    assert state["state"]["role_engines"]["verification"] == "react_v1"
    assert not native_others or not selected.custom.calls
    assert state["state"]["result"]["suspected_location"]
    with api.store.database.transaction() as c:
        assert (
            c.execute(
                "SELECT count(*) AS n FROM sb_escalations WHERE investigation_id=%s",
                (inv["id"],),
            ).fetchone()["n"]
            == 0
        )
    url = f"/svc/api/investigations/{inv['id']}/approve"
    approved = await api.client.post(url, json={})
    assert approved.status_code == 200 and approved.json()["escalation_id"]
    assert (await api.client.post(url, json={})).json() == approved.json()
    assert (await step(api, inv, "all_roles_step_000")).json()[
        "model_call_count"
    ] == expected_calls


@pytest.mark.anyio
@pytest.mark.postgresql
async def test_real_loopback_preliminary_read_policy_and_distinct_final_replay(
    api, loopback_checkout
):
    inv, owner = await prepared(api)
    selected = VerificationAdapter(decision(preliminary=True))
    api.selected[0] = selected
    result = await step(api, inv)
    assert result.status_code == 200, result.text
    state = result.json()
    assert state["status"] == "awaiting_review" and state["experiment_count"] == 4
    evidence, executions = api.store.execution_snapshot(owner.id, inv["id"])
    final = next(t for t in executions if t.operation_key.endswith("_final_replay"))
    preliminary = [
        t
        for t in executions
        if t.stage == "verification"
        and t.tool_name == "run_checkout_quote"
        and t.id != final.id
    ]
    assert len(preliminary) == 1 and final.id != preliminary[0].id
    assert final.result["url"] == loopback_checkout + "/svc/api/sandbox/quote"
    assert final.result["http_status"] == 200
    assertion = next(e for e in evidence if e.category == "verified_assertion")
    assert assertion.provenance["fence"] == final.fence
    final_id = next(
        e.id
        for e in evidence
        if e.execution_id == final.id and e.category == "checkout_observation"
    )
    assert str(final_id) in assertion.payload["evidence_ids"]
    assert all(e.content_hash == content_hash(e.payload) for e in evidence)
    assert {t.tool_name for t in executions if t.stage == "verification"} == set(
        ARGUMENTS
    )
    assert state["state"]["agent_steps"]["verify_step_001"] == "completed"


@pytest.mark.anyio
@pytest.mark.postgresql
@pytest.mark.parametrize(
    "subtotal,discount,advisory,expected",
    [
        (11000, 15, "verified_regression", "verified_regression"),
        (11000, 5, "verified_regression", "not_reproduced_in_tested_scope"),
        (8000, 15, "verified_regression", "not_reproduced_in_tested_scope"),
        (11000, 15, "insufficient_evidence", "insufficient_evidence"),
    ],
)
async def test_host_adjudicates_status_independently(
    api, quote_http, subtotal, discount, advisory, expected
):
    inv, owner = await prepared(api, subtotal=subtotal, discount=discount)
    api.selected[0] = VerificationAdapter(
        lambda messages: finish(messages, proposed_behavior=advisory)
    )
    result = await step(api, inv)
    assert result.status_code == 200, result.text
    assert result.json()["findings"]["behavior"] == expected
    if expected != "verified_regression":
        review_absent(api, inv, owner)


@pytest.mark.anyio
@pytest.mark.postgresql
@pytest.mark.parametrize(
    "mode",
    [
        "abstain",
        "mismatched_replay",
        "missing_baseline",
        "missing_policy",
        "unsupported_source",
        "malformed_uuid",
        "fabricated_uuid",
    ],
)
async def test_unsupported_conclusions_cannot_create_assertions(api, quote_http, mode):
    inv, owner = await prepared(
        api, releases=("v1.1",) if mode == "missing_baseline" else ("v1.0", "v1.1")
    )

    def select(messages):
        values = {}
        context = initial_context(messages)
        if mode == "abstain":
            values.update(
                replay_request=None,
                proposed_behavior="insufficient_evidence",
                limitations=["Evidence does not justify a conclusion."],
            )
        elif mode == "mismatched_replay":
            values["replay_request"] = {
                "release": "v1.1",
                "subtotal_cents": 11000,
                "discount_percent": 5,
            }
        elif mode == "missing_policy":
            values["evidence_ids"] = [
                e["evidence_id"]
                for e in context["evidence"]
                if e["category"] == "checkout_observation"
            ]
        elif mode == "unsupported_source":
            original = next(
                e for e in context["evidence"] if e["category"] == "policy_section"
            )
            values["suspected_location"] = {
                "evidence_id": original["evidence_id"],
                "path": "unknown.py",
                "commit_sha": "a" * 40,
                "start_line": 1,
                "end_line": 1,
                "permalink": "https://example.invalid/source#L1",
                "limitation": "Unproven.",
            }
        elif mode in ("malformed_uuid", "fabricated_uuid"):
            values["evidence_ids"] = [
                "POL-110" if mode == "malformed_uuid" else str(uuid4())
            ]
        return finish(messages, **values)

    api.selected[0] = VerificationAdapter(select)
    result = await step(api, inv)
    assert result.status_code == 200
    review_absent(api, inv, owner)
    assert (
        result.json()["findings"] is None
        or result.json()["findings"]["behavior"] == "insufficient_evidence"
    )


@pytest.mark.anyio
@pytest.mark.postgresql
@pytest.mark.parametrize("document_id", ["POL-200", "POL-999"])
async def test_irrelevant_or_absent_policy_does_not_authorize_assertion(
    api, quote_http, document_id
):
    inv, owner = await prepared(api)

    def select(messages):
        if not observations(messages):
            return calls(("get_policy_document", {"document_id": document_id}))
        ids = [e["evidence_id"] for o in observations(messages) for e in o["evidence"]]
        return finish(messages, evidence_ids=ids)

    api.selected[0] = VerificationAdapter(select)
    result = await step(api, inv)
    assert result.json()["findings"]["behavior"] == "insufficient_evidence"
    review_absent(api, inv, owner)


@pytest.mark.anyio
@pytest.mark.postgresql
@pytest.mark.parametrize(
    "omitted_sections",
    [(), ("POL-110-S1",), ("POL-110-S2",), ("POL-110-S1", "POL-110-S2")],
    ids=["complete_contract", "missing_promotion", "missing_rounding", "shipping_only"],
)
async def test_available_but_uncited_discount_policy_blocks_final_assertion(
    api, quote_http, omitted_sections
):
    """A successful selected replay cannot replace complete policy citations."""
    inv, owner = await prepared(api)
    required = {"POL-100-S1", "POL-100-S2", "POL-110-S1", "POL-110-S2"}

    def select(messages):
        records = initial_context(messages)["evidence"]
        assert required <= {
            e["source_id"] for e in records if e["category"] == "policy_section"
        }
        # Keep the shipping policy, observations and all other evidence intact.
        # Only citation coverage differs between these controlled assessments.
        ids = [
            e["evidence_id"] for e in records if e["source_id"] not in omitted_sections
        ]
        return finish(messages, evidence_ids=ids)

    api.selected[0] = VerificationAdapter(select)
    response = await step(api, inv)
    assert response.status_code == 200
    current = api.store.get_investigation(owner.id, inv["id"])
    evidence, executions = api.store.execution_snapshot(owner.id, inv["id"])
    replay = next(t for t in executions if t.operation_key.endswith("_final_replay"))
    replay_item = next(
        e
        for e in evidence
        if e.execution_id == replay.id and e.category == "checkout_observation"
    )
    assert replay.status == "succeeded" and replay.stage == "verification"
    assert replay.result["http_status"] == 200
    assert replay.result["response"]["total_cents"] == 10100
    assert current.experiment_count == 3  # Two originals plus selected final replay.
    details = current.state.stage_outputs["verification"].details
    assert replay.arguments == details["replay_request"]
    assert replay_item.content_hash == content_hash(replay_item.payload)
    assert replay.result == replay_item.payload
    cited_sections = {
        e.source_id for e in evidence if str(e.id) in details["evidence_ids"]
    }
    assert {"POL-100-S1", "POL-100-S2"} <= cited_sections
    assert set(omitted_sections).isdisjoint(cited_sections)
    assert any(
        c["evidence_id"] == str(replay_item.id)
        and c["mismatched_fields"] == ["shipping_cents", "total_cents"]
        for c in current.state.result["checks"]
    )
    if omitted_sections:
        assert current.findings.behavior == "insufficient_evidence"
        assert current.status == "completed"
        assert current.state.result["evidence_ids"] == []
        review_absent(api, inv, owner)
    else:
        assert current.findings.behavior == "verified_regression"
        assert current.status == "awaiting_review"
        assertion = next(e for e in evidence if e.category == "verified_assertion")
        assert str(replay_item.id) in assertion.payload["evidence_ids"]
        assert assertion.provenance == {"stage": replay.stage, "fence": replay.fence}


@pytest.mark.anyio
@pytest.mark.postgresql
@pytest.mark.parametrize(
    "final",
    ["omitted", "http_failed", "wrong_identity", "budget_denied", "mismatched_final"],
)
async def test_preliminary_success_never_replaces_missing_or_failed_final_replay(
    api, quote_http, monkeypatch, final
):
    inv, owner = await prepared(api)
    native = decision(preliminary=True)
    if final in ("http_failed", "wrong_identity"):
        original = _http._client
        count = [0]

        async def respond(request):
            count[0] += 1
            if count[0] == 1:
                async with original() as client:
                    return await client.send(request)
            if final == "http_failed":
                return httpx.Response(503, json={"detail": "Unavailable"})
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://localhost"
            ) as client:
                response = await client.post(
                    request.url.path, json=json.loads(request.content)
                )
            value = response.json()
            value["subtotal_cents"] += 1
            return httpx.Response(200, json=value)

        monkeypatch.setattr(
            _http,
            "_client",
            lambda: httpx.AsyncClient(
                transport=httpx.MockTransport(respond), trust_env=False
            ),
        )

    def select(messages):
        seen = observations(messages)
        if final == "budget_denied":
            quotes = [x for x in seen if "request" in x["result"]]
            if len(quotes) < 6:
                return calls(
                    *[
                        (
                            "run_checkout_quote",
                            {
                                "release": "v1.1",
                                "subtotal_cents": 11000,
                                "discount_percent": 15,
                            },
                        )
                        for _ in range(3)
                    ]
                )
            return finish(messages)
        if not seen:
            return native(messages)
        if final == "mismatched_final":
            return finish(
                messages,
                replay_request={
                    "release": "v1.1",
                    "subtotal_cents": 11000,
                    "discount_percent": 5,
                },
            )
        return (
            finish(messages, replay_request=None)
            if final == "omitted"
            else finish(messages)
        )

    api.selected[0] = VerificationAdapter(select)
    response = await step(api, inv)
    assert response.status_code == 200
    assert response.json()["findings"] is None
    assert "verification" not in response.json()["state"]["stage_outputs"]
    review_absent(api, inv, owner)
    _, tools = api.store.execution_snapshot(owner.id, inv["id"])
    fresh = [
        t
        for t in tools
        if t.stage == "verification" and t.tool_name == "run_checkout_quote"
    ]
    assert any(t.result["status"] == "success" for t in fresh)
    if final == "omitted":
        assert not any(t.operation_key.endswith("_final_replay") for t in fresh)
    elif final == "mismatched_final":
        assert fresh[-1].result["status"] == "success"
        assert fresh[-1].result["request"]["discount_percent"] == 5
    else:
        assert fresh[-1].result["status"] != "success"
    if final == "budget_denied":
        assert response.json()["experiment_count"] == len(quote_http) == 8
    assert (await step(api, inv)).json()["model_call_count"] == response.json()[
        "model_call_count"
    ]


@pytest.mark.anyio
@pytest.mark.postgresql
async def test_all_http_failures_remain_environment_blocked(api, monkeypatch):
    monkeypatch.setenv("SANDBOX_API_BASE_URL", "http://127.0.0.1:8000")
    monkeypatch.setattr(
        _http,
        "_client",
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _: httpx.Response(503)),
            trust_env=False,
        ),
    )
    inv, owner = await prepared(api)
    api.selected[0] = VerificationAdapter(
        lambda messages: finish(
            messages, replay_request=None, proposed_behavior="environment_blocked"
        )
    )
    result = await step(api, inv)
    assert result.json()["findings"]["behavior"] == "environment_blocked"
    review_absent(api, inv, owner)


@pytest.mark.anyio
@pytest.mark.postgresql
@pytest.mark.parametrize("second_challenge", [False, True])
async def test_native_challenge_followup_and_recheck_use_captured_engines(
    api, quote_http, second_challenge
):
    api.store.settings = replace(api.store.settings, reproduction_engine="react_v1")
    inv, owner = await prepared(api)
    follow = reproduction_tests.decision()

    def select(messages):
        context = initial_context(messages)
        if context["stage"] == "follow_up":
            assert context["handoffs"]["verification"]["details"]["challenge"]
            return follow(messages)
        if context["stage"] == "verification" or second_challenge:
            return finish(
                messages,
                challenge="Inspect a targeted missing comparison.",
                replay_request=None,
                proposed_behavior="insufficient_evidence",
            )
        return finish(messages)

    selected = VerificationAdapter(select)
    api.selected[0] = selected
    first = await step(api, inv)
    assert first.status_code == 200
    assert first.json()["state"]["agent_steps"]["verify_step_001"] == "completed"
    assert first.json()["experiment_count"] == 2
    api.store.settings = replace(
        api.store.settings, reproduction_engine="custom", verification_engine="custom"
    )
    followed = await step(api, inv, "requested_followup_001")
    assert "follow_up" in followed.json()["state"]["stage_outputs"]
    result = await step(api, inv, "native_recheck_001")
    assert result.status_code == 200
    assert not selected.custom.calls
    assert result.json()["model_call_count"] == 5
    if second_challenge:
        assert result.json()["findings"] is None
        review_absent(api, inv, owner)
        assert result.json()["experiment_count"] == 4
    else:
        assert result.json()["status"] == "awaiting_review"
        assert result.json()["experiment_count"] == 5
    events, after = [], 0
    while True:
        page = api.store.list_events(owner.id, inv["id"], after=after, limit=100)
        events.extend(page.events)
        if page.next_after is None:
            break
        after = page.next_after
    assert sum(e.event_type == "follow_up_requested" for e in events) == 1


@pytest.mark.anyio
@pytest.mark.postgresql
@pytest.mark.parametrize("kind", ["challenge", "terminal"])
async def test_lost_completion_reply_never_repeats_model_or_replay(
    api, quote_http, monkeypatch, kind
):
    inv, owner = await prepared(api)
    api.selected[0] = VerificationAdapter(
        lambda messages: finish(
            messages,
            **(
                {"challenge": "Inspect missing evidence.", "replay_request": None}
                if kind == "challenge"
                else {}
            ),
        )
    )
    name = "complete_stage" if kind == "challenge" else "prepare_review"
    original = getattr(api.store, name)

    def lost(*args, **kwargs):
        original(*args, **kwargs)
        raise StorageUnavailable("Controlled lost completion response")

    monkeypatch.setattr(api.store, name, lost)
    assert (await step(api, inv)).status_code == 503
    before = api.store.get_investigation(owner.id, inv["id"])
    calls_before = len(api.selected[0].client.seen)
    requests_before = len(quote_http)
    retried = await step(api, inv)
    assert retried.status_code == 200
    assert retried.json()["model_call_count"] == before.model_call_count
    assert (
        len(api.selected[0].client.seen) == calls_before
        and len(quote_http) == requests_before
    )
    if kind == "challenge":
        assert before.state.agent_steps["verify_step_001"] == "completed"
    else:
        assert before.status == "awaiting_review"


def restart_backend(database, credential, investigation_id, sender):
    async def run():
        store = Store(database)
        app.dependency_overrides[get_store] = lambda: store
        workflow.get_model_adapter = lambda: VerificationAdapter(finish)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url=store.settings.app_origin,
            headers={"Origin": store.settings.app_origin},
        ) as client:
            client.cookies.set("sb_session", credential, path="/svc/api")
            result = await client.post(
                f"/svc/api/investigations/{investigation_id}/step",
                headers={"Idempotency-Key": "verification_restart_001"},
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
async def test_safe_yield_and_separate_process_verification_continuation(
    api, loopback_checkout, monkeypatch
):
    inv, owner = await prepared(api)
    elapsed = [0]
    monkeypatch.setattr(
        react_runtime,
        "time",
        SimpleNamespace(monotonic=lambda: time.monotonic() + elapsed[0]),
    )
    select_tools = decision()

    def select(messages):
        result = select_tools(messages)
        elapsed[0] = 30
        return result

    api.selected[0] = VerificationAdapter(select)
    first = await step(api, inv)
    assert first.status_code == 200
    assert (
        first.json()["experiment_count"] == 2 and first.json()["model_call_count"] == 1
    )
    assert "verification" not in first.json()["state"]["stage_outputs"]
    elapsed[0] = 0
    database = api.store.database.local_reconnect()
    database.settings = replace(database.settings, verification_engine="custom")
    context = multiprocessing.get_context("spawn")
    receiver, sender = context.Pipe(duplex=False)
    process = context.Process(
        target=restart_backend,
        args=(database, api.client.cookies.get("sb_session"), inv["id"], sender),
    )
    process.start()
    sender.close()
    try:
        assert await asyncio.to_thread(receiver.poll, 30)
        result = receiver.recv()
        assert result["status"] == 200, result
        assert result["state"]["status"] == "awaiting_review"
        assert (
            result["state"]["model_call_count"] == 2
            and result["state"]["experiment_count"] == 3
        )
    finally:
        receiver.close()
        await asyncio.to_thread(process.join, 10)
        if process.is_alive():
            process.terminate()
            await asyncio.to_thread(process.join, 5)
    assert process.exitcode == 0
    assert (await step(api, inv, "verification_restart_001")).json()[
        "experiment_count"
    ] == 3


@pytest.mark.anyio
@pytest.mark.postgresql
async def test_finalization_headroom_yields_without_dispatching_replay(
    api, quote_http, monkeypatch
):
    inv, owner = await prepared(api)
    elapsed = [0]
    monkeypatch.setattr(
        react_runtime,
        "time",
        SimpleNamespace(monotonic=lambda: time.monotonic() + elapsed[0]),
    )

    def select(messages):
        elapsed[0] = 75
        return finish(messages)

    api.selected[0] = VerificationAdapter(select)
    result = await step(api, inv)
    assert result.status_code == 200
    assert result.json()["model_call_count"] == 1 and len(quote_http) == 2
    assert "verification" not in result.json()["state"]["stage_outputs"]
    review_absent(api, inv, owner)


@pytest.mark.anyio
@pytest.mark.postgresql
async def test_stale_preliminary_quote_cannot_become_final_replay_after_yield(
    api, quote_http, monkeypatch
):
    inv, owner = await prepared(api)
    elapsed = [0]
    monkeypatch.setattr(
        react_runtime,
        "time",
        SimpleNamespace(monotonic=lambda: time.monotonic() + elapsed[0]),
    )

    def select(messages):
        elapsed[0] = 30
        return calls(
            (
                "run_checkout_quote",
                {"release": "v1.1", "subtotal_cents": 11000, "discount_percent": 15},
            )
        )

    api.selected[0] = VerificationAdapter(select)
    first = await step(api, inv)
    assert first.json()["experiment_count"] == 3
    elapsed[0] = 0
    api.selected[0] = VerificationAdapter(
        lambda messages: finish(
            messages, replay_request=None, proposed_behavior="insufficient_evidence"
        )
    )
    result = await step(api, inv, "stale_replay_continue")
    assert result.json()["findings"]["behavior"] == "insufficient_evidence"
    assert result.json()["experiment_count"] == 3
    review_absent(api, inv, owner)


@pytest.mark.anyio
@pytest.mark.postgresql
async def test_cancelled_final_http_remains_uncertain_without_automatic_retry(
    api, quote_http, monkeypatch
):
    inv, owner = await prepared(api)
    ready = asyncio.Event()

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
    api.selected[0] = VerificationAdapter(finish)
    task = asyncio.create_task(step(api, inv))
    await asyncio.wait_for(ready.wait(), 5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert (await step(api, inv, "competing_verification")).status_code == 409
    with api.store.database.transaction() as c:
        c.execute(
            "UPDATE sb_stage_executions SET "
            "expires_at=clock_timestamp()-interval '1 second' "
            "WHERE investigation_id=%s AND stage='verification'",
            (inv["id"],),
        )
    assert (await step(api, inv)).status_code == 409

    def recover(messages):
        context = initial_context(messages)
        assert context["interrupted_actions"] and context["remaining_experiments"] == 5
        return finish(
            messages, replay_request=None, proposed_behavior="insufficient_evidence"
        )

    api.selected[0] = VerificationAdapter(recover)
    result = await step(api, inv, "explicit_verifier_recovery")
    assert result.json()["findings"]["behavior"] == "insufficient_evidence"
    assert result.json()["experiment_count"] == 3
    review_absent(api, inv, owner)


@pytest.mark.anyio
@pytest.mark.postgresql
@pytest.mark.parametrize("limit", [1, 10, 20])
async def test_shared_model_reservations_and_honest_exhaustion(api, quote_http, limit):
    api.store.settings = replace(api.store.settings, model_limit=limit)
    inv, owner = await prepared(api)
    if limit == 1:
        api.selected[0] = VerificationAdapter(decision())
        result = await step(api, inv)
        assert (
            result.json()["model_call_count"] == len(api.selected[0].client.seen) == 1
        )
        assert result.json()["findings"]["behavior"] == "insufficient_evidence"
        review_absent(api, inv, owner)
        return
    lease = api.store.claim_agent_step(
        owner.id, inv["id"], "verification", "reserve_verifier_001", engine="react_v1"
    )

    def reserve(n):
        return api.store.reserve(
            owner.id,
            lease,
            "model",
            f"verifier_model_{n:03}",
            provider="test",
            model="controlled",
        )

    with ThreadPoolExecutor(max_workers=4) as executor:
        results = list(executor.map(reserve, range(limit + 4)))
    assert sum(x is not None for x in results) == limit
    assert api.store.get_investigation(owner.id, inv["id"]).model_call_count == limit


@pytest.mark.anyio
@pytest.mark.postgresql
@pytest.mark.parametrize(
    "bad",
    [
        ("compare_quote", {}),
        ("get_checkout_source", {"release": "v1.0", "path": "AGENTS.md"}),
        ("read_evidence", {"evidence_id": "POL-110"}),
        (
            "run_checkout_quote",
            {
                "release": "v1.1",
                "subtotal_cents": 11000,
                "discount_percent": 15,
                "url": "https://example.invalid",
            },
        ),
    ],
)
async def test_whole_batch_admission_keeps_verifier_permissions_and_no_oracle(
    api, quote_http, bad
):
    inv, owner = await prepared(api)
    before = api.store.execution_snapshot(owner.id, inv["id"])
    api.selected[0] = VerificationAdapter(
        lambda _: calls(
            (
                "run_checkout_quote",
                {"release": "v1.1", "subtotal_cents": 11000, "discount_percent": 15},
            ),
            bad,
        )
    )
    result = await step(api, inv)
    assert result.status_code == 200 and len(quote_http) == 2
    assert api.store.execution_snapshot(owner.id, inv["id"]) == before
    review_absent(api, inv, owner)


@pytest.mark.anyio
@pytest.mark.postgresql
async def test_captured_verifier_rollback_and_ownership_remain_fail_closed(
    api, quote_http
):
    inv, owner = await prepared(api)
    api.store.settings = replace(api.store.settings, verification_engine="custom")
    assert (
        api.store.specialist_engine(owner.id, inv["id"], "verification_recheck")
        == "react_v1"
    )
    with pytest.raises(ExecutionDisabled):
        api.store.claim_agent_step(
            owner.id, inv["id"], "verification", "old_custom_verifier"
        )
    ordinary = Store(Database(api.store.settings, schema=api.store.database.schema))
    assert (
        ordinary.get_investigation(owner.id, inv["id"]).state.role_engines[
            "verification"
        ]
        == "react_v1"
    )
    with pytest.raises(StorageConfigurationError):
        ordinary.specialist_engine(owner.id, inv["id"], "verification")
    other, _ = api.store.create_session()
    with pytest.raises(NotFound):
        api.store.specialist_engine(other.id, inv["id"], "verification")
