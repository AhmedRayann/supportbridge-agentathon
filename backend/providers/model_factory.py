"""One explicit provider switch; no fallback, retries or raw response persistence."""

import asyncio
import json
import os
import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from langchain_core.messages import HumanMessage, SystemMessage
from langsmith import tracing_context

if __package__ == "providers":
    from storage.database import StorageConfigurationError
    from storage.safety import canonical_json
else:
    from ..storage.database import StorageConfigurationError
    from ..storage.safety import canonical_json


@dataclass(frozen=True)
class ProviderSettings:
    provider: str
    model: str
    key: str = field(repr=False)
    base_url: str | None = None
    action_mode: str = "native"

    @classmethod
    def from_env(cls):
        provider = os.getenv("MODEL_PROVIDER", "")
        prefix = {"gemini": "GEMINI", "litellm": "LITELLM"}.get(provider)
        if not prefix:
            raise StorageConfigurationError("Set MODEL_PROVIDER to gemini or litellm")
        model = os.getenv(f"{prefix}_MODEL", "")
        key = os.getenv(f"{prefix}_API_KEY", "")
        mode = os.getenv("MODEL_ACTION_MODE", "native")
        if (
            not re.fullmatch(r"[A-Za-z0-9_./:@-]{1,200}", model)
            or not key
            or any(c.isspace() for c in key)
            or mode not in ("native", "json")
        ):
            raise StorageConfigurationError(
                "Configure selected provider model, API key and MODEL_ACTION_MODE"
            )
        base = None
        if provider == "litellm":
            base = os.getenv("LITELLM_BASE_URL", "")
            parsed = urlsplit(base)
            if (
                parsed.scheme != "https"
                or not parsed.hostname
                or parsed.username
                or parsed.password
                or parsed.query
                or parsed.fragment
            ):
                raise StorageConfigurationError("Configure an HTTPS LITELLM_BASE_URL")
        return cls(provider, model, key, base, mode)


@dataclass(frozen=True)
class ModelReply:
    proposal: dict
    input_tokens: int | None
    output_tokens: int | None
    observed_model: str | None
    diagnostics: dict = field(default_factory=dict)


class ModelFailure(RuntimeError):
    """Sanitized provider failure; never forward an SDK exception."""


class ModelResponseFailure(ModelFailure):
    """A response arrived, but it did not contain the required proposal."""

    def __init__(self, code, diagnostics, input_tokens, output_tokens, observed_model):
        super().__init__(f"Provider response extraction failed: {code}")
        self.code, self.diagnostics = code, diagnostics
        self.input_tokens, self.output_tokens = input_tokens, output_tokens
        self.observed_model = observed_model
        self.provider_response_received = True


def _count(value):
    return value if type(value) is int and 0 <= value <= 2**63 - 1 else None


def _label(value):
    """Keep enum/function identifiers only, never free-text response metadata."""
    value = getattr(value, "value", value)
    if type(value) is int and 0 <= value <= 10000:
        return value
    if not isinstance(value, str) or not re.fullmatch(
        r"[A-Za-z_][A-Za-z0-9_.:-]{0,79}", value
    ):
        return None
    try:
        canonical_json({"label": value}, maximum=256)
    except ValueError:
        return None
    return value


def _diagnostics(response, schema, mode):
    """A fixed, bounded allowlist. No content, call arguments/errors or thoughts."""
    metadata = response.response_metadata or {}
    usage = response.usage_metadata or {}
    calls, invalid = response.tool_calls or [], response.invalid_tool_calls or []
    feedback = metadata.get("prompt_feedback")
    safe_feedback = None
    if isinstance(feedback, dict):
        ratings = feedback.get("safety_ratings")
        safe_feedback = {
            "block_reason": _label(feedback.get("block_reason")),
            "safety_rating_count": len(ratings) if isinstance(ratings, list) else None,
            "safety_ratings": [
                {
                    "category": _label(r.get("category")),
                    "probability": _label(r.get("probability")),
                    "blocked": r.get("blocked")
                    if type(r.get("blocked")) is bool
                    else None,
                }
                for r in (ratings[:16] if isinstance(ratings, list) else [])
                if isinstance(r, dict)
            ],
        }
    detail = usage.get("output_token_details")
    result = {
        "finish_reason": _label(metadata.get("finish_reason")),
        "normalized_finish_reason": _label(metadata.get("normalized_finish_reason")),
        "tool_call_count": len(calls),
        "tool_call_names": [
            _label(c.get("name")) for c in calls[:8] if isinstance(c, dict)
        ],
        "invalid_tool_call_count": len(invalid),
        "invalid_tool_call_names": [
            _label(c.get("name")) for c in invalid[:8] if isinstance(c, dict)
        ],
        "invalid_tool_call_types": [
            _label(c.get("type")) for c in invalid[:8] if isinstance(c, dict)
        ],
        "tool_calls_truncated": len(calls) > 8 or len(invalid) > 8,
        "content_empty": response.content is None
        or response.content == ""
        or response.content == [],
        "content_type": "text"
        if isinstance(response.content, str)
        else "blocks"
        if isinstance(response.content, list)
        else "other",
        "prompt_feedback": safe_feedback,
        "input_tokens": _count(usage.get("input_tokens")),
        "output_tokens": _count(usage.get("output_tokens")),
        "total_tokens": _count(usage.get("total_tokens")),
        "reasoning_tokens": _count(detail.get("reasoning"))
        if isinstance(detail, dict)
        else None,
        "configured_tool_choice": "any" if mode == "native" else None,
        "declared_function_name": schema.__name__ if mode == "native" else None,
    }
    canonical_json(result, maximum=8192)
    return result


