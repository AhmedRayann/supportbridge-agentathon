# SupportBridge architecture

Four LangChain `create_agent` ReAct specialists investigate a customer-reported
checkout problem. A deterministic LangGraph coordinator controls routing and
lifecycle; Python owns authorization, budgets and acceptance. The compatible
custom specialist implementation remains available as a fallback.

```mermaid
flowchart TD
    UI[Next.js / React investigation workspace] --> API[FastAPI: owned sessions and steps]
    API --> C[Deterministic LangGraph coordinator]
    C --> S[Support Investigator]
    C --> R[Repository Investigator]
    S --> P[Reproduction Agent]
    R --> P
    P --> V[Evidence Verifier]
    V -->|At most one challenge| F[Reproduction follow-up and Verifier recheck]
    S & R & P & V <--> M[LiteLLM: Sonnet 5.5 native tools]
    S --> T[Synthetic support, payments and approved policies]
    R --> G[Read-only pinned GitHub checkout source and history]
    P & V --> HTTP[Allowlisted checkout sandbox HTTP API]
    HTTP --> REL[Independent v1.0 and v1.1 implementations]
    V & F --> H[Deterministic host verification and selected fresh replay]
    O[Independent host-only policy oracle] --> H
    H -->|Verified draft| A[Human approve or reject]
    A -->|Approved| E[Internal synthetic engineering case]
    API <--> DB[(Neon PostgreSQL: sessions, state, evidence, activity, leases, budgets, reviews)]
    E --> DB
```

## Agents and tool boundaries

| Specialist | Permitted business tools | Handoff |
| --- | --- | --- |
| Support Investigator | `search_support_tickets`, `get_support_ticket`, `search_policy_documents`, `get_policy_document`, `get_order_payment_events` | Customer context, applicable policies and uncertainty |
| Repository Investigator | `list_checkout_releases`, `get_checkout_source`, `get_checkout_history`, `compare_checkout_sources` | Pinned source evidence and suspected location, or explicit unknown |
| Reproduction Agent | `run_checkout_quote`, `read_evidence` | Actual HTTP observations, tested scope, contradictions and hypothesis updates |
| Evidence Verifier | `read_evidence`, `get_policy_document`, `run_checkout_quote` | Independent assessment, optional challenge and explicitly selected final replay |

Each model chooses its tools, arguments and follow-up actions from observed
results. This is not a fixed sequence of prompts or scripted experiments. All
native tool calls in a batch must pass host admission before any business tool
executes. Specialized typed findings convert to the same strict internal contracts
used by the custom engine; text-only output cannot complete a handoff.

The coordinator is not a fifth LLM. Support and Repository are independently
eligible; Reproduction waits for both. The Verifier may request one targeted
follow-up using the same Reproduction specialist and budget, followed by recheck.
Prior hypotheses and retrieved content remain untrusted claims to evaluate.

## Durable execution and browser integration

The Next.js workspace starts owned investigations, explicitly advances stages,
and reads persisted events, evidence and review state from FastAPI. It displays
tool arguments/results, source comparisons, HTTP observations, handoffs and host
findings. The engineering summary uses recorded structured findings, with the
original draft and JSON still expandable. Tool envelopes and structured evidence
retain separate UUIDs; neither is merged nor counted as an extra experiment.
Polling and refreshing never initiate model calls.

PostgreSQL is authoritative for sessions, state, immutable evidence/events, stage
leases, receipts, reservations and reviews. The coordinator alone owns each stage
lease, heartbeat and completion. Fences reject stale writers; transactional merges
protect independently running stages. There is no worker or checkpoint database.

One `/step` invokes one bounded specialist. ReAct can make multiple reserved
model/tool turns; custom execution retains one model turn. Shared defaults are
**fifteen model calls**, host-configurable up to **twenty**, and **eight checkout
attempts**, including failed attempts, follow-up and final replay. Reservations
are atomic and durable; models cannot alter their budgets.

A clean yield leaves an incomplete stage. Later requests reconstruct context from
owned durable evidence rather than stored native conversation messages. Unknown
or interrupted actions stay consumed and are not automatically replayed. There
are no hidden provider retries, output repairs or engine fallbacks. The application
bounds a step to 105 seconds with shorter internal deadlines and cleanup/replay
headroom. The owner confirmed a 300-second Vercel Fluid Compute maximum; that
setting is distinct from application timeouts.

## Independent verification and human approval

