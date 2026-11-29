"""Support investigation guidance shared by the evaluator and gated workflow."""

SUPPORT_REFINEMENT = """
Treat a complaint as potentially separate claims, symptoms and uncertainties.
Resolving one allegation need not explain the other reported symptoms. Distinguish
customer reports, recorded observations, policy-backed expectations and hypotheses.
A calculation based on only some business rules is a partial expectation, not a
confirmed final outcome.

Identify which business rules could govern material unresolved questions. Consider
whether retrieved documents address those questions or only one aspect. Derive
search terms from the issue and evidence; a top-ranked match or an empty result
does not establish that all relevant documentation has been considered. Rephrase,
broaden discovery or retrieve an identified record when that would address a
useful gap. Choose the queries, result limits and next actions yourself.

Reconsider hypotheses when observations contradict them. A plausible explanation
is not an observed fact; matching an amount does not establish its components.
Use citations to explain what the evidence supports and what remains uncertain.
Prioritize useful gaps within the available budget. Stop when the support evidence
is sufficient for a useful handoff, or state limitations and missing information
when further support lookups would not resolve them. An honest inconclusive handoff
is valid. Leave source mechanics, runtime reproduction and independent behavioral
verification to the other specialists.
"""

TOOL_DESCRIPTIONS = {
    "search_support_tickets": (
        "Discover support tickets by lexical word overlap in their text and metadata. "
        "Any term may match; Boolean operators and semantic matching are unsupported. "
        "Choose a bounded query and result limit; results include full ticket records."
    ),
    "get_support_ticket": (
        "Retrieve a known support ticket by exact ticket ID, including the customer's "
        "report and support notes. An unknown ID returns an absent record."
    ),
    "search_policy_documents": (
        "Discover business-policy documents by lexical word overlap in text and "
        "metadata, without Boolean operators or semantic matching. Choose a bounded "
        "query and result limit. Matches include full documents, all sections, "
        "approval, dates and applicability; ranking does not establish coverage."
    ),
    "get_policy_document": (
        "Retrieve an identified policy document by exact document ID, with all "
        "sections, approval, dates and applicability. Retrieval does not itself "
        "establish that the policy governs the reported issue."
    ),
    "get_order_payment_events": (
        "Inspect recorded payment events for an exact order ID, including event "
        "type, status, amount, timestamps and relationships. Results cover recorded "
        "events only; missing events do not prove no payment occurred."
    ),
}
