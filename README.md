# SupportBridge

**[Live website](https://supportbridge-agentathon.vercel.app/)** |
[Walkthrough](docs/DEMO_WALKTHROUGH.md)

SupportBridge investigates customer-reported checkout regressions for commerce
support and engineering teams. Four autonomous specialists combine support
context, pinned repository evidence and real HTTP experiments into a reproducible
engineering handoff. Independent host verification and human review help prevent
unsupported escalations.

SupportBridge uses a purpose-built synthetic checkout scenario. Support tickets,
business policies and order/payment records come from packaged data; versioned
checkout source code is read from GitHub. The scenario includes a deliberate
checkout regression, but agent findings are not prewritten: agents retrieve and
analyze evidence through real tools, execute HTTP checkout experiments and
independently verify the results. No real customer data or production payments are
involved.

## Four-agent workflow

A deterministic LangGraph coordinator manages stages and budgets, passing
structured, evidence-backed findings between agents. Reproduction builds on the
independent Support and Repository findings; the Evidence Verifier independently
checks and challenges the evidence and selects a fresh replay. Models choose their
own tools and arguments. Python controls permissions and the final verification
decision.

| Agent | Responsibility | Available business tools |
| --- | --- | --- |
| Support Investigator | Establish customer symptoms, payment context and applicable policies. | `search_support_tickets`, `get_support_ticket`, `search_policy_documents`, `get_policy_document`, `get_order_payment_events` |
| Repository Investigator | Inspect pinned releases and source; identify a suspected location or explain uncertainty. | `list_checkout_releases`, `get_checkout_source`, `get_checkout_history`, `compare_checkout_sources` |
| Reproduction Agent | Choose checkout experiments, compare observations and update hypotheses. | `run_checkout_quote`, `read_evidence` |
| Evidence Verifier | Independently inspect evidence and policies, challenge claims and select final replay inputs. | `read_evidence`, `get_policy_document`, `run_checkout_quote` |

Each role also submits a typed native handoff: `SupportFindings`,
`RepositoryFindings`, `ReproductionFindings` or `VerificationFindings`, respectively.
These structured submissions do not grant additional investigative permissions.

## Architecture and stack

```mermaid
flowchart TD
    C[Customer complaint] --> CO[FastAPI / LangGraph coordinator]
    CO -->|Structured findings and evidence| A["Four ReAct agents<br/>Support Investigator + Repository Investigator<br/>↓ Reproduction Agent<br/>↓ Evidence Verifier"]
    A -->|Verifier assessment and evidence| V[Independent host verification]
    V --> H[Human approval / engineering case]
```

Next.js, React, TypeScript and Tailwind provide the workspace. Python, FastAPI and
Pydantic validate the API; LangChain `create_agent` implements the specialists.
LiteLLM provides the Sonnet 5.5 model gateway. The specialist tools above retrieve
evidence and run checkout HTTP experiments. PostgreSQL persists sessions, state,
evidence, activity, reservations and reviews.
Vercel Services hosts the frontend and backend under one origin. Gemini is also
supported through the shared provider factory; the custom engine remains a
compatible fallback.

## Use the website

1. Open the live website and use the example complaint associated with `TKT-1001`.
2. Select **Create investigation**, then **Advance one step** to run each bounded
   specialist invocation. Inspect progress before advancing again.
3. Explore actual activity, cited evidence, pinned source comparisons and checkout
   observations. Refreshing reads persisted state without making model calls.
4. Review the host outcome and engineering summary. For an eligible verified
   draft, explicitly approve or reject it; approval saves one internal case.

AI execution is controlled by the server-side `AI_RUNS_ENABLED` flag. When enabled
with valid hosted authorization, visitors can initiate bounded investigations.
Session ownership, per-session quotas and global limits apply. Existing private
investigations are not shareable between anonymous sessions.

## Hosted acceptance and MVP limits

The participant confirmed a completed hosted production investigation using all
four ReAct specialists through LiteLLM Sonnet 5.5: **nine model calls and four
checkout experiments**, an independent host-verified regression with accepted
fresh replay, human approval and one saved internal engineering case.

Source causation remains suspected, and the duplicate-payment allegation was not
verified. The MVP does not process payments, modify code, create external issues or
support arbitrary client repositories. One accepted run does not establish general
model reliability.
