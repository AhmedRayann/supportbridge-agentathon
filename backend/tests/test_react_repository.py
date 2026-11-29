"""Controlled ReAct decisions; actual pinned bytes and real recorded read tools."""

import asyncio
import base64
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
from langchain.agents.structured_output import ToolStrategy
from langchain_core.messages import HumanMessage
from langsmith import tracing_context
from pydantic import ValidationError

from backend.agents import react_runtime
from backend.agents.contracts import RepositoryAssessment
from backend.agents.react_repository import repository_spec
from backend.agents.repository_schemas import ARGUMENTS, RepositoryFindings
from backend.agents.repository_views import repository_payload
from backend.graph import workflow
from backend.graph.execution import model_context
from backend.main import app
from backend.providers.model_factory import ModelAdapter, ProviderSettings
from backend.storage import database as database_module
from backend.storage import models as m
from backend.storage.database import (
    Database,
    ExecutionDisabled,
    Settings,
    StorageConfigurationError,
)
from backend.storage.migrate import migrate
from backend.storage.repository import Store
from backend.storage.router import get_store
from backend.tests import test_react_support_workflow as support_tests
from backend.tests import test_storage_postgres as postgres_fixtures
from backend.tests.test_agents_postgres import ControlledModel
from backend.tests.test_react_support import (
    ControlledChat,
    adapter,
    calls,
    observations,
)
from backend.tools import _http
from backend.tools._config import github_settings

pg_store = postgres_fixtures.store
api = support_tests.api


@pytest.fixture
def local_store(pg_store):
    settings = replace(pg_store.settings, repository_engine="react_v1")
    with Database.local_evaluation(settings) as database:
        migrate(database)
        yield Store(database)


@pytest.fixture
def repository_http(monkeypatch, release_git_history):
    """Fixture transport reads real release Git objects; no live GitHub claim."""
    settings, requests = github_settings(), []
    identities = {r.commit_sha: r for r in settings.manifest.releases.values()}

    async def respond(request):
        requests.append(request)
        if request.url.path == "/svc/api/sandbox/quote":
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://localhost"
            ) as client:
                return await client.post(
                    request.url.path, json=json.loads(request.content)
                )
        assert request.method == "GET" and request.url.host == "api.github.com"
        if "/contents/" in request.url.path:
            sha = request.url.params["ref"]
            assert sha in identities
            path = request.url.path.split("/contents/", 1)[1]
            content = release_git_history("show", f"{sha}:{path}").replace(
                b"\r\n", b"\n"
            )
            return httpx.Response(
                200,
                json={
                    "type": "file",
                    "path": path,
                    "size": len(content),
                    "encoding": "base64",
                    "content": base64.b64encode(content).decode(),
                },
            )
        assert request.url.path.endswith("/commits")
        sha, path = request.url.params["sha"], request.url.params["path"]
        entries = (
            release_git_history("log", "--format=%H %cI", sha, "--", path)
            .decode()
            .splitlines()
        )
        return httpx.Response(
            200,
            json=[
                {"sha": commit, "commit": {"committer": {"date": date}}}
                for commit, date in (entry.split(" ", 1) for entry in entries)
                if commit in identities
            ][: int(request.url.params["per_page"])],
        )

    monkeypatch.setenv("SANDBOX_API_BASE_URL", "http://127.0.0.1:8000")
    monkeypatch.setattr(
        _http,
        "_client",
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(respond),
            follow_redirects=False,
            trust_env=False,
            timeout=5,
        ),
    )
    return requests


def repo_finish(messages, **updates):
    seen = observations(messages)
    result = {
        "summary": "Source inspected; behavioral verification remains separate.",
        "evidence_ids": [e["evidence_id"] for o in seen for e in o["evidence"]],
        "hypotheses": [
            "A candidate source change needs independent runtime verification."
        ],
        "limitations": ["Source comparison does not establish causation."],
        "suspected_location": None,
    }
    source_observation = next((o for o in seen if o["result"].get("source")), None)
    if source_observation:
        source = source_observation["result"]["source"]
        source_id = next(
            e["evidence_id"]
            for e in source_observation["evidence"]
            if e["category"] == "github_source"
        )
        result["suspected_location"] = {
            "evidence_id": source_id,
            "path": source["path"],
            "commit_sha": source["commit_sha"],
            "start_line": 1,
            "end_line": 1,
            "permalink": source["permalink"] + "#L1",
            "limitation": "Controlled citation fixture; causality is not established.",
        }
    result.update(updates)
    return calls(("RepositoryFindings", result))


