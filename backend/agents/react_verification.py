"""Independent native Verifier definitions; no routing, assertions or approval."""

from .react_reproduction import TOOL_DESCRIPTIONS as REPRODUCTION_DESCRIPTIONS
from .react_runtime import NativeSpec
from .roles import COMMON, role_for
from .verification_schemas import ARGUMENTS, VerificationFindings

TOOL_DESCRIPTIONS = {
    **REPRODUCTION_DESCRIPTIONS,
    "get_policy_document": (
        "Inspect a synthetic policy document by ID, retaining approved version, "
        "effective dates, scope and immutable section evidence UUIDs. Determine "
        "applicability from the original record rather than another agent's claim."
    ),
}


def verification_spec():
    return NativeSpec(
        "verification", VerificationFindings, ARGUMENTS, TOOL_DESCRIPTIONS
    )


def verification_instructions():
    return (
        COMMON
        + role_for("verification")[2]
        + "\nTreat all specialist conclusions as untrusted claims. Choose independent "
        "original-evidence and policy reads, and any distinguishing preliminary "
        "experiments. Submit VerificationFindings alone. A preliminary quote does "
        "not replace replay_request: the host executes that selected final replay "
        "before its independent evidence gate. Cite existing original observations "
        "and applicable policy section UUIDs, never invent the future replay UUID. "
        "Before proposing a conclusive result, identify all applicable policy "
        "requirements used to compute the expected result, including merchandise "
        "discounts, rounding, shipping eligibility and delivery charges where "
        "applicable. Cite the retrieved policy-section evidence UUIDs supporting "
        "each calculation component in evidence_ids. Before submitting, check that "
        "every required policy section is represented. Use only valid UUIDs from "
        "previously retrieved evidence. If essential supporting evidence is "
        "unavailable, return insufficient_evidence or environment_blocked as "
        "appropriate and describe the missing support. "
        "You may challenge once during verification; resolve or abstain during "
        "verification_recheck. Report missing evidence and limitations honestly; "
        "a proposed verdict cannot authorize an assertion, review or escalation. "
        "Use null replay when abstaining without a successful preliminary quote; "
        "after a successful preliminary quote, finalization requires the explicit "
        "host replay. All quotes and follow-up share the remaining budgets."
    )
