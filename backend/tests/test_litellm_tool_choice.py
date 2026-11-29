"""Actual factory/framework/SDK serialization with offline native responses only."""

import json
from contextlib import asynccontextmanager
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from google.genai import types
from langchain.agents import create_agent
from langchain.agents.structured_output import ToolStrategy
from langchain_core.messages import HumanMessage
from langchain_openai import ChatOpenAI
from langsmith import tracing_context

from backend.agents.react_repository import repository_spec
from backend.agents.react_reproduction import reproduction_spec
from backend.agents.react_runtime import ReActBoundary, RuntimeFailure
from backend.agents.react_support import support_instructions, support_spec
from backend.agents.react_verification import verification_spec
from backend.providers.litellm import AutomaticToolChoiceChatOpenAI
from backend.providers.model_factory import ModelAdapter, ProviderSettings

SONNET = "claude-sonnet-5-5"


def findings(**updates):
    return {
        "summary": "Available evidence is insufficient for a conclusion.",
        "symptom": "A customer reports a checkout difference.",
        "evidence_ids": [],
        "policy_evidence_ids": [],
        "hypotheses": [],
        "limitations": ["No original records were inspected in this fixture."],
        "missing_information": [],
        **updates,
    }


def native_call(name="SupportFindings", arguments=None, call_id="offline_call"):
    return {
        "id": call_id,
        "type": "function",
        "function": {
            "name": name,
            "arguments": json.dumps(findings() if arguments is None else arguments),
        },
    }


def completion(calls=None):
    return {
        "id": "offline_completion",
        "object": "chat.completion",
        "created": 0,
        "model": SONNET,
        "choices": [
            {
                "index": 0,
                "finish_reason": "tool_calls" if calls else "stop",
                "message": {
                    "role": "assistant",
                    "content": None if calls else "Plain text cannot be a handoff.",
                    "tool_calls": calls,
                },
            }
        ],
        "usage": {"prompt_tokens": 30, "completion_tokens": 12, "total_tokens": 42},
    }


@asynccontextmanager
async def offline_adapter(reply, *, model=SONNET):
    adapter = ModelAdapter(
        ProviderSettings(
            "litellm", model, "offline-placeholder", "https://gateway.invalid/v1"
        )
    )
    requests = []

    async def respond(request):
        assert (
            request.url.host == "gateway.invalid"
            and request.url.path == "/v1/chat/completions"
        )
        requests.append(json.loads(request.content))
        return httpx.Response(200, json=reply)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as transport:
        original = adapter.client.root_async_client
        sdk = original.with_options(http_client=transport, max_retries=0)
        adapter.client.root_async_client = sdk
        adapter.client.async_client = sdk.chat.completions
        await original.close()
        try:
            with tracing_context(enabled=False):
                yield adapter, requests
        finally:
            adapter.client.root_client.close()


class AccountingStore:
    """Controlled accounting fixture; real SQL coverage remains in existing tests."""

    def __init__(self, limit=10):
        self.limit, self.reservations, self.usage, self.events = limit, [], [], []

    def reserve(self, *args, **kwargs):
        if len(self.reservations) >= self.limit:
            return None
        self.reservations.append(kwargs)
        return SimpleNamespace(ordinal=len(self.reservations), id=uuid4())

    def record_usage(self, *args, **kwargs):
        self.usage.append(kwargs)

    def append_event(self, *args):
        self.events.append(args)


def graph(adapter, store):
    native = support_spec()
    boundary = ReActBoundary(
        store,
        None,
        None,
        "offline_binding_001",
        adapter.settings,
        15,
        lambda _: None,
        spec=native,
    )
    agent = create_agent(
        adapter.client,
        boundary.build_tools(),
        system_prompt=support_instructions(),
        middleware=[boundary],
        response_format=ToolStrategy(native.findings, handle_errors=False),
    )
    return agent, boundary


async def invoke(agent):
    return await agent.ainvoke(
        {"messages": [HumanMessage("Inspect the available evidence.")]},
        config={"callbacks": []},
    )