Evidence UUIDs are distinct from ticket, order and policy IDs. Citations must
belong to the same investigation and satisfy category, visibility and provenance
rules. GitHub tools expose only allowlisted checkout paths, scoped history and
pinned snapshots, never internal documents, tests or the oracle. Checkout tools
use one approved HTTP target, preserve original responses and execution identity,
and cannot process payments, browse arbitrary URLs or modify source.

The Verifier's proposed verdict is advisory. The host independently checks
approved, applicable policy citations; the original reported cart; comparable
release observations; integer-cent expectations; and the explicitly selected
fresh replay under the current lease fence. It checks result identity, not merely
whether any recent quote exists. The independent oracle imports no release
pricing logic and is inaccessible to model tools. Different totals alone do not
prove a regression. A source file/line remains a suspected cause, not proven
production causation.

Host outcomes distinguish `verified_regression`, `not_reproduced_in_tested_scope`,
`insufficient_evidence` and `environment_blocked`. A verified draft may reach
`awaiting_review`; an explicit owned human decision is idempotent. Approval saves
at most one internal synthetic case. There are no external issue writes,
automatic fixes or real payment integrations.

## Providers and hosted authorization

The shared provider factory selects Gemini or the organizer's LiteLLM gateway
from server environment configuration. Accepted Sonnet runs used the exact alias
`claude-sonnet-5-5`, native mode and narrow automatic tool-selection compatibility,
retaining all business/findings declarations and strict validation. The configured
base is an OpenAI-compatible API base, not a completed Chat Completions endpoint.
Credentials never enter frontend configuration, events or tool context.

Vercel Services routes Next.js and FastAPI under one origin. Neon provides
persistent PostgreSQL. Write origins and session ownership are enforced; cookies
are HTTP-only, SameSite Strict and Secure over HTTPS. An expired anonymous session
may bootstrap afresh but cannot inherit its previous investigations.

Repository defaults keep AI and hosted ReAct off and engines set to `custom`;
these defaults do not describe the live Vercel environment. The accepted hosted
production run used four ReAct specialists, explicit hosted authorization and
LiteLLM Sonnet 5.5. AI execution is controlled by the server-side
`AI_RUNS_ENABLED` flag. When enabled with valid hosted authorization, visitors can
initiate bounded investigations; session ownership, per-session quotas and global
limits apply. Current live flag values have not been independently verified for
this documentation update. Hosted native execution requires trusted opt-in,
approved production Vercel markers and canonical app/sandbox origins, exact
PostgreSQL hostname/database pins, the `public` schema and certificate-verified TLS (`sslmode=verify-full`,
`sslrootcert=system`, `channel_binding=require`). Connection target overrides are
denied. Packaged Certifi initializes `SSL_CERT_FILE` before connections when no
operator value exists. Engine mappings are captured for each investigation;
revoked authorization blocks native continuation without changing captured engines
or blocking owned reads. The compatible rollback reader baseline is
`91d409f3224071f9599538c53f12965435ba8672`.

## Acceptance and limits

The participant reported hosted production acceptance on **2026-11-30**: all four
ReAct specialists completed through LiteLLM Sonnet 5.5; nine of ten model
reservations and four of eight checkout attempts produced 36 evidence records and
122 activity events. The host accepted the selected final replay and verified the
regression. Human approval saved an internal case and completed the investigation.
This follows successful local acceptance; it does not establish broad reliability.

Hosted ReAct deployment has passed end-to-end production acceptance. Execution
availability is governed by server-side configuration.
Visitors can create their own investigations within admission limits; existing
private investigations are not shareable between anonymous sessions. The
duplicate-payment allegation was not verified. The checkout,
customers, policies and ledger are synthetic; GitHub reads and HTTP tests are real.
No generic client-repository integration, code patching or real storefront exists.

## Source layout

`backend/agents`, `graph`, `providers`, `tools` and `storage` implement execution.
`evidence` holds the synthetic corpus; `sandbox` serves versioned checkout;
`oracle` is host-only. `backend/evaluation` provides bounded local evaluation.
The retained `backend/experiments/react_support` prototype is imported by existing
tests/development tooling, not used as a hosted runner. Retain it and the custom
engine for compatibility; removing them is outside this release.

See the [README](../README.md) for the product overview, the
[developer guide](DEVELOPMENT.md) for setup and operations, and the
[walkthrough](DEMO_WALKTHROUGH.md) for website evaluation and submission checks.
