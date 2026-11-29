"""Controlled failure classification; no paid provider calls or recorded-run replay."""

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest
from google.genai import types
from google.genai.errors import ClientError, ServerError
from langchain_core.messages import BaseMessage, HumanMessage, ToolMessage
from openai import APIStatusError

from backend.agents import react_runtime as runtime
from backend.agents.diagnostics import provider_error_diagnostics
from backend.graph import workflow
from backend.providers.model_factory import ModelAdapter, ProviderSettings
from backend.storage.safety import canonical_json
from backend.tests import test_react_reproduction as repro
from backend.tests.test_react_support import (
    ControlledChat,
    adapter,
    calls,
    observations,
)

pg_store = repro.pg_store
local_store = repro.local_store
api = repro.api
quote_http = repro.quote_http

PRIVATE = "PRIVATE_RESPONSE_AND_CREDENTIAL_SENTINEL"


def error(kind):
    response = httpx.Response(
        413, request=httpx.Request("POST", "https://provider.invalid")
    )
    return {
        "google400": lambda: ClientError(400, {"error": {"message": PRIVATE}}),
        "google429": lambda: ClientError(429, {"error": {"message": PRIVATE}}),
        "google503": lambda: ServerError(503, {"error": {"message": PRIVATE}}),
        "openai413": lambda: APIStatusError(
            PRIVATE, response=response, body={"secret": PRIVATE}
        ),
        "httpx_timeout": lambda: httpx.ReadTimeout(PRIVATE),
        "httpx_connection": lambda: httpx.ConnectError(PRIVATE),
        "value": lambda: ValueError(PRIVATE),
        "type": lambda: TypeError(PRIVATE),
        "cancel": lambda: asyncio.CancelledError(PRIVATE),
        "unknown": lambda: RuntimeError(PRIVATE),
    }[kind]()


@pytest.mark.parametrize(
    "kind,classification,status",
    [
        ("google400", "invalid_request", 400),
        ("google429", "rate_limit", 429),
        ("google503", "server_error", 503),
        ("openai413", "request_too_large", 413),
        ("httpx_timeout", "transport_timeout", None),
        ("httpx_connection", "connection_error", None),
        ("value", "local_processing_error", None),
        ("type", "local_processing_error", None),
        ("cancel", "cancelled", None),
        ("unknown", "unclassified_error", None),
    ],
)
def test_known_error_types_are_classified_without_private_content(
    kind, classification, status
):
    result = provider_error_diagnostics(
        error(kind), handler_returned=False, timeout_expired=False
    )
    assert result["classification"] == classification
    assert result["reported_http_status"] == status
    assert result["provider_delivery"] == "unknown"
    assert PRIVATE not in canonical_json(result, maximum=1024)


def test_wrapped_sdk_error_keeps_numeric_status_without_rendering_exception():
    outer = ValueError(PRIVATE)
    outer.__cause__ = error("google400")
    result = provider_error_diagnostics(
        outer, handler_returned=False, timeout_expired=False
    )
    assert (
        result["reported_http_status"] == 400
        and result["classification"] == "invalid_request"
    )
    assert result["exception_type"] == "ValueError"
    outer.__cause__ = outer
    assert (
        len(
            canonical_json(
                provider_error_diagnostics(
                    outer, handler_returned=False, timeout_expired=False
                )
            )
        )
        < 1024
    )


@pytest.mark.parametrize(
    "returned,expired,classification",
    [
        (True, False, "framework_response_processing"),
        (False, True, "invocation_timeout"),
    ],
)
def test_handler_return_and_our_timeout_are_not_called_provider_rejections(
    returned, expired, classification
):
    result = provider_error_diagnostics(
        TimeoutError(PRIVATE), handler_returned=returned, timeout_expired=expired
    )
    assert (
        result["classification"] == classification
        and result["reported_http_status"] is None
    )


def test_unknown_exception_name_and_str_are_never_serialized():
    class UntrustedExceptionName(Exception):
        def __str__(self):
            pytest.fail("Diagnostic must never render an exception")

    result = provider_error_diagnostics(
        UntrustedExceptionName(), handler_returned=False, timeout_expired=False
    )
    assert result["exception_type"] == "$unrecognized"
    assert "UntrustedExceptionName" not in json.dumps(result)


