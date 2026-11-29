"""Offline prompt delivery and conservative structured handoff regression checks."""

import re
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from langchain.agents import create_agent
from langchain.agents.structured_output import ToolStrategy
from langchain_core.messages import HumanMessage, SystemMessage
from langsmith import tracing_context

from backend.agents.react_verification import verification_instructions
from backend.agents.verification_schemas import VerificationFindings
from backend.graph import workflow
from backend.tests.test_react_support import ControlledChat
from backend.tests.test_react_verification import finish


def assert_policy_coverage(instructions):
    for component in (
        "merchandise discounts",
        "rounding",
        "shipping eligibility",
        "delivery charges",
    ):
        assert component in instructions
    assert "each calculation component in evidence_ids" in instructions
    assert "every required policy section is represented" in instructions
    assert "valid UUIDs from previously retrieved evidence" in instructions
    assert "insufficient_evidence or environment_blocked" in instructions
    assert "describe the missing support" in instructions
    # Coverage guidance must not provide scenario answers or concrete citations.
    assert not re.search(r"\b(?:POL|TKT|ORD)-\d+\b|\bv\d+\.\d+\b", instructions)
    assert not re.search(
        r"\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b", instructions
    )


@pytest.mark.anyio
@pytest.mark.parametrize("stage", ["verification", "verification_recheck"])
async def test_coordinator_supplies_policy_coverage_to_both_verifier_stages(
    monkeypatch, stage
):
    class PromptCaptured(Exception):
        pass

    @asynccontextmanager
    async def owned_lease(*args):
        yield None

    async def capture(*args, **kwargs):
        assert kwargs["spec"].role == "verification"
        assert kwargs["instructions"] == verification_instructions()
        assert_policy_coverage(kwargs["instructions"])
        raise PromptCaptured()

    monkeypatch.setattr(workflow, "keep_lease", owned_lease)
    monkeypatch.setattr(workflow, "run_specialist", capture)
    with pytest.raises(PromptCaptured):
        await workflow.react_investigator_turn(
            None, None, SimpleNamespace(stage=stage), "prompt_test_001", None, None
        )


@pytest.mark.anyio
@pytest.mark.parametrize("behavior", ["insufficient_evidence", "environment_blocked"])
async def test_react_receives_guidance_and_keeps_uncertain_handoff_unmodified(behavior):
    instructions = verification_instructions()
    expected = finish(
        [],
        proposed_behavior=behavior,
        summary="Essential supporting policy evidence is unavailable.",
        evidence_ids=[],
        replay_request=None,
        limitations=["The complete expected calculation cannot be justified."],
    )

    def decide(messages):
        system = next(m for m in messages if isinstance(m, SystemMessage))
        assert system.content == instructions
        assert_policy_coverage(system.content)
        return expected

    model = ControlledChat(decide=decide)
    agent = create_agent(
        model,
        tools=[],
        system_prompt=instructions,
        response_format=ToolStrategy(VerificationFindings, handle_errors=False),
    )
    with tracing_context(enabled=False):
        output = await agent.ainvoke(
            {"messages": [HumanMessage("Check what the available evidence supports.")]},
            config={"callbacks": []},
        )
    assessment = output["structured_response"].internal()
    assert len(model.seen) == 1
    assert assessment.model_dump(mode="json") == expected.tool_calls[0]["args"]
    assert assessment.proposed_behavior == behavior
    assert assessment.evidence_ids == () and assessment.replay_request is None