@pytest.mark.anyio
async def test_actual_six_tool_request_uses_auto_without_changing_schemas():
    bodies = []
    for model in (SONNET, "unrelated-configured-alias"):
        store = AccountingStore()
        async with offline_adapter(completion([native_call()]), model=model) as (
            adapter,
            requests,
        ):
            agent, _ = graph(adapter, store)
            output = await invoke(agent)
            assert isinstance(output["structured_response"], support_spec().findings)
            assert (
                output["structured_response"].internal().summary
                == findings()["summary"]
            )
            assert adapter.client.max_retries == 0
        assert len(requests) == len(store.reservations) == len(store.usage) == 1
        assert store.usage[0]["outcome"] == "succeeded"
        assert store.usage[0]["input_tokens"] == 30
        bodies.append(requests[0])
    automatic, original = bodies
    assert automatic["tool_choice"] == "auto" and original["tool_choice"] == "required"
    assert automatic["tools"] == original["tools"]
    assert len(automatic["tools"]) == 6
    assert {tool["function"]["name"] for tool in automatic["tools"]} == {
        *support_spec().arguments,
        "SupportFindings",
    }
    assert {
        k: v for k, v in automatic.items() if k not in ("model", "tool_choice")
    } == {k: v for k, v in original.items() if k not in ("model", "tool_choice")}
    assert automatic["max_completion_tokens"] == 4096
    assert "response_format" not in automatic


@pytest.mark.parametrize(
    "model,mode,expected",
    [
        (SONNET, "native", AutomaticToolChoiceChatOpenAI),
        (SONNET, "json", ChatOpenAI),
        ("Claude-sonnet-5-5", "native", ChatOpenAI),
        ("tenant/claude-sonnet-5-5", "native", ChatOpenAI),
        ("claude-sonnet-5-5-other", "native", ChatOpenAI),
    ],
)
def test_compatibility_selection_is_exact_and_native_only(model, mode, expected):
    adapter = ModelAdapter(
        ProviderSettings(
            "litellm", model, "offline-placeholder", "https://gateway.invalid/v1", mode
        )
    )
    assert type(adapter.client) is expected
    assert adapter.client.model_name == model and adapter.client.max_retries == 0
    adapter.client.root_client.close()


@pytest.mark.parametrize(
    "choice,expected",
    [
        ("any", "auto"),
        ("required", "auto"),
        ("auto", "auto"),
        ("none", "none"),
        (None, None),
    ],
)
def test_only_generic_forced_choices_are_translated(choice, expected):
    adapter = ModelAdapter(
        ProviderSettings(
            "litellm", SONNET, "offline-placeholder", "https://gateway.invalid/v1"
        )
    )
    tool = {
        "type": "function",
        "function": {
            "name": "lookup",
            "parameters": {"type": "object", "properties": {}},
        },
    }
    bound = adapter.client.bind_tools([tool], tool_choice=choice)
    assert bound.kwargs.get("tool_choice") == expected
    assert bound.kwargs["tools"][0]["function"]["name"] == "lookup"
    adapter.client.root_client.close()


@pytest.mark.anyio
@pytest.mark.parametrize(
    "kind",
    [
        "text_only",
        "absent",
        "incomplete",
        "invalid_uuid",
        "too_long",
        "unauthorized",
        "invalid_batch",
    ],
)
async def test_automatic_selection_cannot_bypass_handoff_or_batch_guards(kind):
    if kind in ("text_only", "absent"):
        reply = completion()
        if kind == "absent":
            reply["choices"][0]["message"]["content"] = None
    elif kind == "unauthorized":
        reply = completion([native_call("shell", {"command": "write source"})])
    elif kind == "invalid_batch":
        reply = completion(
            [
                native_call("get_support_ticket", {"ticket_id": "TKT-1001"}),
                native_call(
                    "get_support_ticket",
                    {"ticket_id": "TKT-1001", "lease": "untrusted"},
                    "second_call",
                ),
            ]
        )
    else:
        payload = (
            {"summary": "Incomplete"}
            if kind == "incomplete"
            else findings(
                **(
                    {"evidence_ids": ["not-a-uuid"]}
                    if kind == "invalid_uuid"
                    else {"summary": "x" * 2401}
                )
            )
        )
        reply = completion([native_call(arguments=payload)])
    store = AccountingStore()
    async with offline_adapter(reply) as (adapter, requests):
        agent, boundary = graph(adapter, store)
        with pytest.raises(RuntimeFailure):
            await invoke(agent)
    assert len(requests) == len(store.reservations) == len(store.usage) == 1
    assert requests[0]["tool_choice"] == "auto"
    assert not boundary.admitted and not store.events