def test_actual_sdk_preparation_error_has_safe_origin_without_claiming_delivery():
    selected = ModelAdapter(
        ProviderSettings("gemini", "gemini-2.5-flash", "offline-only")
    )
    try:
        selected.client._prepare_request(
            [BaseMessage(content=PRIVATE, type="unsupported")]
        )
    except ValueError as error:
        result = provider_error_diagnostics(
            error, handler_returned=False, timeout_expired=False
        )
    else:
        pytest.fail("SDK must reject an unsupported message class")
    assert result["origin"] == "sdk_request_preparation"
    assert result["provider_delivery"] == "unknown"
    assert PRIVATE not in canonical_json(result)


class RecordingStore:
    def __init__(self):
        self.reservations, self.usage = [], []

    def reserve(self, *args, **kwargs):
        self.reservations.append(True)
        return SimpleNamespace(ordinal=8, id="controlled")

    def record_usage(self, *args, **kwargs):
        self.usage.append(kwargs)


def boundary(store):
    return runtime.ReActBoundary(
        store,
        None,
        None,
        "failure_unit_001",
        ProviderSettings("gemini", "offline", "offline-only"),
        15,
        lambda _: None,
        spec=repro.reproduction_spec(),
    )


@pytest.mark.anyio
async def test_empty_framework_response_remains_unknown_without_retry():
    store = RecordingStore()
    guard = boundary(store)

    async def respond(request):
        return SimpleNamespace(result=[])

    with pytest.raises(runtime.RuntimeFailure, match="provider_failed_or_interrupted"):
        await guard.awrap_model_call(
            SimpleNamespace(messages=[HumanMessage("inspect")]), respond
        )
    assert len(store.reservations) == len(store.usage) == 1
    assert store.usage[0]["outcome"] == "unknown"
    assert guard.calls[-1]["provider_error"]["handler_returned"] is True
    assert (
        guard.calls[-1]["provider_error"]["classification"]
        == "framework_response_processing"
    )


@pytest.mark.anyio
async def test_local_message_bound_still_precedes_reservation_and_handler():
    store = RecordingStore()

    async def forbidden(request):
        pytest.fail("Oversized context must not invoke model handler")

    with pytest.raises(runtime.RuntimeFailure, match="model_context_exceeds_bound"):
        await boundary(store).awrap_model_call(
            SimpleNamespace(messages=[HumanMessage("x" * 180001)]), forbidden
        )
    assert not store.reservations and not store.usage


@pytest.mark.anyio
async def test_short_controlled_timer_marks_our_deadline_and_consumes_attempt(
    monkeypatch,
):
    store = RecordingStore()
    guard = boundary(store)
    monkeypatch.setattr(
        runtime,
        "asyncio",
        SimpleNamespace(
            timeout=lambda seconds: asyncio.timeout(0.01 if seconds == 48 else seconds),
            CancelledError=asyncio.CancelledError,
        ),
    )

    async def blocked(request):
        await asyncio.sleep(10)

    with pytest.raises(runtime.RuntimeFailure, match="provider_failed_or_interrupted"):
        await guard.awrap_model_call(
            SimpleNamespace(messages=[HumanMessage("inspect")]), blocked
        )
    assert guard.calls[-1]["provider_error"]["invocation_timeout_expired"] is True
    assert store.usage[0]["outcome"] == "unknown" and len(store.reservations) == 1


