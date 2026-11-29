# SupportBridge architecture

SupportBridge combines **four LangChain `create_agent` ReAct specialists** with a
deterministic LangGraph coordinator. Models choose investigative tools and
arguments; Python controls permissions, routing, budgets and acceptance.
The custom four-specialist engine remains compatible as a fallback.

## Workflow and authority

```mermaid
flowchart TD
    UI[Next.js investigation workspace] --> API[FastAPI: owned sessions and steps]
    API --> C[Deterministic LangGraph coordinator]
    C --> S[Support Investigator]
    C --> R[Repository Investigator]
    S --> P[Reproduction Agent]
    R --> P
    P --> V[Evidence Verifier]
    V -->|At most one challenge| F[Reproduction follow-up]
    F --> VR[Verifier recheck]
    V --> H[Independent host gate and selected fresh replay]
    VR --> H
    H -->|Verified draft| A[Human approve or reject]
    A -->|Approved| E[Internal synthetic engineering case]
    API <--> DB[(PostgreSQL: state, evidence, leases, budgets, reviews)]
```

The coordinator is not a fifth LLM. Support and Repository are independently
eligible; Reproduction waits for both handoffs. A challenged follow-up uses the
same Reproduction specialist and shared budgets. The browser advances execution
explicitly and reads persisted events; polling never initiates model calls.

| Specialist | Permitted business tools | Handoff |
| --- | --- | --- |
| Support Investigator | `search_support_tickets`, `get_support_ticket`, `search_policy_documents`, `get_policy_document`, `get_order_payment_events` | Customer context, applicable policy citations, uncertainty |
| Repository Investigator | `list_checkout_releases`, `get_checkout_source`, `get_checkout_history`, `compare_checkout_sources` | Pinned source evidence, suspected location or explicit unknown |
| Reproduction Agent | `run_checkout_quote`, `read_evidence` | Real HTTP observations, tested scope, contradictions and hypothesis updates |
| Evidence Verifier | `read_evidence`, `get_policy_document`, `run_checkout_quote` | Independent assessment, optional challenge, explicitly selected final replay |

Every role submits specialized typed findings converted to the existing internal
assessment contract. Text-only output is not a valid handoff. Retrieved content
and prior hypotheses remain untrusted evidence, not instructions or proof.

## Persistence and bounded execution

PostgreSQL is authoritative for anonymous session ownership, admission, immutable
evidence/events, stage leases, receipts, model/experiment reservations and review
records. The coordinator alone owns each stage's lease, heartbeat and completion.
Fencing rejects stale writers; transactional merges protect concurrent stages.
There is no background worker or separate checkpoint database.

One `/step` invokes one bounded specialist. ReAct may perform multiple reserved
model/tool turns; custom execution retains one model turn. Every model call is
reserved atomically before dispatch. Each complete native business-tool batch is
validated before any tool executes. Defaults are **ten shared model calls**, a
host-configurable maximum of **twenty**, and **eight checkout attempts** including
failed requests, follow-up and final replay. Models cannot change these budgets.

A clean yield leaves the stage incomplete. A later request reconstructs context
from durable owned evidence, rather than checkpointing native conversation
messages. Interrupted or unknown calls stay consumed and are not automatically
replayed. There are no hidden provider retries, output repairs or engine fallbacks.
The application request ceiling is 105 seconds, with shorter internal limits
and cleanup/replay headroom; actual hosted duration must be verified separately.

## Evidence, verification and human approval

Host-generated evidence UUIDs are distinct from ticket, order and policy IDs.
Citations must reference recorded evidence in the same investigation and satisfy
role-specific category and provenance rules. Repository tools allow only pinned
checkout source paths and scoped history. They cannot expose internal documents,
tests or the policy oracle. Checkout tools use one approved HTTP target and
preserve actual inputs, responses and immutable execution identity.

The Verifier's proposed verdict is advisory. The host independently checks
applicable approved policy, original reported inputs, equivalent release
observations, expected integer-cent results and the explicitly selected fresh
replay under the current lease fence. The oracle never imports checkout pricing
logic and is inaccessible to model tools. Two different totals alone do not prove
a regression; source causation remains suspected or unknown.

Outcomes distinguish `verified_regression`, `not_reproduced_in_tested_scope`,
`insufficient_evidence` and `environment_blocked`. Only a host-verified draft
reaches `awaiting_review`. An owned, explicit human decision is idempotent;
approval saves at most one internal synthetic case. There are no external issue
writes, payments, source modifications or automatic fixes.

## Providers, browser and deployment

The shared factory in `backend/providers/model_factory.py` selects Gemini or
LiteLLM from backend environment configuration. The supported Sonnet 5.5 native
binding uses automatic tool selection while retaining business and findings
declarations and strict host validation. Keys never enter frontend configuration,
tool context or public events. No silent provider fallback exists.

The Next.js workspace displays real actions, evidence, source comparisons,
checkout observations, verification results and explicit approval/rejection.
FastAPI enforces ownership and write origins; credentials use HTTP-only,
SameSite Strict cookies with Secure enabled over HTTPS. Vercel Services routes
frontend and API under one origin.

**Local acceptance passed on 2026-11-29:** all four ReAct specialists completed
using Sonnet 5.5 through LiteLLM, consuming ten model calls and five checkout
attempts. The host accepted the selected final replay and verified the regression;
the investigation reached human review. This demonstrates local execution and
diagnosis, not broad model reliability or a deployed end-to-end workflow.

**Hosted ReAct deployment remains pending.** Local execution requires the
evaluator's fresh private PostgreSQL scope. A separate default-off hosted gate
requires trusted backend opt-in, the approved production Vercel context and HTTPS
origin, exact PostgreSQL host/database pins, certificate-verified TLS and the
`public` schema. Connection overrides are denied. Authorization is checked before
capturing mappings, resolving captured engines and claiming native stages.
Captured mappings survive new-run configuration changes; revoked authorization
blocks execution without blocking owned reads or substituting custom execution.
The compatible reader/rollback baseline is
`91d409f3224071f9599538c53f12965435ba8672`.

Production defaults remain custom with AI disabled. The gate implementation does
not activate a deployment. Actual hosted connectivity, function duration, cookies
and continuation require separately reviewed acceptance.

## Source layout

`backend/agents`, `graph`, `providers`, `tools` and `storage` implement execution.
`evidence` contains the synthetic corpus; `sandbox` serves the versioned checkout;
`oracle` is host-only. `backend/evaluation` provides bounded local acceptance
tooling. The retained `backend/experiments/react_support` prototype is imported
by existing tests/development tooling, not used as a hosted entrypoint.

See the [README](../README.md) for setup, checks, evaluation and deployment status.