class ModelAdapter:
    def __init__(self, settings: ProviderSettings):
        self.settings = settings
        common = dict(model=settings.model, max_retries=0, max_tokens=4096)
        if settings.provider == "gemini":
            from langchain_google_genai import ChatGoogleGenerativeAI

            self.client = ChatGoogleGenerativeAI(
                **common,
                api_key=settings.key,
                vertexai=False,
                timeout=45,
                include_thoughts=False,
            )
        else:
            from langchain_openai import ChatOpenAI

            client_type = ChatOpenAI
            if (
                settings.provider == "litellm"
                and settings.model == "claude-sonnet-5-5"
                and settings.action_mode == "native"
            ):
                from .litellm import AutomaticToolChoiceChatOpenAI

                client_type = AutomaticToolChoiceChatOpenAI
            self.client = client_type(
                **common,
                api_key=settings.key,
                base_url=settings.base_url,
                timeout=45,
                use_responses_api=False,
            )

    def _native_model(self, schema):
        if self.settings.provider == "gemini":
            from google.genai import types

            # bind_tools(Pydantic) uses the legacy Schema converter, which turns
            # nested dynamic maps into STRING. Preserve the actual JSON Schema
            # using the SDK's supported FunctionDeclaration field instead.
            declaration = types.FunctionDeclaration(
                name=schema.__name__, parameters_json_schema=schema.model_json_schema()
            )
            return self.client.bind(
                tools=[types.Tool(function_declarations=[declaration])],
                tool_choice="any",
            )
        return self.client.bind_tools([schema], tool_choice="any")

    async def propose(self, schema, instructions: str, context: dict) -> ModelReply:
        mode = self.settings.action_mode
        if mode == "json":
            instructions += (
                "\nReturn ONLY a JSON action proposal conforming to this schema:\n"
                + json.dumps(schema.model_json_schema())
            )
        messages = [SystemMessage(instructions), HumanMessage(json.dumps(context))]
        try:
            client = self._native_model(schema) if mode == "native" else self.client
            # No hosted tracing or provider-native tools; raw thoughts never escape.
            with tracing_context(enabled=False):
                async with asyncio.timeout(48):
                    response = await client.ainvoke(messages, config={"callbacks": []})
            diagnostics = _diagnostics(response, schema, mode)
            extraction_error = None
            proposal = None
            if mode == "native":
                if response.invalid_tool_calls:
                    extraction_error = "invalid_native_function_call"
                elif not response.tool_calls:
                    extraction_error = "missing_native_function_call"
                elif len(response.tool_calls) != 1:
                    extraction_error = "multiple_native_function_calls"
                elif response.tool_calls[0].get("name") != schema.__name__:
                    extraction_error = "unexpected_native_function_name"
                elif not isinstance(response.tool_calls[0].get("args"), dict):
                    extraction_error = "native_function_arguments_not_object"
                else:
                    proposal = response.tool_calls[0]["args"]
            else:
                try:
                    content = response.content
                    if isinstance(content, list):
                        content = "".join(
                            b.get("text", "")
                            for b in content
                            if isinstance(b, dict)
                            and b.get("type") == "text"
                            and not b.get("thought")
                        )
                    proposal = json.loads(content)
                    if not isinstance(proposal, dict):
                        extraction_error = "json_proposal_not_object"
                except (ValueError, TypeError):
                    extraction_error = "invalid_json_response"
            usage = response.usage_metadata or {}

            def tokens(name):
                value = usage.get(name)
                return value if type(value) is int and value >= 0 else None

            observed = response.response_metadata.get("model_name")
            if not isinstance(observed, str) or not re.fullmatch(
                r"[A-Za-z0-9_./:@-]{1,200}", observed
            ):
                observed = None
            if extraction_error:
                raise ModelResponseFailure(
                    extraction_error,
                    diagnostics,
                    tokens("input_tokens"),
                    tokens("output_tokens"),
                    observed,
                )
            return ModelReply(
                proposal,
                tokens("input_tokens"),
                tokens("output_tokens"),
                observed,
                diagnostics,
            )
        except ModelResponseFailure:
            raise
        except Exception:
            raise ModelFailure("Selected provider call or response failed") from None


def get_model_adapter():
    settings = ProviderSettings.from_env()
    try:
        return ModelAdapter(settings)
    except Exception:
        raise StorageConfigurationError(
            "Selected provider client configuration failed"
        ) from None
