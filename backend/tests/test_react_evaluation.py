"""Evaluation preparation: controlled decisions, actual API/tools and local SQL.

Factories below are test-only; the CLI cannot select them. No paid calls.
"""

import base64
import json
import subprocess
import time
from dataclasses import replace
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import httpx
import pytest

from backend.agents import react_runtime
from backend.evaluation import live, react, react_results
from backend.providers import model_factory
from backend.storage.database import Database
from backend.storage.migrate import migrate
from backend.storage.repository import Store
from backend.storage.safety import content_hash
from backend.tests import test_react_repository as repo_tests
from backend.tests import test_react_reproduction as repro_tests
from backend.tests import test_react_support_workflow as support_tests
from backend.tests import test_react_verification as verifier_tests
from backend.tests import test_storage_postgres as pg_tests
from backend.tests.test_react_support import (
    ControlledChat,
    adapter,
    calls,
    finish,
    observations,
)
from backend.tools import _http
from backend.tools._config import github_settings

pg_store = pg_tests.store


@pytest.fixture
def provider_configuration(monkeypatch):
    for name in (
        "MODEL_PROVIDER",
        "MODEL_ACTION_MODE",
        "GEMINI_MODEL",
        "GEMINI_API_KEY",
        "LITELLM_MODEL",
        "LITELLM_API_KEY",
        "LITELLM_BASE_URL",
    ):
        monkeypatch.delenv(name, raising=False)

    def configure(provider, model=None):
        model = model or "tenant/model_" + uuid4().hex + ":native"
        monkeypatch.setenv("MODEL_PROVIDER", provider)
        monkeypatch.setenv("MODEL_ACTION_MODE", "native")
        monkeypatch.setenv(provider.upper() + "_MODEL", model)
        monkeypatch.setenv(provider.upper() + "_API_KEY", "offline-evaluator-key")
        if provider == "litellm":
            monkeypatch.setenv("LITELLM_BASE_URL", "https://gateway.invalid/v1")
        return model

    return configure


def forbid_evaluation_execution(monkeypatch, tmp_path):
    monkeypatch.setattr(react, "ARTIFACT_ROOT", tmp_path / "artifacts")

    def forbidden(*args, **kwargs):
        pytest.fail("Preflight must not construct a provider or start resources")

    for name in ("local_postgres", "local_checkout", "get_model_adapter", "evaluate"):
        monkeypatch.setattr(react, name, forbidden)


