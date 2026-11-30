# SupportBridge

**[Live website](https://supportbridge-agentathon.vercel.app/)** |
[Walkthrough](docs/DEMO_WALKTHROUGH.md)

SupportBridge helps commerce support and engineering teams turn customer
complaints that lack reproducible technical evidence into actionable engineering
investigations. Four specialized AI agents examine the complaint, business
policies and source changes, run real HTTP checkout experiments, and verify their
findings. A separate deterministic Python layer validates the evidence before a
human can approve an internal engineering handoff.

## Demo scenario

The demo combines packaged synthetic support tickets, business policies and
order/payment events with a checkout sandbox and pinned versioned source read
from GitHub. Ticket `TKT-1001` reports a high total after SAVE15 and a possible
duplicate payment.
Agent conclusions are not prewritten: they retrieve records, compare source and
choose real HTTP checkout experiments. No real customer data or payments are used.

For a $110 cart with 15% off, the correct quote is **$93.50 with free shipping**:
approved policy uses the original subtotal and a $100 shipping threshold. We
deliberately introduced a regression in **v1.1**, which checks the discounted
subtotal, adds $7.50 shipping and returns **$101.00**; v1.0 returns $93.50. The ledger
shows one authorization and one linked capture; the alleged duplicate bank charge
remains unverified.

## Four-agent workflow

The deterministic LangGraph coordinator passes structured findings and evidence
between specialists. Reproduction builds on both investigator handoffs; the LLM
Verifier independently challenges the evidence and recommends a finding. Python
host verification applies deterministic rules before human review. Models choose
tools and arguments; the coordinator controls routing and permissions.

| Agent | Responsibility | Available business tools |
| --- | --- | --- |
| Support Investigator | Retrieves the complaint, separates customer claims, checks discount/shipping policies and payment records, and identifies expectations and missing evidence. | `search_support_tickets`, `get_support_ticket`, `search_policy_documents`, `get_policy_document`, `get_order_payment_events` |
| Repository Investigator | Examines pinned release history and source differences; identifies changes that could explain the complaint and a suspected file/line, without claiming proven causation. | `list_checkout_releases`, `get_checkout_source`, `get_checkout_history`, `compare_checkout_sources` |
| Reproduction Agent | Builds on both investigator findings to choose HTTP tests, compare affected and baseline releases, record actual responses and refine hypotheses. | `run_checkout_quote`, `read_evidence` |
| Evidence Verifier | Independently reviews evidence and policies, challenges conclusions, selects a fresh checkout replay and recommends a finding with remaining uncertainties. | `read_evidence`, `get_policy_document`, `run_checkout_quote` |

## Architecture and stack

```mermaid
flowchart TD
    C["Customer complaint"] --> O["LangGraph coordinator"]
    O --> S["Support<br/>Investigator"]
    O --> G["Repository<br/>Investigator"]
    S --> R["Reproduction Agent"]
    G --> R
    R --> V["Evidence Verifier"]
    V --> H["Python host checks"]
    H --> A["Human approval<br/>Saved internal case"]
```

Arrows show structured handoffs coordinated by LangGraph; agents do not directly
invoke each other. The host executes the Verifier's selected final replay and
validates its result independently of the LLM's recommendation. Approval saves an
internal engineering case.

Next.js, React, TypeScript and Tailwind provide the workspace; Python, FastAPI and
Pydantic implement the API. LangChain `create_agent` implements ReAct; a shared
factory supports Gemini and LiteLLM (Sonnet 5.5 for hosted acceptance). Neon
PostgreSQL persists sessions, evidence, activity, budgets and reviews. Vercel
Services hosts the application. The custom engine remains a compatible fallback.

## Use the website

1. Open the live website and use the example complaint associated with `TKT-1001`.
2. Select **Create investigation**, then repeatedly select **Advance one step**
   when eligible, waiting for each response and inspecting progress between steps.
3. Explore agent activity, cited policies and payment records, pinned source
   comparisons, checkout observations and the independent host outcome.
4. Review an eligible verified draft and explicitly approve or reject it. Approval
   saves one internal case; it does not create a GitHub or Jira issue.

AI execution is controlled by the server-side `AI_RUNS_ENABLED` flag and valid
hosted authorization. Default allowances are **15 model reservations and eight
checkout attempts**. Session ownership, per-session quotas and global limits
apply; private investigations cannot be shared between anonymous sessions.
Refreshing reads persisted state without making model calls.

## Hosted acceptance and limits

The participant confirmed a hosted production run with all four ReAct specialists,
**nine model calls and four checkout experiments**, an accepted fresh replay and
an independently host-verified regression. Human approval saved one internal case.
Source locations remain suspected causes; one accepted run does not establish
general model reliability. The MVP does not modify code, create external issues or
support arbitrary client repositories.