@pytest.mark.anyio
async def test_budget_exhaustion_stops_before_transport_even_with_auto():
    store = AccountingStore(limit=0)
    async with offline_adapter(completion([native_call()])) as (adapter, requests):
        agent, _ = graph(adapter, store)
        with pytest.raises(RuntimeFailure, match="model_budget_exhausted"):
            await invoke(agent)
    assert requests == store.reservations == store.usage == []


@pytest.mark.anyio
async def test_valid_native_findings_still_reject_unseen_citations():
    store = AccountingStore()
    async with offline_adapter(
        completion([native_call(arguments=findings(evidence_ids=[str(uuid4())]))])
    ) as (adapter, requests):
        agent, boundary = graph(adapter, store)
        output = await invoke(agent)
        with pytest.raises(RuntimeFailure, match="findings_cite_unseen_evidence"):
            await boundary.validate_findings(output["structured_response"].internal())
    assert len(requests) == len(store.reservations) == 1


@pytest.mark.anyio
async def test_gemini_keeps_any_and_native_support_findings(monkeypatch):
    adapter = ModelAdapter(
        ProviderSettings("gemini", "gemini-2.5-flash", "offline-placeholder")
    )
    assert not isinstance(adapter.client, AutomaticToolChoiceChatOpenAI)
    configurations = []

    async def generate_content(**kwargs):
        configurations.append(kwargs["config"])
        return types.GenerateContentResponse(
            candidates=[
                types.Candidate(
                    content=types.Content(
                        role="model",
                        parts=[
                            types.Part.from_function_call(
                                name="SupportFindings", args=findings()
                            )
                        ],
                    ),
                    finish_reason="STOP",
                )
            ],
            usage_metadata=types.GenerateContentResponseUsageMetadata(
                prompt_token_count=30, candidates_token_count=12, total_token_count=42
            ),
        )

    monkeypatch.setattr(
        adapter.client.async_client.models, "generate_content", generate_content
    )
    store = AccountingStore()
    agent, _ = graph(adapter, store)
    with tracing_context(enabled=False):
        output = await invoke(agent)
    assert output["structured_response"].internal().summary == findings()["summary"]
    assert len(configurations) == len(store.reservations) == 1
    configuration = configurations[0]
    assert configuration.tool_config.function_calling_config.mode == "ANY"
    assert {d.name for d in configuration.tools[0].function_declarations} == {
        *support_spec().arguments,
        "SupportFindings",
    }


@pytest.mark.anyio
@pytest.mark.parametrize(
    "specialist", [repository_spec, reproduction_spec, verification_spec]
)
async def test_other_specialist_declarations_are_identical_to_standard_client(
    specialist,
):
    native = specialist()
    bodies = []
    for model in (SONNET, "unrelated-configured-alias"):
        async with offline_adapter(
            completion([native_call(native.findings.__name__, {})]), model=model
        ) as (adapter, requests):
            store = AccountingStore()
            boundary = ReActBoundary(
                store,
                None,
                None,
                "offline_declarations_001",
                adapter.settings,
                15,
                lambda _: None,
                spec=native,
            )
            agent = create_agent(
                adapter.client,
                boundary.build_tools(),
                middleware=[boundary],
                response_format=ToolStrategy(native.findings, handle_errors=False),
            )
            # Incomplete fixtures intentionally fail host validation; the test
            # captures each complete native request without executing tools.
            with pytest.raises(RuntimeFailure):
                await invoke(agent)
        assert len(requests) == len(store.reservations) == 1
        bodies.append(requests[0])
    automatic, original = bodies
    assert automatic["tool_choice"] == "auto" and original["tool_choice"] == "required"
    assert automatic["tools"] == original["tools"]
    assert {t["function"]["name"] for t in automatic["tools"]} == {
        *native.arguments,
        native.findings.__name__,
    }
