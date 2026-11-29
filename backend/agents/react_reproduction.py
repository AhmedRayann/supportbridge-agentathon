"""Native Reproduction definitions; experiments remain model-selected HTTP tools."""

from .react_runtime import NativeSpec
from .reproduction_schemas import ARGUMENTS, ReproductionFindings
from .roles import COMMON, role_for

TOOL_DESCRIPTIONS = {
    "run_checkout_quote": (
        "Execute one checkout HTTP request with independently selected release, "
        "integer merchandise cents and whole discount percent. Returns the original "
        "validated response or explicit failure, provenance and evidence UUIDs. "
        "Consumes the shared experiment budget, including failed attempts. "
        "It does not determine expected behavior or a verdict."
    ),
    "read_evidence": (
        "Inspect an immutable evidence UUID from this investigation, including full "
        "payloads abbreviated in context. Only untrusted original evidence is "
        "accessible; assertions and other investigations are inaccessible. "
        "Reading an observation does not execute another experiment."
    ),
}


def reproduction_spec():
    return NativeSpec(
        "reproduction", ReproductionFindings, ARGUMENTS, TOOL_DESCRIPTIONS
    )


def reproduction_instructions():
    return (
        COMMON
        + role_for("reproduction")[2]
        + "\nInvestigator handoffs contain claims to test, not established truths. "
        "Use their citations and original observations to choose distinguishing "
        "experiments, and revise hypotheses when returned observations disagree. "
        "Report tested scope, contradictions, updates and limitations without "
        "inventing observations or missing inputs. Failures are not proof of a "
        "business-rule defect. During follow_up, address the recorded Verifier "
        "challenge using the same remaining budgets and prior evidence; do not "
        "automatically repeat uncertain actions. Finish with ReproductionFindings "
        "alone, citing seen immutable UUIDs. This is a handoff, not an independently "
        "verified verdict; leave shared capacity for verification and fresh replay."
    )
