"""Response-shape diagnostics with fixtures, not additional live Gemini attempts."""

import json
from dataclasses import replace
from unittest.mock import AsyncMock

import pytest
from google.genai import types
from langchain_core.messages import AIMessage
from pydantic import ValidationError

from backend.agents.contracts import SupportDecision
from backend.evaluation.live import ObservedAdapter, proposal_probe
from backend.providers.model_factory import (
    ModelAdapter,
    ModelResponseFailure,
    ProviderSettings,
)
from backend.storage.safety import canonical_json
from backend.tests import test_storage_postgres as postgres_fixtures
from backend.tests.test_model_provider import adapter_with_response

pg_store = postgres_fixtures.store


@pytest.mark.anyio
@pytest.mark.postgresql
async def test_probe_preserves_observed_failure_usage_in_postgres(pg_store, tmp_path):
    pg_store.settings = replace(pg_store.settings, model_limit=20)
    response = AIMessage(
        content="",
        response_metadata={"finish_reason": "MALFORMED_FUNCTION_CALL"},
        usage_metadata={"input_tokens": 1105, "output_tokens": 0, "total_tokens": 1105},
    )
    adapter = adapter_with_response("native", response)
    with pytest.raises(ModelResponseFailure):
        await proposal_probe(pg_store, adapter, tmp_path)
    data = json.loads((tmp_path / "probe_evidence.json").read_text())
    assert data["investigation"]["model_call_count"] == 1
    assert data["investigation"]["model_call_limit"] == 20
    assert data["investigation"]["experiment_count"] == 0
    assert len(data["usage"]) == 1
    usage = data["usage"][0]
    assert usage["outcome"] == "failed"
    assert (usage["input_tokens"], usage["output_tokens"]) == (1105, 0)


def call(name="SupportDecision", args=None):
    return {"name": name, "args": {} if args is None else args, "id": "fixture_call"}


@pytest.mark.anyio
@pytest.mark.parametrize("provider", ["gemini", "litellm"])
@pytest.mark.parametrize(
    "reason", ["STOP", "MALFORMED_FUNCTION_CALL", "MAX_TOKENS", "SAFETY"]
)
async def test_absent_native_call_has_explicit_failure_and_observed_metrics(
    provider, reason
):
    response = AIMessage(
        content="",
        response_metadata={"finish_reason": reason},
        usage_metadata={"input_tokens": 1105, "output_tokens": 0, "total_tokens": 1105},
    )
    adapter = adapter_with_response("native", response, provider)
    with pytest.raises(ModelResponseFailure) as caught:
        await adapter.propose(SupportDecision, "Rules", {})
    failure = caught.value
    assert failure.code == "missing_native_function_call"
    assert failure.provider_response_received is True
    assert (failure.input_tokens, failure.output_tokens) == (1105, 0)
    assert failure.diagnostics["finish_reason"] == reason
    assert failure.diagnostics["tool_call_count"] == 0
    assert failure.diagnostics["invalid_tool_call_count"] == 0
    assert failure.diagnostics["content_empty"] is True
    assert failure.diagnostics["reasoning_tokens"] is None
    adapter.client.ainvoke.assert_awaited_once()


@pytest.mark.anyio
@pytest.mark.parametrize("provider", ["gemini", "litellm"])
async def test_invalid_calls_are_distinct_and_raw_args_errors_are_not_saved(provider):
    response = AIMessage(
        content="",
        invalid_tool_calls=[
            {
                "name": "SupportDecision",
                "args": "PRIVATE_BAD_ARGUMENTS",
                "error": "PRIVATE_PARSE_ERROR",
                "id": "bad_fixture",
            }
        ],
    )
    with pytest.raises(ModelResponseFailure) as caught:
        await adapter_with_response("native", response, provider).propose(
            SupportDecision, "Rules", {}
        )
    assert caught.value.code == "invalid_native_function_call"
    data = caught.value.diagnostics
    assert data["invalid_tool_call_count"] == 1
    assert data["invalid_tool_call_types"] == ["invalid_tool_call"]
    assert data["invalid_tool_call_names"] == ["SupportDecision"]
    assert "PRIVATE" not in json.dumps(data)


@pytest.mark.anyio
@pytest.mark.parametrize(
    "calls,code",
    [
        ([call("OtherDecision")], "unexpected_native_function_name"),
        ([call(), call()], "multiple_native_function_calls"),
    ],
)
async def test_extraction_failure_causes_remain_distinct(calls, code):
    response = AIMessage(content="", tool_calls=calls)
    with pytest.raises(ModelResponseFailure) as caught:
        await adapter_with_response("native", response).propose(
            SupportDecision, "Rules", {}
        )
    assert caught.value.code == code
    assert caught.value.diagnostics["tool_call_count"] == len(calls)


@pytest.mark.anyio
async def test_native_text_does_not_automatically_fall_back_to_json():
    response = AIMessage(content='{"public_update":"No native call"}')
    with pytest.raises(ModelResponseFailure) as caught:
        await adapter_with_response("native", response).propose(
            SupportDecision, "Rules", {}
        )
    assert caught.value.code == "missing_native_function_call"
    assert caught.value.diagnostics["content_empty"] is False