@pytest.mark.parametrize(
    "provider,model",
    [("gemini", "gemini-2.5-flash"), ("gemini", None), ("litellm", None)],
)
def test_selected_native_configuration_reads_only_selected_provider(
    monkeypatch, tmp_path, capsys, provider_configuration, provider, model
):
    model = provider_configuration(provider, model)
    other = "LITELLM" if provider == "gemini" else "GEMINI"
    getenv = model_factory.os.getenv
    read = []

    def selected_only(name, default=None):
        assert not name.startswith(other + "_"), "Unselected provider was inspected"
        read.append(name)
        return getenv(name, default)

    monkeypatch.setattr(model_factory.os, "getenv", selected_only)
    forbid_evaluation_execution(monkeypatch, tmp_path)
    assert react.main(["--check-config"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result == {
        "configured": True,
        "provider": provider,
        "model": model,
        "action_mode": "native",
        "required_action_mode": "native",
        "model_calls": 0,
    }
    assert provider.upper() + "_API_KEY" in read
    assert not (tmp_path / "artifacts").exists()
    assert "offline-evaluator-key" not in json.dumps(result)
    assert "gateway.invalid" not in json.dumps(result)


@pytest.mark.parametrize(
    "provider,field,value",
    [
        ("gemini", "MODEL_PROVIDER", None),
        ("litellm", "MODEL_PROVIDER", "unsupported"),
        ("gemini", "GEMINI_API_KEY", None),
        ("litellm", "LITELLM_API_KEY", None),
        ("gemini", "GEMINI_MODEL", None),
        ("litellm", "LITELLM_MODEL", None),
        ("gemini", "GEMINI_MODEL", "invalid alias"),
        ("litellm", "LITELLM_MODEL", "invalid alias"),
        ("gemini", "GEMINI_API_KEY", "invalid fixture key"),
        ("litellm", "LITELLM_API_KEY", "invalid fixture key"),
        ("gemini", "MODEL_ACTION_MODE", "json"),
        ("litellm", "MODEL_ACTION_MODE", "json"),
        ("litellm", "MODEL_ACTION_MODE", "unsupported"),
        ("litellm", "LITELLM_BASE_URL", None),
        ("litellm", "LITELLM_BASE_URL", "http://gateway.invalid/v1"),
        ("litellm", "LITELLM_BASE_URL", "https://user:fixture@gateway.invalid/v1"),
        ("litellm", "LITELLM_BASE_URL", "https://gateway.invalid/v1?token=fixture"),
    ],
)
def test_invalid_selected_configuration_stops_before_execution(
    monkeypatch, tmp_path, capsys, provider_configuration, provider, field, value
):
    provider_configuration(provider)
    if value is None:
        monkeypatch.delenv(field, raising=False)
    else:
        monkeypatch.setenv(field, value)
    forbid_evaluation_execution(monkeypatch, tmp_path)
    assert react.main(["--check-config"]) == 2
    result = json.loads(capsys.readouterr().out)
    assert result["configured"] is False and result["model_calls"] == 0
    assert result["provider"] is None and result["model"] is None
    assert react.main(["--live"]) == 2
    assert not (tmp_path / "artifacts").exists()
    assert "Gemini" not in capsys.readouterr().out


@pytest.mark.parametrize("provider", ["gemini", "litellm"])
@pytest.mark.parametrize("limit", [10, 15, 20])
def test_cli_reports_selected_provider_and_preserves_bounds(
    monkeypatch, tmp_path, capsys, provider_configuration, provider, limit
):
    model = provider_configuration(provider)
    monkeypatch.setattr(react, "ARTIFACT_ROOT", tmp_path)

    async def reporting_only(args, report, directory):
        # CLI reporting only; the real four-agent controlled path is tested below.
        assert args.case == "regression" and args.max_model_calls == limit
        assert report["provider"] == provider and report["model"] == model
        report.update(
            cleanup="removed",
            checkout_cleanup="stopped",
            stopped="terminal",
            evaluation={"execution_success": True},
            model_reservations=0,
        )

    monkeypatch.setattr(react, "evaluate", reporting_only)
    assert react.main(["--live", "--max-model-calls", str(limit)]) == 0
    result = json.loads(next(tmp_path.glob("*/summary.json")).read_text())
    assert result["model_mode"] == "live_model"
    assert result["provider"] == provider and result["model"] == model
    assert result["action_mode"] == "native" and result["model_limit"] == limit
    assert result["experiment_limit"] == 8 and result["max_steps"] == 12
    assert result["max_safe_yield_continuations"] == 4
    assert result["wall_seconds"] == 600 and react.STEP_TIMEOUT == 120
    assert result["model_reservations"] == 0
    combined = capsys.readouterr().out + json.dumps(result)
    assert "offline-evaluator-key" not in combined and "gateway.invalid" not in combined


def test_infrastructure_mode_never_reads_provider_configuration(
    monkeypatch, tmp_path, capsys
):
    def forbidden():
        pytest.fail("Infrastructure-only mode must not inspect provider configuration")

    async def no_models(args, report, directory):
        assert args.infrastructure_only
        report.update(
            cleanup="removed", checkout_cleanup="stopped", model_reservations=0
        )

    monkeypatch.setattr(react, "configuration", forbidden)
    monkeypatch.setattr(react, "evaluate", no_models)
    monkeypatch.setattr(react, "ARTIFACT_ROOT", tmp_path)
    assert react.main(["--infrastructure-only"]) == 0
    result = json.loads(next(tmp_path.glob("*/summary.json")).read_text())
    assert result["model_mode"] == "no_models"
    assert result["provider"] is None and result["model"] is None
    assert result["action_mode"] is None


def unit_snapshot(behavior="insufficient_evidence"):
    selected = {"release": "v1.1", "subtotal_cents": 11000, "discount_percent": 15}
    quote_id, execution_id = str(uuid4()), str(uuid4())
    payload = {
        "status": "success",
        "http_status": 200,
        "request": selected,
        "response": {"total_cents": 10100},
    }
    assertion = {
        "independently_verified": True,
        "statement": "Controlled unit evidence",
        "evidence_ids": [quote_id],
    }
    return {
        "investigation": {
            "status": "completed",
            "findings": {"behavior": behavior},
            "experiment_count": 3,
            "state": {
                "stage_outputs": {
                    **{s: {"details": {}} for s in live.SPECIALISTS},
                    "verification": {"details": {"replay_request": selected}},
                },
                "result": {"evidence_ids": [quote_id]},
            },
        },
        "usage": [
            {
                "kind": "model",
                "stage": s,
                "ordinal": n + 1,
                "outcome": "succeeded",
                "input_tokens": 10,
                "output_tokens": None,
            }
            for n, s in enumerate(live.SPECIALISTS)
        ],
        "tools": [
            {
                "id": execution_id,
                "stage": "verification",
                "fence": 1,
                "tool_name": "run_checkout_quote",
                "arguments": selected,
                "status": "succeeded",
                "operation_key": "action_4_final_replay",
                "result": payload,
            }
        ],
        "evidence": [
            {
                "id": quote_id,
                "category": "checkout_observation",
                "execution_id": execution_id,
                "payload": payload,
                "content_hash": content_hash(payload),
            },
            {
                "id": str(uuid4()),
                "category": "verified_assertion",
                "trust": "host_assertion",
                "provenance": {"stage": "verification", "fence": 1},
                "payload": assertion,
                "content_hash": content_hash(assertion),
            },
        ],
        "events": [],
        "stages": [{"stage": "verification", "status": "completed", "fence": 1}],
    }


def unit_calls():
    return [
        {
            "ordinal": n + 1,
            "provider_response_received": True,
            "response_diagnostics": {"reasoning_tokens": None},
        }
        for n in range(4)
    ]


def test_completed_inconclusive_execution_is_separate_from_diagnosis():
    data = unit_snapshot()
    result = react_results.evaluate_snapshot(data, "regression", unit_calls())
    assert result["execution_success"] is True and result["diagnosis_success"] is False
    assert "human review" in result["investigation_quality"]["assessment"]
    assert (
        result["known_input_tokens_sum"] == 40 and result["total_output_tokens"] is None
    )
    assert result["total_reasoning_tokens"] is None


@pytest.mark.parametrize(
    "change",
    [
        "selection",
        "fence",
        "preliminary",
        "hash",
        "response",
        "scope",
        "assertion",
        "assertion_hash",
    ],
)
def test_report_replay_audit_rejects_wrong_identity_or_provenance(change):
    data = unit_snapshot("verified_regression")
    assert (
        react_results.replay_identity(data)["accepted_replay_matches_selection"] is True
    )
    if change == "selection":
        data["investigation"]["state"]["stage_outputs"]["verification"]["details"][
            "replay_request"
        ] = {}
    elif change == "fence":
        data["stages"][0]["fence"] += 1
    elif change == "preliminary":
        data["tools"][0]["operation_key"] = "react_tool_preliminary"
    elif change == "hash":
        data["evidence"][0]["content_hash"] = "a" * 64
    elif change == "response":
        data["tools"][0]["result"] = {"status": "blocked"}
    elif change == "assertion":
        data["evidence"][1]["provenance"]["fence"] = 2
    elif change == "assertion_hash":
        data["evidence"][1]["content_hash"] = "a" * 64
    else:
        data["investigation"]["state"]["result"]["evidence_ids"] = []
    result = react_results.evaluate_snapshot(data, "regression", unit_calls())
    assert result["replay_identity"]["accepted_replay_matches_selection"] is False
    assert result["diagnosis_success"] is False


def test_missing_calls_or_handoffs_cannot_pass_execution():
    data = unit_snapshot()
    assert (
        react_results.evaluate_snapshot(data, "regression", [])["execution_success"]
        is False
    )
    del data["investigation"]["state"]["stage_outputs"]["repository"]
    assert not react_results.evaluate_snapshot(data, "regression", unit_calls())[
        "execution_success"
    ]


def test_unknown_case_is_labeled_uncertainty_handling():
    result = react_results.evaluate_snapshot(
        unit_snapshot(), "insufficient", unit_calls()
    )
    assert result["diagnosis_success"] is True
    assert "not_regression_identification" in result["diagnosis_kind"]


def test_evaluation_inputs_contain_no_expected_results_or_case_controls():
    assert set(react.CASES) == {"regression", "healthy", "changed", "insufficient"}
    for name, request in react.CASES.items():
        assert request.model_dump().keys() == {"complaint", "ticket_id"}
        assert "oracle" not in request.complaint.casefold()
        assert "verified_regression" not in request.complaint
    assert react.CASES["insufficient"].ticket_id is None


@pytest.mark.parametrize(
    "arguments",
    [
        [],
        ["--live", "--case", "all"],
        ["--live", "--max-model-calls", "21"],
        ["--live", "--infrastructure-only"],
    ],
)
def test_cli_refuses_implicit_or_unbounded_invocations(arguments):
    with pytest.raises(SystemExit):
        react.parser().parse_args(arguments)
    assert react.parser().parse_args(["--live"]).max_model_calls == 15
    assert (
        react.parser().parse_args(["--live", "--max-model-calls", "20"]).max_model_calls
        == 20
    )


def test_config_check_and_missing_key_never_start_resources(
    monkeypatch, tmp_path, capsys
):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql://forbidden@production.invalid/db")
    monkeypatch.setattr(react, "ARTIFACT_ROOT", tmp_path / "artifacts")

    def forbidden(*args, **kwargs):
        pytest.fail("Missing-key preflight must not create a resource or model")

    monkeypatch.setattr(react, "local_postgres", forbidden)
    monkeypatch.setattr(react, "get_model_adapter", forbidden)
    assert react.main(["--check-config"]) == 2
    assert react.main(["--live"]) == 2
    assert not (tmp_path / "artifacts").exists()
    assert "model_calls" in capsys.readouterr().out


def test_artifacts_are_bounded_and_reject_private_data(monkeypatch, tmp_path):
    for name, value in (
        ("../escape", {}),
        ("unsafe", {"private_reasoning": "never save"}),
        ("unsafe", {"api_key": "never save"}),
    ):
        with pytest.raises(ValueError):
            react_results.artifact(tmp_path, name, value)
    with pytest.raises(ValueError):
        react_results.artifact(tmp_path, "large", {"text": "x" * 100}, maximum=20)
    monkeypatch.setattr(react_results, "DIRECTORY_LIMIT", 100)
    react_results.artifact(tmp_path, "small", {"ok": True})
    with pytest.raises(ValueError):
        react_results.artifact(tmp_path, "over", {"text": "x" * 100})
    assert list(tmp_path.glob("*.json")) == [tmp_path / "small.json"]
    assert not list(tmp_path.glob("*.tmp"))
    safe = react.failure(
        RuntimeError("Bearer forbidden private provider content"), "step"
    )
    assert "forbidden" not in json.dumps(safe)
    assert "provider content" not in json.dumps(safe)


def install_controlled_http():
    """Test-only transport; quotes use real sockets, source bytes are genuine Git."""
    settings = github_settings()
    root = Path(__file__).parents[2]

    def git(*args):
        result = subprocess.run(
            ["git", "-c", f"safe.directory={root.as_posix()}", *args],
            cwd=root,
            capture_output=True,
            check=True,
        )
        return result.stdout

    async def respond(request):
        if request.url.host == "127.0.0.1":
            async with httpx.AsyncClient(
                trust_env=False, follow_redirects=False
            ) as client:
                return await client.send(request)
        assert request.method == "GET" and request.url.host == "api.github.com"
        if "/contents/" in request.url.path:
            sha = request.url.params["ref"]
            path = request.url.path.split("/contents/", 1)[1]
            assert sha in {r.commit_sha for r in settings.manifest.releases.values()}
            body = git("show", f"{sha}:{path}").replace(b"\r\n", b"\n")
            return httpx.Response(
                200,
                json={
                    "type": "file",
                    "path": path,
                    "size": len(body),
                    "encoding": "base64",
                    "content": base64.b64encode(body).decode(),
                },
            )
        sha, path = request.url.params["sha"], request.url.params["path"]
        entries = git("log", "--format=%H %cI", sha, "--", path).decode().splitlines()
        approved = {r.commit_sha for r in settings.manifest.releases.values()}
        return httpx.Response(
            200,
            json=[
                {"sha": s, "commit": {"committer": {"date": d}}}
                for s, d in (e.split(" ", 1) for e in entries)
                if s in approved
            ][:5],
        )

    _http._client = lambda: httpx.AsyncClient(
        transport=httpx.MockTransport(respond), trust_env=False, follow_redirects=False
    )


def controlled_factory(subtotal=11000, discount=15):
    install_controlled_http()
    reproduce = repro_tests.decision(subtotal, discount)

    def select(messages):
        context = repro_tests.initial_context(messages)
        if context["stage"] == "support":
            return support_tests.support_decision(messages)
        if context["stage"] == "repository":
            return repo_tests.repo_decision(messages)
        if context["stage"] in ("reproduction", "follow_up"):
            return reproduce(messages)
        return verifier_tests.finish(messages)

    return adapter(ControlledChat(decide=select))


def controlled_provider_factory():
    """Spawn-safe fixture: real central factory, selected SDK client controlled."""
    selected = model_factory.ProviderSettings.from_env()
    assert selected.key == "offline-evaluator-key"
    client = controlled_factory().client
    constructor = (
        "langchain_google_genai.ChatGoogleGenerativeAI"
        if selected.provider == "gemini"
        else "langchain_openai.ChatOpenAI"
    )
    with patch(constructor, return_value=client) as sdk:
        result = model_factory.get_model_adapter()
    sdk.assert_called_once()
    assert sdk.call_args.kwargs["model"] == selected.model
    assert sdk.call_args.kwargs["max_retries"] == 0
    assert sdk.call_args.kwargs["max_tokens"] == 4096
    assert result.settings.provider == selected.provider
    assert result.client is client
    return result


def yield_factory():
    install_controlled_http()
    elapsed = [0]
    react_runtime.time = SimpleNamespace(
        monotonic=lambda: time.monotonic() + elapsed[0]
    )
    normal = controlled_factory().client.decide

    def select(messages):
        context = repro_tests.initial_context(messages)
        if context["stage"] == "support":
            seen = observations(messages)
            if not context["evidence"]:
                elapsed[0] = 50
                return calls(("get_support_ticket", {"ticket_id": "TKT-1001"}))
            if not seen:
                return calls(
                    ("get_policy_document", {"document_id": "POL-100"}),
                    ("get_policy_document", {"document_id": "POL-110"}),
                )
            records = [*context["evidence"], *[e for o in seen for e in o["evidence"]]]
            return finish(
                [],
                evidence_ids=[e["evidence_id"] for e in records],
                policy_evidence_ids=[
                    e["evidence_id"]
                    for e in records
                    if e["category"] == "policy_section"
                ],
            )
        return normal(messages)

    return adapter(ControlledChat(decide=select))


def interrupted_factory():
    def select(messages):
        raise RuntimeError("Bearer forbidden-content private provider thoughts")

    return adapter(ControlledChat(decide=select))


def insufficient_factory():
    def select(messages):
        context = repro_tests.initial_context(messages)
        stage = context["stage"]
        if stage == "support":
            return finish(
                [],
                missing_information=["Cart inputs unavailable."],
                limitations=["No order reference."],
            )
        if stage == "repository":
            if not observations(messages):
                return calls(("list_checkout_releases", {}))
            return repo_tests.repo_finish(
                messages,
                suspected_location=None,
                limitations=["No source hypothesis justified."],
            )
        if stage == "reproduction":
            return repro_tests.reproduction_finish(
                messages, tested_scope=[], limitations=["Cart inputs unavailable."]
            )
        return verifier_tests.finish(
            messages, proposed_behavior="insufficient_evidence", replay_request=None
        )

    return adapter(ControlledChat(decide=select))


@pytest.fixture
def local_store(pg_store):
    settings = replace(
        pg_store.settings,
        support_engine="react_v1",
        repository_engine="react_v1",
        reproduction_engine="react_v1",
        verification_engine="react_v1",
    )
    with Database.local_evaluation(settings) as database:
        migrate(database)
        yield Store(database)


@pytest.mark.anyio
@pytest.mark.postgresql
@pytest.mark.parametrize("provider", ["gemini", "litellm"])
@pytest.mark.parametrize("limit", [10, 15])
async def test_four_native_specialists_use_selected_central_factory(
    local_store, tmp_path, monkeypatch, provider_configuration, provider, limit
):
    model = provider_configuration(provider)
    local_store.settings = replace(local_store.settings, model_limit=limit)

    def forbidden(*args, **kwargs):
        pytest.fail("Four-ReAct evaluation must not add a proposal probe")

    monkeypatch.setattr(live, "proposal_probe", forbidden)
    with live.local_checkout({}):
        report = {"provider": provider, "model": model, "model_mode": "controlled_test"}
        await react.run_case(
            local_store,
            tmp_path,
            "regression",
            report,
            factory=controlled_provider_factory,
        )
    assert report["stopped"] == "terminal"
    assert report["evaluation"]["execution_success"] is True
    assert report["evaluation"]["diagnosis_success"] is True
    assert report["evaluation"]["replay_identity"]["accepted_replay_matches_selection"]
    assert report["model_reservations"] == 10 and report["experiment_count"] == 3
    assert len(report["steps"]) == 4 and report["safe_yields"] == 0
    data = json.loads((tmp_path / "evidence.json").read_text())
    assert data["investigation"]["model_call_limit"] == limit
    assert data["investigation"]["state"]["role_engines"] == {
        role: "react_v1" for role in live.SPECIALISTS
    }
    reservations = [r for r in data["usage"] if r["kind"] == "model"]
    assert len(reservations) == 10
    assert {r["provider"] for r in reservations} == {provider}
    assert {r["model"] for r in reservations} == {model}
    assert all(r["outcome"] == "succeeded" for r in reservations)
    audit = json.loads((tmp_path / "model_calls.json").read_text())
    assert len(audit) == 10 and {c["provider"] for c in audit} == {provider}
    assert {c["requested_model"] for c in audit} == {model}
    assert {c["stage"] for c in audit} == set(live.SPECIALISTS)
    assert "offline-evaluator-key" not in " ".join(
        p.read_text() for p in tmp_path.glob("*.json")
    )


@pytest.mark.anyio
@pytest.mark.postgresql
@pytest.mark.parametrize(
    "case,subtotal,discount,behavior",
    [
        ("regression", 11000, 15, "verified_regression"),
        ("healthy", 8000, 15, "not_reproduced_in_tested_scope"),
        ("changed", 12500, 25, "verified_regression"),
    ],
)
async def test_case_runner_real_processes_api_http_and_artifacts(
    local_store, tmp_path, case, subtotal, discount, behavior
):
    resource = {}
    with live.local_checkout(resource):
        report = {"model_mode": "controlled_test"}
        await react.run_case(
            local_store,
            tmp_path,
            case,
            report,
            factory=partial(controlled_factory, subtotal, discount),
        )
    result = report["evaluation"]
    assert report["stopped"] == "terminal", report
    assert result["execution_success"] is True and result["diagnosis_success"] is True
    assert result["actual_behavior"] == behavior
    assert result["replay_identity"]["accepted_replay_matches_selection"] is True
    assert report["model_reservations"] == 10 and report["experiment_count"] == 3
    assert len(report["steps"]) == 4
    assert len(json.loads((tmp_path / "model_calls.json").read_text())) == 10
    data = json.loads((tmp_path / "evidence.json").read_text())
    assert "owner_session_id" not in data["investigation"]
    assert all(t["status"] == "succeeded" for t in data["tools"])
    assert resource["checkout_cleanup"] == "stopped"


@pytest.mark.anyio
@pytest.mark.postgresql
async def test_clean_yield_continues_only_from_durable_evidence_in_fresh_process(
    local_store, tmp_path
):
    with live.local_checkout({}):
        report = {}
        await react.run_case(
            local_store, tmp_path, "regression", report, factory=yield_factory
        )
    assert report["stopped"] == "terminal", report
    assert report["safe_yields"] == 1 and len(report["steps"]) == 5
    assert report["model_reservations"] == 10 and report["experiment_count"] == 3
    assert report["evaluation"]["diagnosis_success"] is True


@pytest.mark.anyio
@pytest.mark.postgresql
async def test_invalid_or_interrupted_execution_is_not_retried_or_logged_raw(
    local_store, tmp_path
):
    with live.local_checkout({}):
        report = {}
        await react.run_case(
            local_store, tmp_path, "regression", report, factory=interrupted_factory
        )
    assert report["stopped"] == "step_failed_or_uncertain_no_retry"
    assert len(report["steps"]) == report["model_reservations"] == 1
    assert report["evaluation"]["execution_success"] is False
    combined = " ".join(p.read_text() for p in tmp_path.glob("*.json"))
    assert (
        "forbidden-content" not in combined
        and "private provider thoughts" not in combined
    )


@pytest.mark.anyio
@pytest.mark.postgresql
async def test_incomplete_evidence_can_complete_without_claiming_regression(
    local_store, tmp_path
):
    with live.local_checkout({}):
        report = {}
        await react.run_case(
            local_store, tmp_path, "insufficient", report, factory=insufficient_factory
        )
    assert report["stopped"] == "terminal", report
    assert report["evaluation"]["execution_success"] is True
    assert report["evaluation"]["actual_behavior"] == "insufficient_evidence"
    assert report["experiment_count"] == 0 and report["model_reservations"] == 5
    assert "not_regression_identification" in report["evaluation"]["diagnosis_kind"]


@pytest.mark.anyio
@pytest.mark.postgresql
@pytest.mark.parametrize("stop", ["wall", "steps", "yields", "no_progress"])
async def test_host_boundaries_stop_without_unlimited_step_requests(
    local_store, tmp_path, monkeypatch, stop
):
    observed = []
    if stop == "wall":
        monkeypatch.setattr(react, "WALL_SECONDS", 0)
    elif stop == "steps":
        monkeypatch.setattr(react, "MAX_STEPS", 0)
    elif stop == "yields":
        monkeypatch.setattr(react, "MAX_YIELDS", 0)
    else:
        monkeypatch.setattr(react, "MAX_STEPS", 1)

    # Missing provider is never contacted in wall/step/no-progress paths.
    if stop == "no_progress":

        async def nothing(*args):
            observed.append(True)
            return {"http_status": 200}

        runner = nothing
    else:

        async def runner(*args):
            observed.append(True)
            return await react.invoke_step(*args[:-1], yield_factory)

    with live.local_checkout({}):
        report = {}
        await react.run_case(
            local_store, tmp_path, "regression", report, step_runner=runner
        )
    assert len(observed) <= 1
    assert report["stopped"] in {
        "evaluation_wall_deadline",
        "safe_yield_limit",
        "no_progress",
        "step_request_limit",
    }
    assert report["model_reservations"] <= 1
