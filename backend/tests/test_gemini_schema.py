"""Actual installed request/response conversion, with controlled SDK responses."""

import json
from unittest.mock import AsyncMock

import pytest
from google.genai import types
from langchain_core.messages import HumanMessage
from langchain_google_genai.chat_models import _parse_response_candidate
from pydantic import ValidationError

from backend.agents.contracts import (
    RepositoryDecision,
    ReproductionDecision,
    SupportDecision,
    VerificationDecision,
)
from backend.providers.model_factory import ModelAdapter, ProviderSettings
from backend.tests.test_model_provider import adapter_with_response


def proposal(arguments=None):
    return {
        "public_update": "Retrieve recorded payment evidence.",
        "actions": [
            {
                "tool": "get_order_payment_events",
                "arguments": {"order_id": "ORD-4101"}
                if arguments is None
                else arguments,
                "purpose": "Inspect the recorded events for this order.",
            }
        ],
    }


def candidate(payload):
    return types.Candidate(
        content=types.Content(
            role="model",
            parts=[
                types.Part.from_function_call(name="SupportDecision", args=payload),
            ],
        ),
        finish_reason="STOP",
    )


@pytest.mark.parametrize(
    "schema",
    [
        SupportDecision,
        RepositoryDecision,
        ReproductionDecision,
        VerificationDecision,
    ],
)
def test_gemini_prepared_request_preserves_exact_internal_schema(schema, caplog):
    adapter = ModelAdapter(
        ProviderSettings("gemini", "gemini-2.5-flash", "offline-only")
    )
    binding = adapter._native_model(schema)
    # Inspect the actual request builder used by ainvoke, without any API call.
    request = adapter.client._prepare_request(
        [HumanMessage("Inspect evidence")], **binding.kwargs
    )
    declaration = request["config"].tools[0].function_declarations[0]
    assert declaration.name == schema.__name__
    assert declaration.parameters is None
    assert declaration.parameters_json_schema == schema.model_json_schema()
    args = declaration.parameters_json_schema["$defs"]["Action"]["properties"][
        "arguments"
    ]
    assert args["type"] == "object"
    assert args["additionalProperties"] == {
        "anyOf": [{"type": "string"}, {"type": "integer"}]
    }
    assert (
        declaration.parameters_json_schema["$defs"]["Action"]["additionalProperties"]
        is False
    )
    assert request["config"].tool_config.function_calling_config.mode == "ANY"
    assert "additionalProperties' is not supported" not in caplog.text


def test_installed_response_parser_preserves_nested_type_without_double_encoding():
    original = proposal('{"order_id": "ORD-4101"}')
    message = _parse_response_candidate(candidate(original))
    # This legacy outer string is normal LangChain function-call compatibility.
    assert isinstance(message.additional_kwargs["function_call"]["arguments"], str)
    # Parsed .tool_calls args are already a dict; the nested value stays a string.
    assert message.tool_calls[0]["args"] == original
    with pytest.raises(ValidationError):
        SupportDecision.model_validate_json(json.dumps(message.tool_calls[0]["args"]))
    corrected = _parse_response_candidate(candidate(proposal()))
    assert isinstance(corrected.tool_calls[0]["args"]["actions"][0]["arguments"], dict)
    SupportDecision.model_validate_json(json.dumps(corrected.tool_calls[0]["args"]))


@pytest.mark.anyio
async def test_real_gemini_langchain_path_with_controlled_sdk_response(monkeypatch):
    adapter = ModelAdapter(
        ProviderSettings("gemini", "gemini-2.5-flash", "offline-only")
    )
    response = types.GenerateContentResponse(
        candidates=[candidate(proposal())],
        usage_metadata=types.GenerateContentResponseUsageMetadata(
            prompt_token_count=1102,
            candidates_token_count=154,
            total_token_count=1256,
        ),
    )
    generate = AsyncMock(return_value=response)
    monkeypatch.setattr(
        adapter.client.async_client.models, "generate_content", generate
    )
    reply = await adapter.propose(SupportDecision, "Inspect recorded evidence", {})
    decision = SupportDecision.model_validate_json(json.dumps(reply.proposal))
    assert decision.actions[0].arguments == {"order_id": "ORD-4101"}
    assert (reply.input_tokens, reply.output_tokens) == (1102, 154)
    assert generate.await_count == 1
    declaration = generate.call_args.kwargs["config"].tools[0].function_declarations[0]
    assert declaration.parameters_json_schema == SupportDecision.model_json_schema()


@pytest.mark.anyio
@pytest.mark.parametrize("provider", ["gemini", "litellm"])
@pytest.mark.parametrize(
    "arguments",
    [
        '{"order_id": "ORD-4101"}',
        "malformed JSON",
        ["ORD-4101"],
        {"subtotal_cents": 1.5},
        {"subtotal_cents": True},
        {"nested": {"order_id": "ORD-4101"}},
    ],
)
async def test_provider_responses_cannot_bypass_strict_internal_contract(
    provider, arguments
):
    original = proposal(arguments)
    message = _parse_response_candidate(candidate(original))
    adapter = adapter_with_response("native", message, provider)
    reply = await adapter.propose(SupportDecision, "Inspect evidence", {})
    assert reply.proposal == original  # No generic recursive JSON decoding/coercion.
    with pytest.raises(ValidationError):
        SupportDecision.model_validate_json(json.dumps(reply.proposal))
    assert adapter.client.ainvoke.await_count == 1


@pytest.mark.anyio
@pytest.mark.parametrize("provider", ["gemini", "litellm"])
async def test_json_looking_user_strings_are_preserved(provider):
    original = proposal({"query": '{"order_id": "ORD-4101"}'})
    adapter = adapter_with_response(
        "native", _parse_response_candidate(candidate(original)), provider
    )
    reply = await adapter.propose(SupportDecision, "Inspect evidence", {})
    decision = SupportDecision.model_validate_json(json.dumps(reply.proposal))
    assert decision.actions[0].arguments["query"] == '{"order_id": "ORD-4101"}'