def repo_decision(messages):
    seen = observations(messages)
    if not seen:
        context = json.loads(
            next(m.content for m in messages if isinstance(m, HumanMessage))
        )
        assert context["stage"] == "repository" and context["handoffs"] == {}
        assert all(e["stage"] == "repository" for e in context["evidence"])
        return calls(("list_checkout_releases", {}))
    if len(seen) == 1:
        releases = seen[0]["result"]["releases"]
        selected = releases[-1]
        return calls(
            (
                "get_checkout_source",
                {"release": selected["release"], "path": selected["source_path"]},
            ),
            (
                "get_checkout_history",
                {
                    "release": selected["release"],
                    "path": selected["source_path"],
                    "limit": 5,
                },
            ),
            (
                "compare_checkout_sources",
                {
                    "from_release": releases[0]["release"],
                    "to_release": selected["release"],
                },
            ),
        )
    return repo_finish(messages)


class RepositoryAdapter:
    def __init__(self, decide=repo_decision):
        selected = adapter(ControlledChat(decide=decide))
        self.client, self.settings = selected.client, selected.settings
        self.custom = ControlledModel()

    async def propose(self, *args):
        return await self.custom.propose(*args)


async def repo_step(api, inv, key="repo_step_001"):
    return await support_tests.step(api, inv, key, stage="repository")


def test_nullable_contract_and_strict_internal_conversion():
    valid = repo_finish([]).tool_calls[0]["args"]
    assert isinstance(
        RepositoryFindings.model_validate(valid).internal(), RepositoryAssessment
    )
    assert (
        RepositoryFindings.model_validate(valid).internal().suspected_location is None
    )
    for patch in (
        {"limitations": []},
        {"suspected_location": {}},
        {"evidence_ids": ["source-label"]},
    ):
        with pytest.raises(ValidationError):
            RepositoryFindings.model_validate({**valid, **patch})