@pytest.mark.anyio
@pytest.mark.postgresql
@pytest.mark.parametrize("fault", ["google400", "prepare", "openai413", "cancel"])
async def test_second_invocation_after_two_real_quotes_stays_consumed_and_fail_closed(
    api, quote_http, monkeypatch, fault
):
    inv, owner = await repro.prepared(api)
    audit, sdk_requests = [], []
    original_run = workflow.run_specialist
    original_prepare = None
    ready = asyncio.Event()

    async def observed(*args, **kwargs):
        return await original_run(
            *args,
            **kwargs,
            audit=lambda records: audit.append(json.loads(json.dumps(records))),
        )

    monkeypatch.setattr(workflow, "run_specialist", observed)

    def experiments(messages):
        if not observations(messages):
            return calls(
                *[
                    (
                        "run_checkout_quote",
                        {
                            "release": release,
                            "subtotal_cents": 11000,
                            "discount_percent": 15,
                        },
                    )
                    for release in ("v1.0", "v1.1")
                ]
            )
        raise error("openai413")

    if fault in ("google400", "prepare"):
        selected = ModelAdapter(
            ProviderSettings("gemini", "gemini-2.5-flash", "offline-only")
        )
        original_prepare = selected.client._prepare_request

        def prepare(messages, **kwargs):
            if fault == "prepare" and any(isinstance(m, ToolMessage) for m in messages):
                raise ValueError(PRIVATE)
            return original_prepare(messages, **kwargs)

        monkeypatch.setattr(selected.client, "_prepare_request", prepare)

        async def generate_content(**kwargs):
            sdk_requests.append(kwargs)
            if len(sdk_requests) == 2:
                raise error("google400")
            result = types.GenerateContentResponse(
                candidates=[
                    types.Candidate(
                        content=types.Content(
                            role="model",
                            parts=[
                                types.Part.from_function_call(
                                    name="run_checkout_quote",
                                    args={
                                        "release": release,
                                        "subtotal_cents": 11000,
                                        "discount_percent": 15,
                                    },
                                )
                                for release in ("v1.0", "v1.1")
                            ],
                        ),
                        finish_reason="STOP",
                    )
                ]
            )
            result.candidates[0].content.parts[
                0
            ].thought_signature = b"opaque-signature-fixture"
            return result

        monkeypatch.setattr(
            selected.client.async_client.models, "generate_content", generate_content
        )
    elif fault == "cancel":

        class BlockingModel(ControlledChat):
            async def _agenerate(self, messages, **kwargs):
                if observations(messages):
                    ready.set()
                    await asyncio.sleep(60)
                return await super()._agenerate(messages, **kwargs)

        selected = adapter(BlockingModel(decide=experiments))
    else:
        selected = adapter(ControlledChat(decide=experiments), provider="litellm")
    api.selected[0] = selected
    task = asyncio.create_task(repro.step(api, inv))
    if fault == "cancel":
        await asyncio.wait_for(ready.wait(), 10)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    else:
        response = await task
        assert response.status_code == 503
    current = api.store.get_investigation(owner.id, inv["id"])
    evidence, tools = api.store.execution_snapshot(owner.id, inv["id"])
    assert current.model_call_count == 2 and current.experiment_count == 2
    assert set(current.state.stage_outputs) == {"support", "repository"}
    assert current.state.agent_steps["repro_step_001"] == "pending"
    assert len(quote_http) == 2
    assert sorted(
        e.payload["response"]["total_cents"]
        for e in evidence
        if e.category == "checkout_observation"
    ) == [9350, 10100]
    assert all(t.status == "succeeded" for t in tools)
    with api.store.database.transaction() as connection:
        rows = connection.execute(
            "SELECT outcome,input_tokens,output_tokens FROM sb_usage_reservations "
            "WHERE investigation_id=%s AND kind='model' ORDER BY ordinal",
            (current.id,),
        ).fetchall()
    assert rows[-1] == {
        "outcome": "unknown",
        "input_tokens": None,
        "output_tokens": None,
    }
    record = audit[-1][-1]
    expected = {
        "google400": "invalid_request",
        "prepare": "local_processing_error",
        "openai413": "request_too_large",
        "cancel": "cancelled",
    }[fault]
    assert record["provider_error"]["classification"] == expected
    assert record["input_metrics"]["tool_message_count"] == 2
    assert record["duration_seconds"] >= 0
    assert PRIVATE not in json.dumps(audit)
    assert (await repro.step(api, inv)).status_code == 409
    assert len(quote_http) == 2
    if fault == "google400":
        assert len(sdk_requests) == 2
        parts = [
            p
            for c in sdk_requests[-1]["contents"]
            for p in c.parts
            if p.function_response
        ]
        assert len(parts) == 2
        assert [
            p.function_response.response["result"]["request"]["release"] for p in parts
        ] == ["v1.0", "v1.1"]
        assert sorted(
            p.function_response.response["result"]["response"]["total_cents"]
            for p in parts
        ) == [9350, 10100]
        assert record["provider_error"]["reported_http_status"] == 400
        call_parts = [
            p for c in sdk_requests[-1]["contents"] for p in c.parts if p.function_call
        ]
        assert len(call_parts) == 2
        assert call_parts[0].thought_signature == b"opaque-signature-fixture"
        assert "signature" not in json.dumps(audit)
    elif fault == "prepare":
        assert len(sdk_requests) == 1