@pytest.mark.anyio
async def test_actual_empty_function_arguments_still_reach_strict_validation():
    response = AIMessage(content="", tool_calls=[call()])
    reply = await adapter_with_response("native", response).propose(
        SupportDecision, "Rules", {}
    )
    assert (
        reply.proposal == {}
    )  # An actual empty argument object, not a fabricated sentinel.
    assert reply.diagnostics["tool_call_count"] == 1
    with pytest.raises(ValidationError):
        SupportDecision.model_validate_json(json.dumps(reply.proposal))


@pytest.mark.anyio
async def test_metadata_excludes_private_content_and_preserves_reasoning_counts():
    response = AIMessage(
        content="PRIVATE_GENERATED_TEXT",
        response_metadata={
            "finish_reason": "MALFORMED_FUNCTION_CALL",
            "finish_message": "PRIVATE_MALFORMED_CODE",
            "prompt_feedback": {
                "block_reason": "SAFETY",
                "block_reason_message": "PRIVATE_PROMPT",
                "safety_ratings": [
                    {
                        "category": "HARM_CATEGORY_HARASSMENT",
                        "probability": "LOW",
                        "blocked": False,
                        "private_detail": "PRIVATE_SAFETY_DETAIL",
                    }
                ],
            },
        },
        usage_metadata={
            "input_tokens": 10,
            "output_tokens": 9,
            "total_tokens": 19,
            "output_token_details": {"reasoning": 8},
        },
        additional_kwargs={"reasoning_content": "PRIVATE_THOUGHTS"},
    )
    with pytest.raises(ModelResponseFailure) as caught:
        await adapter_with_response("native", response).propose(
            SupportDecision, "Rules", {}
        )
    data = caught.value.diagnostics
    assert data["reasoning_tokens"] == 8
    assert data["prompt_feedback"]["block_reason"] == "SAFETY"
    assert data["prompt_feedback"]["safety_ratings"][0]["probability"] == "LOW"
    assert "PRIVATE" not in canonical_json(data)


@pytest.mark.anyio
async def test_diagnostics_bound_names_and_redact_credential_shaped_identifiers(
    monkeypatch,
):
    value = "confidential-evaluation-key-value"
    monkeypatch.setenv("GEMINI_API_KEY", value)
    response = AIMessage(
        content="X" * 20000,
        tool_calls=[call(value) for _ in range(30)],
        response_metadata={"prompt_feedback": {"safety_ratings": [{}] * 100}},
    )
    with pytest.raises(ModelResponseFailure) as caught:
        await adapter_with_response("native", response).propose(
            SupportDecision, "Rules", {}
        )
    data = caught.value.diagnostics
    assert data["tool_call_count"] == 30
    assert len(data["tool_call_names"]) == 8 and data["tool_calls_truncated"]
    assert data["tool_call_names"] == [None] * 8
    assert len(data["prompt_feedback"]["safety_ratings"]) == 16
    assert value not in canonical_json(data, maximum=8192)


@pytest.mark.anyio
async def test_evaluation_saves_unusable_response_without_running_pydantic(tmp_path):
    response = AIMessage(
        content="",
        response_metadata={"finish_reason": "MALFORMED_FUNCTION_CALL"},
        usage_metadata={"input_tokens": 1105, "output_tokens": 0, "total_tokens": 1105},
    )
    adapter = adapter_with_response("native", response)
    observed = ObservedAdapter(adapter, tmp_path, "probe")
    context = {
        "stage": "support",
        "evidence": [],
        "handoffs": {},
        "previous_public_updates": {},
        "tools": {},
        "remaining_model_calls": 20,
        "remaining_experiments": 8,
    }
    with pytest.raises(ModelResponseFailure):
        await observed.propose(SupportDecision, "Rules", context)
    data = json.loads((tmp_path / "probe_model_calls.json").read_text())[0]
    assert data["outcome"] == "returned_unusable" and data["provider_response_received"]
    assert data["proposal_extraction_error"] == "missing_native_function_call"
    assert data["pydantic_validation_attempted"] is False
    assert "proposal" not in data and "validation_failure" not in data
    assert data["input_tokens"] == 1105 and data["output_tokens"] == 0


@pytest.mark.anyio
async def test_gemini_empty_candidate_preserves_finish_reason_and_required_mode(
    monkeypatch,
):
    adapter = ModelAdapter(
        ProviderSettings("gemini", "gemini-2.5-flash", "offline-only")
    )
    response = types.GenerateContentResponse(
        candidates=[
            types.Candidate(
                content=types.Content(role="model", parts=[]),
                finish_reason="MALFORMED_FUNCTION_CALL",
            )
        ],
        usage_metadata=types.GenerateContentResponseUsageMetadata(
            prompt_token_count=1105, candidates_token_count=0
        ),
        model_version="gemini-2.5-flash",
    )
    generate = AsyncMock(return_value=response)
    monkeypatch.setattr(
        adapter.client.async_client.models, "generate_content", generate
    )
    with pytest.raises(ModelResponseFailure) as caught:
        await adapter.propose(SupportDecision, "Rules", {})
    assert caught.value.diagnostics["finish_reason"] == "MALFORMED_FUNCTION_CALL"
    config = generate.call_args.kwargs["config"]
    assert config.tool_config.function_calling_config.mode == "ANY"
    assert config.tool_config.function_calling_config.allowed_function_names == [
        "SupportDecision"
    ]
    assert len(config.tools[0].function_declarations) == 1
    assert (
        config.tools[0].function_declarations[0].parameters_json_schema
        == SupportDecision.model_json_schema()
    )