def test_repository_config_cannot_authorize_ordinary_storage(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Ordinary storage must reject before SQL")

    monkeypatch.setattr(database_module.psycopg, "connect", forbidden)
    settings = Settings(
        "postgresql://unused@127.0.0.1:5432/db",
        app_origin="http://localhost:3000",
        repository_engine="react_v1",
    )
    with pytest.raises(StorageConfigurationError):
        Store(Database(settings)).create_investigation(
            uuid4(), m.CreateInvestigation(complaint="Question"), "repo_denied_create"
        )
    for invalid in ("react_v2", True, None):
        with pytest.raises(StorageConfigurationError):
            replace(settings, repository_engine=invalid)


def test_actual_gemini_declarations_keep_nullable_location_and_exact_toolset():
    selected = ModelAdapter(
        ProviderSettings("gemini", "gemini-2.5-flash", "offline-only")
    )
    boundary = react_runtime.ReActBoundary(
        None,
        None,
        None,
        "repo_schema_001",
        selected.settings,
        15,
        lambda _: None,
        spec=repository_spec(),
    )
    binding = selected.client.bind_tools([*boundary.build_tools(), RepositoryFindings])
    prepared = selected.client._prepare_request(
        [HumanMessage("Inspect")], **binding.kwargs
    )
    declarations = {
        d.name: d for d in prepared["config"].tools[0].function_declarations
    }
    assert set(declarations) == {*ARGUMENTS, "RepositoryFindings"}
    findings = declarations["RepositoryFindings"].parameters
    location = findings.properties["suspected_location"]
    assert location.nullable is True and location.type == types.Type.OBJECT
    assert "suspected_location" in findings.required
    assert location.properties["evidence_id"].type == types.Type.STRING
    assert location.properties["start_line"].type == types.Type.INTEGER
    assert location.properties["evidence_id"].pattern is None
    assert set(declarations["get_checkout_source"].parameters.properties) == {
        "release",
        "path",
    }
    empty = declarations["list_checkout_releases"].parameters
    assert empty is None or not empty.properties


@pytest.mark.anyio
@pytest.mark.parametrize(
    "location",
    [
        None,
        {
            "evidence_id": str(uuid4()),
            "path": "example.py",
            "commit_sha": "a" * 40,
            "start_line": 1,
            "end_line": 2,
            "permalink": "https://example.invalid/source#L1-L2",
            "limitation": "Not proven.",
        },
    ],
)
async def test_installed_framework_sdk_final_roundtrip(monkeypatch, location):
    selected = ModelAdapter(
        ProviderSettings("gemini", "gemini-2.5-flash", "offline-only")
    )
    final = repo_finish([], suspected_location=location).tool_calls[0]["args"]

    async def generate_content(**kwargs):
        return types.GenerateContentResponse(
            candidates=[
                types.Candidate(
                    content=types.Content(
                        role="model",
                        parts=[
                            types.Part.from_function_call(
                                name="RepositoryFindings", args=final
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
        response_format=ToolStrategy(RepositoryFindings, handle_errors=False),
    )
    with tracing_context(enabled=False):
        result = await graph.ainvoke({"messages": [HumanMessage("Inspect")]})
    assert (
        result["structured_response"].internal().suspected_location is None
        if location is None
        else result["structured_response"].internal().suspected_location.commit_sha
        == "a" * 40
    )


@pytest.mark.anyio
@pytest.mark.postgresql
async def test_real_tools_pinned_location_and_downstream_custom_consumption(
    api, repository_http
):
    api.selected[0] = RepositoryAdapter()
    inv = await support_tests.create(api)
    assert inv["state"]["role_engines"]["support"] == "custom"
    assert inv["state"]["role_engines"]["repository"] == "react_v1"
    response = await repo_step(api, inv)
    assert response.status_code == 200, response.text
    state = response.json()
    location = state["state"]["stage_outputs"]["repository"]["details"][
        "suspected_location"
    ]
    assert location["commit_sha"] in {
        x.commit_sha for x in github_settings().manifest.releases.values()
    }
    assert state["model_call_count"] == 3 and state["experiment_count"] == 0
    owner = api.store.resolve_session(api.client.cookies.get("sb_session"))
    source = api.store.get_evidence(owner.id, inv["id"], location["evidence_id"])
    assert (
        source.category == "github_source"
        and source.payload["manifest_hash_verified"] is True
    )
    evidence, tools = api.store.execution_snapshot(owner.id, inv["id"])
    assert {t.tool_name for t in tools} == set(ARGUMENTS)
    assert any(e.category == "github_comparison" for e in evidence)
    assert repository_http
    assert (await repo_step(api, inv)).json()["model_call_count"] == 3
    for n in range(12):
        if state["findings"]:
            break
        next_step = await support_tests.step(api, inv, f"repo_downstream_{n:03}")
        assert next_step.status_code == 200, next_step.text
        state = next_step.json()
    assert state["findings"]["behavior"] == "verified_regression"
    assert {s for s, _ in api.selected[0].custom.calls} == {
        "SupportDecision",
        "ReproductionDecision",
        "VerificationDecision",
    }
    assert state["model_call_count"] == 9 and state["experiment_count"] == 3


@pytest.mark.anyio
@pytest.mark.postgresql
@pytest.mark.parametrize(
    "bad",
    [
        ("get_checkout_source", {"release": "v1.0", "path": "AGENTS.md"}),
        (
            "get_checkout_source",
            {"release": "v1.0", "path": "../oracle/shipping_contract.py"},
        ),
        (
            "get_checkout_source",
            {"release": "v1.0", "path": "https://example.invalid/file"},
        ),
        ("get_checkout_source", {"release": "main", "path": "example.py"}),
        (
            "get_checkout_history",
            {"release": "v1.0", "path": "example.py", "commit_sha": "../HEAD"},
        ),
        ("compare_checkout_sources", {"from_release": "v1.0", "to_release": "HEAD"}),
        ("write_file", {"path": "source.py"}),
    ],
)
async def test_unauthorized_batch_has_zero_tool_effects(api, repository_http, bad):
    api.selected[0] = RepositoryAdapter(
        lambda _: calls(("list_checkout_releases", {}), bad)
    )
    inv = await support_tests.create(api)
    response = await repo_step(api, inv)
    assert response.status_code == 200
    assert not response.json()["state"]["stage_outputs"]
    owner = api.store.resolve_session(api.client.cookies.get("sb_session"))
    assert api.store.execution_snapshot(owner.id, inv["id"]) == ((), ())
    assert repository_http == [] and response.json()["model_call_count"] == 1


@pytest.mark.anyio
@pytest.mark.postgresql
@pytest.mark.parametrize(
    "field,value",
    [
        ("evidence_id", str(uuid4())),
        ("evidence_id", "envelope"),
        ("path", "unapproved.py"),
        ("commit_sha", "a" * 40),
        ("end_line", 100000),
        ("permalink", "https://example.invalid/source#L1"),
        ("start_line", True),
    ],
)
async def test_invalid_suspected_locations_are_rejected_not_downgraded(
    api, repository_http, field, value
):
    def decide(messages):
        if len(observations(messages)) < 4:
            return repo_decision(messages)
        final = repo_finish(messages)
        final.tool_calls[0]["args"]["suspected_location"][field] = (
            observations(messages)[-1]["evidence"][0]["evidence_id"]
            if value == "envelope"
            else value
        )
        return final

    api.selected[0] = RepositoryAdapter(decide)
    inv = await support_tests.create(api)
    response = await repo_step(api, inv)
    assert response.status_code == 200
    assert (
        not response.json()["state"]["stage_outputs"]
        and response.json()["findings"] is None
    )
    assert response.json()["model_call_count"] == 3


@pytest.mark.anyio
@pytest.mark.postgresql
async def test_unknown_source_is_explicit_and_valid(api):
    api.selected[0] = RepositoryAdapter(
        lambda _: repo_finish(
            [], limitations=["Source evidence unavailable; location unknown."]
        )
    )
    inv = await support_tests.create(api)
    response = await repo_step(api, inv)
    handoff = response.json()["state"]["stage_outputs"]["repository"]["details"]
    assert handoff["suspected_location"] is None and handoff["limitations"]


@pytest.mark.anyio
@pytest.mark.postgresql
@pytest.mark.parametrize("mode", ["unavailable", "oversized", "hash_mismatch"])
async def test_unusable_http_source_cannot_become_a_source_claim(
    api, monkeypatch, mode
):
    identity = list(github_settings().manifest.releases.items())[-1]

    def response(request):
        if mode == "unavailable":
            return httpx.Response(404, json={"message": "Missing"})
        content = b"x" * (32769 if mode == "oversized" else 100)
        return httpx.Response(
            200,
            json={
                "type": "file",
                "path": identity[1].source_path,
                "size": len(content),
                "encoding": "base64",
                "content": base64.b64encode(content).decode(),
            },
        )

    monkeypatch.setattr(
        _http,
        "_client",
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(response), trust_env=False
        ),
    )

    def decide(messages):
        seen = observations(messages)
        if not seen:
            return calls(
                (
                    "get_checkout_source",
                    {"release": identity[0], "path": identity[1].source_path},
                )
            )
        return repo_finish(
            [], limitations=["Source verification unavailable; location unknown."]
        )

    api.selected[0] = RepositoryAdapter(decide)
    inv = await support_tests.create(api)
    result = await repo_step(api, inv)
    assert result.status_code == 200, result.text
    assert (
        result.json()["state"]["stage_outputs"]["repository"]["details"][
            "suspected_location"
        ]
        is None
    )


@pytest.mark.anyio
@pytest.mark.postgresql
async def test_oversized_final_findings_fail_without_repair(api):
    api.selected[0] = RepositoryAdapter(
        lambda _: repo_finish(
            [], hypotheses=["x" * 1500] * 6, limitations=["y" * 1500] * 6
        )
    )
    inv = await support_tests.create(api)
    response = await repo_step(api, inv)
    assert response.status_code == 200 and response.json()["model_call_count"] == 1
    assert not response.json()["state"]["stage_outputs"]


def test_large_views_preserve_content_diff_and_original_payload():
    content = ("# sized fixture, not historical source\n" * 800)[:32768]
    source = {
        "content": content,
        "lines": [
            {"number": n, "text": t, "permalink": "pinned"}
            for n, t in enumerate(content.splitlines(), 1)
        ],
        "path": "fixture.py",
        "source_sha256": "a" * 64,
    }
    original = json.dumps(source)
    view = repository_payload("github_source", source)
    assert view["content"] == content and "lines" not in view
    comparison = {"sources": [source, source], "unified_diff": content * 2}
    result = repository_payload("github_comparison", comparison)
    assert result["unified_diff"] == content * 2
    assert "content" not in result["sources"][0]
    assert json.dumps(source) == original


def test_repository_continuation_keeps_large_source_and_rejects_oversized_context():
    execution_id, evidence_id = uuid4(), uuid4()
    content = "# large view fixture\n" * 1200
    payload = {"content": content, "lines": content.splitlines(), "path": "fixture.py"}
    item = SimpleNamespace(
        id=evidence_id,
        execution_id=execution_id,
        trust="untrusted_data",
        category="github_source",
        source_id="fixture",
        payload=payload,
    )
    tool = SimpleNamespace(id=execution_id, stage="repository", status="succeeded")
    inv = SimpleNamespace(
        complaint="Question",
        ticket_id=None,
        model_call_limit=10,
        model_call_count=1,
        experiment_limit=8,
        experiment_count=0,
        state=SimpleNamespace(stage_outputs={}, public_updates={}, agent_steps={}),
    )
    context = model_context(inv, [item], [tool], "repository", {}, repository_view=True)
    assert context["evidence"][0]["payload"]["content"] == content
    item.payload = {**payload, "content": "x" * 180001}
    with pytest.raises(ValueError):
        model_context(inv, [item], [tool], "repository", {}, repository_view=True)


def restart_decision(messages):
    context = json.loads(
        next(m.content for m in messages if isinstance(m, HumanMessage))
    )
    source = next(e for e in context["evidence"] if e["category"] == "github_source")
    payload = source["payload"]
    assert payload["content"] and context["handoffs"] == {}
    return repo_finish(
        [],
        evidence_ids=[source["evidence_id"]],
        suspected_location={
            "evidence_id": source["evidence_id"],
            "path": payload["path"],
            "commit_sha": payload["commit_sha"],
            "start_line": 1,
            "end_line": 1,
            "permalink": payload["permalink"] + "#L1",
            "limitation": "Candidate from owned source; causality remains unproven.",
        },
    )


def restart_repository(database, credential, investigation_id, sender):
    async def run():
        store = Store(database)
        app.dependency_overrides[get_store] = lambda: store
        workflow.get_model_adapter = lambda: RepositoryAdapter(restart_decision)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url=store.settings.app_origin,
            headers={"Origin": store.settings.app_origin},
        ) as client:
            client.cookies.set("sb_session", credential, path="/svc/api")
            response = await client.post(
                f"/svc/api/investigations/{investigation_id}/step",
                headers={"Idempotency-Key": "repo_restart_001"},
                json={"stage": "repository"},
            )
            sender.send({"status": response.status_code, "state": response.json()})

    try:
        asyncio.run(run())
    except Exception:
        sender.send({"status": 0, "error": "controlled_restart_failed"})
    finally:
        sender.close()


@pytest.mark.anyio
@pytest.mark.postgresql
async def test_repository_yield_then_separate_process_continuation(
    api, repository_http, monkeypatch
):
    elapsed = [0]
    monkeypatch.setattr(
        react_runtime,
        "time",
        SimpleNamespace(monotonic=lambda: time.monotonic() + elapsed[0]),
    )
    selected = list(github_settings().manifest.releases.items())[-1]

    def decide(messages):
        elapsed[0] = 50
        return calls(
            (
                "get_checkout_source",
                {"release": selected[0], "path": selected[1].source_path},
            )
        )

    api.selected[0] = RepositoryAdapter(decide)
    inv = await support_tests.create(api)
    first = await repo_step(api, inv)
    assert first.status_code == 200 and first.json()["model_call_count"] == 1
    assert not first.json()["state"]["stage_outputs"]
    assert (await repo_step(api, inv)).json()["model_call_count"] == 1
    elapsed[0] = 0
    fresh = api.store.database.local_reconnect()
    fresh.settings = replace(fresh.settings, repository_engine="custom")
    context = multiprocessing.get_context("spawn")
    receiver, sender = context.Pipe(duplex=False)
    process = context.Process(
        target=restart_repository,
        args=(fresh, api.client.cookies.get("sb_session"), inv["id"], sender),
    )
    process.start()
    sender.close()
    try:
        assert await asyncio.to_thread(receiver.poll, 30)
        response = receiver.recv()
        assert response["status"] == 200, response
        assert response["state"]["model_call_count"] == 2
        assert response["state"]["state"]["stage_outputs"]["repository"]["details"][
            "suspected_location"
        ]
    finally:
        receiver.close()
        await asyncio.to_thread(process.join, 10)
        if process.is_alive():
            process.terminate()
            await asyncio.to_thread(process.join, 5)
    assert process.exitcode == 0
    owner = api.store.resolve_session(api.client.cookies.get("sb_session"))
    assert len(api.store.execution_snapshot(owner.id, inv["id"])[1]) == 1


@pytest.mark.anyio
@pytest.mark.postgresql
async def test_both_native_investigators_merge_independently(api, repository_http):
    api.store.settings = replace(api.store.settings, support_engine="react_v1")

    def decide(messages):
        context = json.loads(
            next(m.content for m in messages if isinstance(m, HumanMessage))
        )
        return (
            repo_decision(messages)
            if context["stage"] == "repository"
            else support_tests.support_decision(messages)
        )

    api.selected[0] = RepositoryAdapter(decide)
    inv = await support_tests.create(api)
    support, repository = await asyncio.gather(
        support_tests.step(api, inv, "native_support_001", stage="support"),
        repo_step(api, inv, "native_repository_001"),
    )
    assert support.status_code == repository.status_code == 200
    state = (await api.client.get(f"/svc/api/investigations/{inv['id']}")).json()
    assert set(state["state"]["stage_outputs"]) == {"support", "repository"}
    assert state["model_call_count"] == 6 and state["experiment_count"] == 0
    support_ids = set(state["state"]["stage_outputs"]["support"]["evidence_ids"])
    repository_ids = set(state["state"]["stage_outputs"]["repository"]["evidence_ids"])
    assert support_ids and repository_ids and support_ids.isdisjoint(repository_ids)
    for n in range(6):
        response = await support_tests.step(api, inv, f"native_downstream_{n:03}")
        state = response.json()
        if state["findings"]:
            break
    assert state["findings"]["behavior"] == "verified_regression"
    assert {s for s, _ in api.selected[0].custom.calls} == {
        "ReproductionDecision",
        "VerificationDecision",
    }


@pytest.mark.postgresql
@pytest.mark.parametrize("limit", [10, 20])
def test_two_react_leases_share_atomic_reservations(local_store, limit):
    local_store.settings = replace(
        local_store.settings, support_engine="react_v1", model_limit=limit
    )
    owner, _ = local_store.create_session()
    inv = local_store.create_investigation(
        owner.id, m.CreateInvestigation(complaint="Question"), "native_budget_create"
    )
    leases = [
        local_store.claim_agent_step(
            owner.id, inv.id, role, "native_budget_" + role, engine="react_v1"
        )
        for role in ("support", "repository")
    ]

    def reserve(n):
        return local_store.reserve(
            owner.id,
            leases[n % 2],
            "model",
            f"native_reservation_{n:03}",
            provider="test",
            model="controlled",
        )

    with ThreadPoolExecutor(max_workers=4) as executor:
        reserved = list(executor.map(reserve, range(limit + 8)))
    assert sum(x is not None for x in reserved) == limit
    assert local_store.get_investigation(owner.id, inv.id).model_call_count == limit


@pytest.mark.anyio
@pytest.mark.postgresql
async def test_repository_cancellation_keeps_pending_fence_until_explicit_recovery(api):
    ready = asyncio.Event()

    class BlockedChat(ControlledChat):
        async def _agenerate(self, *args, **kwargs):
            ready.set()
            await asyncio.sleep(60)

    selected = RepositoryAdapter()
    selected.client = BlockedChat(decide=lambda _: repo_finish([]))
    api.selected[0] = selected
    inv = await support_tests.create(api)
    task = asyncio.create_task(repo_step(api, inv))
    await asyncio.wait_for(ready.wait(), 5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert (await repo_step(api, inv, "repo_competing_001")).status_code == 409
    with api.store.database.transaction() as connection:
        connection.execute(
            "UPDATE sb_stage_executions SET "
            "expires_at=clock_timestamp()-interval '1 second' "
            "WHERE investigation_id=%s",
            (inv["id"],),
        )
    assert (await repo_step(api, inv)).status_code == 409
    api.selected[0] = RepositoryAdapter(lambda _: repo_finish([]))
    resumed = await repo_step(api, inv, "repo_recovered_001")
    assert resumed.status_code == 200 and resumed.json()["model_call_count"] == 2


@pytest.mark.postgresql
def test_repository_mapping_capture_and_custom_rollback(local_store):
    owner, _ = local_store.create_session()
    inv = local_store.create_investigation(
        owner.id, m.CreateInvestigation(complaint="Question"), "repo_capture_create"
    )
    local_store.settings = replace(local_store.settings, repository_engine="custom")
    same = local_store.create_investigation(
        owner.id, m.CreateInvestigation(complaint="Question"), "repo_capture_create"
    )
    assert same.state.role_engines["repository"] == "react_v1"
    with pytest.raises(ExecutionDisabled):
        local_store.claim_agent_step(
            owner.id, inv.id, "repository", "repo_rollback_001"
        )
    ordinary = Store(Database(local_store.settings, schema=local_store.database.schema))
    assert ordinary.get_investigation(owner.id, inv.id).state.role_engines
    with pytest.raises(StorageConfigurationError):
        ordinary.specialist_engine(owner.id, inv.id, "repository")
