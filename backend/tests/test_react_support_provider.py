"""Installed framework/Google SDK serialization, never real provider requests."""

import json

import pytest
from google.genai import types
from langchain.agents import create_agent
from langchain.agents.structured_output import ToolStrategy
from langchain_core.messages import HumanMessage
from langsmith import tracing_context

from backend.experiments.react_support.agent import SupportBoundary
from backend.experiments.react_support.evaluate import parser
from backend.experiments.react_support.schemas import ARGUMENTS, SupportFindings
from backend.providers.model_factory import ModelAdapter, ProviderSettings
from backend.tests.test_react_support import finish


def tools():
    # Construct definitions only; execution would require an actual admitted lease.
    return SupportBoundary(
        None, None, None, "schema_only", None, 15, lambda _: None
    ).build_tools()


def test_actual_sdk_tool_schemas_have_fixed_typed_arguments():
    adapter = ModelAdapter(
        ProviderSettings("gemini", "gemini-2.5-flash", "offline-only")
    )
    binding = adapter.client.bind_tools(tools())
    prepared = adapter.client._prepare_request(
        [HumanMessage("inspect")], **binding.kwargs
    )
    declarations = prepared["config"].tools[0].function_declarations
    assert {d.name for d in declarations} == set(ARGUMENTS)
    for declaration in declarations:
        schema = declaration.parameters
        assert schema.type == types.Type.OBJECT
        assert set(schema.properties) == set(ARGUMENTS[declaration.name].model_fields)
        assert "arguments" not in schema.properties
        for name, prop in schema.properties.items():
            assert prop.type == (
                types.Type.INTEGER if name == "limit" else types.Type.STRING
            )
        if "limit" in schema.properties:
            original = ARGUMENTS[declaration.name].model_json_schema()["properties"][
                "limit"
            ]
            assert original["minimum"] == 1 and original["maximum"] == 10
            # The installed legacy converter preserves INTEGER but omits bounds.
            # The batch guard still enforces the original strict Pydantic schema.
            assert schema.properties["limit"].minimum is None
            assert schema.properties["limit"].maximum is None


@pytest.mark.anyio
async def test_real_create_agent_gemini_sdk_response_round_trip(monkeypatch):
    adapter = ModelAdapter(
        ProviderSettings("gemini", "gemini-2.5-flash", "offline-only")
    )
    replies, configs = 0, []
    definitions = tools()
    # No real tool dispatch in this schema/conversion fixture; database-backed
    # execution is tested separately. Use a final findings response from the SDK.
    final = finish([]).tool_calls[0]["args"]

    async def generate_content(**kwargs):
        nonlocal replies
        replies += 1
        configs.append(kwargs["config"])
        return types.GenerateContentResponse(
            candidates=[
                types.Candidate(
                    content=types.Content(
                        role="model",
                        parts=[
                            types.Part.from_function_call(
                                name="SupportFindings", args=final
                            )
                        ],
                    ),
                    finish_reason="STOP",
                )
            ],
            usage_metadata=types.GenerateContentResponseUsageMetadata(
                prompt_token_count=100, candidates_token_count=80, total_token_count=180
            ),
        )

    monkeypatch.setattr(
        adapter.client.async_client.models, "generate_content", generate_content
    )
    graph = create_agent(
        adapter.client,
        definitions,
        response_format=ToolStrategy(SupportFindings, handle_errors=False),
    )
    with tracing_context(enabled=False):
        output = await graph.ainvoke(
            {"messages": [HumanMessage("Inspect support evidence")]}
        )
    assert replies == 1
    assert isinstance(output["structured_response"], SupportFindings)
    assert output["structured_response"].internal().summary == final["summary"]
    declarations = configs[0].tools[0].function_declarations
    assert {d.name for d in declarations} == {*ARGUMENTS, "SupportFindings"}
    assert configs[0].tool_config.function_calling_config.mode == "ANY"
    final_schema = next(
        d for d in declarations if d.name == "SupportFindings"
    ).parameters
    assert final_schema.properties["evidence_ids"].type == types.Type.ARRAY
    assert final_schema.properties["evidence_ids"].items.type == types.Type.STRING
    assert not any(
        "Action" in json.dumps(d.model_dump(mode="json")) for d in declarations
    )


def test_live_runner_is_explicit_and_has_no_database_target_parameter():
    with pytest.raises(SystemExit):
        parser().parse_args([])
    args = parser().parse_args(["--live"])
    assert args.max_model_calls == 10 and args.max_tools == 15
    with pytest.raises(SystemExit):
        parser().parse_args(["--live", "--database-url", "postgresql://host/database"])
