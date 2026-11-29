"""Bounded native model/finalization error metadata, never provider contents."""

import asyncio

from langchain.agents.structured_output import MultipleStructuredOutputsError
from pydantic import ValidationError

if __package__ == "agents":
    from storage.safety import canonical_json
else:
    from ..storage.safety import canonical_json
from .react_schemas import SupportFindings

ERROR_TYPES = frozenset(
    {
        "missing",
        "extra_forbidden",
        "string_type",
        "string_too_short",
        "string_too_long",
        "string_pattern_mismatch",
        "list_type",
        "too_long",
        "too_short",
        "uuid_parsing",
        "is_instance_of",
        "int_type",
        "greater_than_equal",
        "value_error",
    }
)


def provider_error_diagnostics(error, *, handler_returned, timeout_expired):
    """Classify known exceptions only; never inspect messages/bodies/headers."""
    import httpx
    from google.genai.errors import APIError as GoogleAPIError
    from langchain_core import exceptions as core
    from langchain_google_genai.chat_models import ChatGoogleGenerativeAIError
    from openai import APIConnectionError, APIStatusError, APITimeoutError

    chain, visited, current = [], set(), error
    for _ in range(6):
        if current is None or id(current) in visited:
            break
        visited.add(id(current))
        chain.append(current)
        current = current.__cause__ or (
            current.__context__ if not current.__suppress_context__ else None
        )
    status = None
    for item in chain:
        candidate = None
        if isinstance(item, GoogleAPIError):
            candidate = item.code
        elif isinstance(item, APIStatusError):
            candidate = item.status_code
        elif isinstance(item, httpx.HTTPStatusError):
            candidate = item.response.status_code
        if type(candidate) is int and 100 <= candidate <= 599:
            status = candidate
            break

    def has(*types):
        return any(isinstance(item, types) for item in chain)

    if timeout_expired:
        classification = "invocation_timeout"
    elif isinstance(error, asyncio.CancelledError):
        classification = "cancelled"
    elif handler_returned:
        classification = "framework_response_processing"
    elif has(core.ContextOverflowError):
        classification = "context_overflow"
    elif status is not None:
        classification = {
            400: "invalid_request",
            401: "authentication",
            403: "permission",
            404: "model_not_found",
            413: "request_too_large",
            429: "rate_limit",
        }.get(status, "server_error" if status >= 500 else "api_error")
    elif has(
        TimeoutError, httpx.TimeoutException, APITimeoutError, core.ModelTimeoutError
    ):
        classification = "transport_timeout"
    elif has(httpx.TransportError, APIConnectionError, core.ModelConnectionError):
        classification = "connection_error"
    elif has(ValidationError):
        classification = "validation_error"
    elif has(
        ChatGoogleGenerativeAIError, GoogleAPIError, APIStatusError, core.ModelError
    ):
        classification = "sdk_or_model_error"
    elif has(TypeError, ValueError, KeyError, OverflowError):
        classification = "local_processing_error"
    else:
        classification = "unclassified_error"
    if type(error) in (
        ValueError,
        TypeError,
        KeyError,
        OverflowError,
        RuntimeError,
        StopIteration,
        TimeoutError,
        asyncio.CancelledError,
        ValidationError,
    ):
        exception_type = type(error).__name__
    elif isinstance(error, GoogleAPIError):
        exception_type = "GoogleAPIError"
    elif isinstance(error, ChatGoogleGenerativeAIError):
        exception_type = "GoogleIntegrationError"
    elif isinstance(error, (APIStatusError, APIConnectionError)):
        exception_type = "OpenAIAPIError"
    elif isinstance(error, httpx.HTTPError):
        exception_type = "HTTPXError"
    elif isinstance(error, core.ModelError):
        exception_type = "LangChainModelError"
    else:
        exception_type = "$unrecognized"
    origin = "framework_response_extraction" if handler_returned else "model_handler"
    for item in chain:
        frame = item.__traceback__
        for _ in range(48):
            if frame is None:
                break
            if (
                frame.tb_frame.f_globals.get("__name__")
                == "langchain_google_genai.chat_models"
            ):
                phase = {
                    "_prepare_request": "sdk_request_preparation",
                    "_response_to_result": "sdk_response_processing",
                }.get(frame.tb_frame.f_code.co_name)
                if phase:
                    origin = phase
            frame = frame.tb_next
    result = {
        "stage": "native_model_handler",
        "origin": origin,
        "classification": classification,
        "exception_type": exception_type,
        "reported_http_status": status,
        "handler_returned": handler_returned,
        "invocation_timeout_expired": timeout_expired,
        "provider_delivery": "unknown",
    }
    canonical_json(result, maximum=1024)
    return result


def finalization_diagnostics(error, schema=SupportFindings):
    """Follow the installed framework's bounded source/cause chain, without str()."""
    result = {
        "stage": "framework_structured_output",
        "failure_class": "multiple_structured_outputs"
        if isinstance(error, MultipleStructuredOutputsError)
        else "structured_output_processing_error",
        "validation_error_count": None,
        "validation_schema": None,
        "errors": [],
    }
    current, visited = error, set()
    for _ in range(6):
        if current is None or id(current) in visited:
            break
        visited.add(id(current))
        if isinstance(current, ValidationError):
            result["failure_class"] = "pydantic_validation"
            result["validation_schema"] = (
                current.title
                if current.title
                in (
                    schema.__name__,
                    "SupportAssessment",
                    "RepositoryAssessment",
                    "ReproductionAssessment",
                    "VerificationAssessment",
                    "ToolMessage",
                )
                else "$unrecognized"
            )
            result["validation_error_count"] = current.error_count()
            errors = current.errors(
                include_input=False, include_context=False, include_url=False
            )
            for item in errors[:8]:
                location = item.get("loc", ())
                field = (
                    location[0]
                    if location
                    and location[0]
                    in {
                        *schema.model_fields,
                        "tool_call_id",
                        "content",
                        "name",
                    }
                    else "$unrecognized"
                )
                result["errors"].append(
                    {
                        "field": field,
                        "indices": [
                            i
                            for i in location[1:4]
                            if type(i) is int and 0 <= i <= 10000
                        ],
                        "type": item["type"]
                        if item["type"] in ERROR_TYPES
                        else "validation_error",
                    }
                )
            break
        current = getattr(current, "source", None) or current.__cause__
    canonical_json(result, maximum=4096)
    return result
