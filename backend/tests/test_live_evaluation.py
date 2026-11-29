"""Offline evaluation-runner safety tests, never evidence of live-model success."""

import json
from contextlib import nullcontext
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from backend.evaluation import live


def report_data(behavior="insufficient_evidence", completed=True):
    return {
        "investigation": {
            "status": "completed" if completed else "awaiting_stage",
            "state": {
                "stage_outputs": {name: {} for name in live.SPECIALISTS},
                "result": {"evidence_ids": ["sample-quote-id"]},
            },
            "findings": {"behavior": behavior},
            "experiment_count": 1,
        },
        "usage": [
            {
                "kind": "model",
                "stage": name,
                "outcome": "succeeded",
                "input_tokens": None,
                "output_tokens": None,
            }
            for name in live.SPECIALISTS
        ],
        "tools": [],
        "evidence": [
            {
                "id": "sample-quote-id",
                "category": "checkout_observation",
                "payload": {
                    "status": "success",
                    "request": {
                        "release": "v1.1",
                        "subtotal_cents": 11000,
                        "discount_percent": 15,
                    },
                },
            }
        ],
    }


def test_inconclusive_completion_is_not_a_successful_diagnosis():
    result = live.assessment(report_data(), "regression")
    assert result["execution_success"] is True
    assert result["diagnosis_success"] is False
    assert "requires" in result["investigation_quality"]
    assert result["total_input_tokens"] is result["total_output_tokens"] is None
    assert result["calls_with_unknown_token_usage"] == 4


def test_reported_cart_must_have_been_tested_for_diagnosis_success():
    data = report_data("verified_regression")
    assert live.assessment(data, "regression")["diagnosis_success"] is True
    data["investigation"]["state"]["result"]["evidence_ids"] = []
    checked = live.assessment(data, "regression")
    assert checked["reported_cart_tested"] is True
    assert checked["diagnosis_success"] is False
    data["investigation"]["state"]["result"]["evidence_ids"] = ["sample-quote-id"]
    assert live.assessment(data, "changed")["diagnosis_success"] is False
    data["evidence"][0]["payload"]["request"]["discount_percent"] = 25
    data["evidence"][0]["payload"]["request"]["subtotal_cents"] = 12500
    assert live.assessment(data, "changed")["diagnosis_success"] is True


def test_all_four_specialists_and_terminal_completion_are_required():
    data = report_data("verified_regression", completed=False)
    assert live.assessment(data, "regression")["execution_success"] is False
    data = report_data("verified_regression")
    data["usage"] = data["usage"][:-1]
    assert live.assessment(data, "regression")["execution_success"] is False
    data = report_data("verified_regression")
    del data["investigation"]["state"]["stage_outputs"]["verification"]
    assert live.assessment(data, "regression")["execution_success"] is False


def test_known_and_unknown_token_totals_remain_distinct():
    data = report_data()
    for row in data["usage"]:
        row.update(input_tokens=17, output_tokens=8)
    result = live.assessment(data, "regression")
    assert (result["total_input_tokens"], result["total_output_tokens"]) == (68, 32)
    data["usage"][0]["input_tokens"] = None
    result = live.assessment(data, "regression")
    assert (
        result["known_input_token_sum"] == 51 and result["total_input_tokens"] is None
    )


def test_case_expectations_do_not_enter_agent_requests():
    for name, request in live.CASES.items():
        assert "expected_evaluation_outcome" not in request.model_dump()
        assert "verified_regression" not in request.complaint
        assert "oracle" not in request.complaint.casefold()
        assert request == deepcopy(live.CASES[name])


def test_environment_configuration_is_restored(monkeypatch):
    monkeypatch.setenv("MODEL_PROVIDER", "original")
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    with live.environment({"MODEL_PROVIDER": "gemini", "GEMINI_MODEL": "test"}):
        assert live.os.environ["MODEL_PROVIDER"] == "gemini"
    assert live.os.environ["MODEL_PROVIDER"] == "original"
    assert "GEMINI_MODEL" not in live.os.environ


@pytest.mark.parametrize("extra_args", [[], ["--probe-only"]])
def test_missing_key_creates_no_database_or_model_calls(
    monkeypatch, tmp_path, capsys, extra_args
):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv(
        "DATABASE_URL", "postgresql://never-connect@production.invalid/db"
    )
    monkeypatch.setattr(live, "ARTIFACT_ROOT", tmp_path / "results")

    def forbidden(*args, **kwargs):
        raise AssertionError("No resource or provider may start without credentials")

    monkeypatch.setattr(live, "docker", forbidden)
    monkeypatch.setattr(live, "get_model_adapter", forbidden)
    assert (
        live.main(["--provider", "gemini", "--model", "gemini-2.5-flash", *extra_args])
        == 2
    )
    assert not (tmp_path / "results").exists()
    assert "No calls made" in capsys.readouterr().err


def test_sdk_failure_preserves_safe_diagnostic_fields(monkeypatch):
    value = "private-evaluation-key-do-not-log"
    monkeypatch.setenv("GEMINI_API_KEY", value)
    underlying = RuntimeError("Invalid credential " + value)
    underlying.status_code = 403
    outer = RuntimeError("Selected provider call failed")
    outer.__context__ = underlying
    result = live.safe_error(outer)
    assert result["http_status"] == 403
    assert result["underlying_type"] == "RuntimeError"
    assert value not in json.dumps(result)
    assert "[REDACTED]" in result["detail"]


def test_artifact_writer_rejects_credentials_and_private_fields(tmp_path):
    with pytest.raises(ValueError):
        live.write_json(tmp_path, "unsafe", {"api_key": "never-save"})
    assert not (tmp_path / "unsafe.json").exists()
    live.write_json(tmp_path, "safe", {"execution_success": False})
    assert json.loads((tmp_path / "safe.json").read_text()) == {
        "execution_success": False
    }
    assert not (tmp_path / "safe.json.tmp").exists()


@pytest.mark.anyio
async def test_probe_only_never_starts_graph_investigations(monkeypatch, tmp_path):
    # Mode-routing test only: this stub is not a live-provider compatibility test.
    monkeypatch.setattr(live, "get_model_adapter", object)
    monkeypatch.setattr(live, "local_postgres", lambda report: nullcontext("unused"))
    monkeypatch.setattr(live, "local_checkout", lambda report: nullcontext("unused"))
    monkeypatch.setattr(live, "migrate", lambda database: None)
    probe = AsyncMock(return_value={"passed": True})
    run_case = AsyncMock(side_effect=AssertionError("No investigation may start"))
    monkeypatch.setattr(live, "proposal_probe", probe)
    monkeypatch.setattr(live, "run_case", run_case)
    report = {"cases": {}}
    args = SimpleNamespace(infrastructure_only=False, probe_only=True, case="all")
    await live.evaluate(args, report, tmp_path)
    assert probe.await_count == 1
    run_case.assert_not_awaited()
    assert report["cases"] == {}
    assert "investigations_not_run" in report["live_model_evaluation"]
