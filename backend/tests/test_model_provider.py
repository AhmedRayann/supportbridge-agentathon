"""Offline adapter/configuration tests; no fake live-provider success claim."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from langchain_core.messages import AIMessage

from backend.agents.contracts import SupportDecision
from backend.providers.model_factory import (
    ModelAdapter,
    ModelFailure,
    ModelResponseFailure,
    ProviderSettings,
    get_model_adapter,
)
from backend.storage.database import StorageConfigurationError

VARIABLES = (
    "MODEL_PROVIDER",
    "GEMINI_API_KEY",
    "GEMINI_MODEL",
    "LITELLM_BASE_URL",
    "LITELLM_API_KEY",
    "LITELLM_MODEL",
    "MODEL_ACTION_MODE",
)


@pytest.fixture(autouse=True)
def clean_provider_env(monkeypatch):
    for name in VARIABLES:
        monkeypatch.delenv(name, raising=False)


@pytest.mark.parametrize("provider", ["gemini", "litellm"])
def test_only_selected_provider_configuration_is_needed(monkeypatch, provider):
    prefix = provider.upper()
    monkeypatch.setenv("MODEL_PROVIDER", provider)
    monkeypatch.setenv(prefix + "_MODEL", "test-model")
    monkeypatch.setenv(prefix + "_API_KEY", "test-private-key")
    if provider == "litellm":
        monkeypatch.setenv("LITELLM_BASE_URL", "https://gateway.example/v1")
    settings = ProviderSettings.from_env()
    assert settings.provider == provider and "test-private-key" not in repr(settings)
    # Construct genuine LangChain clients without sending a request.
    adapter = get_model_adapter()
    assert adapter.settings == settings
    assert adapter.client.max_retries == 0
    adapter._native_model(SupportDecision)


@pytest.mark.parametrize(
    "changes",
    [
        {},
        {"MODEL_PROVIDER": "unknown"},
        {"MODEL_PROVIDER": "litellm", "GEMINI_API_KEY": "available-gemini-key"},
        {"MODEL_PROVIDER": "gemini", "GEMINI_API_KEY": "private", "GEMINI_MODEL": " "},
        {
            "MODEL_PROVIDER": "gemini",
            "GEMINI_API_KEY": "private",
            "GEMINI_MODEL": "model",
            "MODEL_ACTION_MODE": "fallback",
        },
        {
            "MODEL_PROVIDER": "litellm",
            "LITELLM_API_KEY": "private",
            "LITELLM_MODEL": "model",
            "LITELLM_BASE_URL": "http://untrusted.example",
        },
    ],
)
def test_missing_or_invalid_configuration_never_falls_back(monkeypatch, changes):
    for name, value in changes.items():
        monkeypatch.setenv(name, value)
    with pytest.raises(StorageConfigurationError):
        get_model_adapter()


def adapter_with_response(mode, response, provider="gemini"):
    adapter = object.__new__(ModelAdapter)
    adapter.settings = ProviderSettings(
        provider, "configured-model", "private", action_mode=mode
    )
    client = MagicMock()
    client.ainvoke = AsyncMock(return_value=response)
    client.bind_tools.return_value = client
    client.bind.return_value = client
    adapter.client = client
    return adapter


@pytest.mark.anyio
@pytest.mark.parametrize("mode", ["native", "json"])
@pytest.mark.parametrize("provider", ["gemini", "litellm"])
async def test_native_and_explicit_json_modes_preserve_observed_usage(mode, provider):
    proposal = {
        "public_update": "Inspect a ticket",
        "actions": [
            {
                "tool": "get_support_ticket",
                "arguments": {"ticket_id": "TKT-1004"},
                "purpose": "Find missing details.",
            }
        ],
    }
    import json

    response = AIMessage(
        content=json.dumps(proposal) if mode == "json" else "",
        tool_calls=[]
        if mode == "json"
        else [
            {
                "name": "SupportDecision",
                "args": proposal,
                "id": "provider_call_1",
            }
        ],
        usage_metadata={"input_tokens": 57, "output_tokens": 19, "total_tokens": 76},
        response_metadata={"model_name": "observed-model"},
    )
    adapter = adapter_with_response(mode, response, provider)
    reply = await adapter.propose(SupportDecision, "Instructions", {"evidence": []})
    assert reply.proposal == proposal
    assert (reply.input_tokens, reply.output_tokens, reply.observed_model) == (
        57,
        19,
        "observed-model",
    )
    assert adapter.client.ainvoke.await_count == 1
    if mode == "native" and provider == "gemini":
        adapter.client.bind.assert_called_once()
        adapter.client.bind_tools.assert_not_called()
    elif mode == "native":
        adapter.client.bind_tools.assert_called_once_with(
            [SupportDecision], tool_choice="any"
        )
        adapter.client.bind.assert_not_called()


@pytest.mark.anyio
async def test_unknown_usage_stays_unknown_and_private_metadata_is_dropped():
    response = AIMessage(
        content="",
        tool_calls=[
            {
                "name": "SupportDecision",
                "args": {"public_update": "Inspect records"},
                "id": "call_1",
            }
        ],
        additional_kwargs={"reasoning_content": "PRIVATE REASONING"},
    )
    reply = await adapter_with_response("native", response).propose(
        SupportDecision, "Rules", {}
    )
    assert reply.input_tokens is reply.output_tokens is None
    assert "PRIVATE REASONING" not in repr(reply)


@pytest.mark.anyio
@pytest.mark.parametrize("mode", ["native", "json"])
async def test_malformed_output_retains_actual_tokens_without_fallback(mode):
    response = AIMessage(
        content="not valid JSON",
        usage_metadata={
            "input_tokens": 11,
            "output_tokens": 7,
            "total_tokens": 18,
        },
    )
    adapter = adapter_with_response(mode, response)
    with pytest.raises(ModelResponseFailure) as failure:
        await adapter.propose(SupportDecision, "Rules", {})
    assert failure.value.input_tokens == 11 and failure.value.output_tokens == 7
    assert failure.value.code == (
        "missing_native_function_call" if mode == "native" else "invalid_json_response"
    )
    assert adapter.client.ainvoke.await_count == 1


@pytest.mark.anyio
async def test_provider_exception_is_sanitized_without_retry():
    adapter = adapter_with_response("native", SimpleNamespace())
    adapter.client.ainvoke.side_effect = RuntimeError("private-key-and-network-details")
    with pytest.raises(ModelFailure) as error:
        await adapter.propose(SupportDecision, "Rules", {})
    assert "private-key" not in str(error.value)
    assert adapter.client.ainvoke.await_count == 1
