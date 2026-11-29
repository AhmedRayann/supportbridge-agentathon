# SupportBridge

**Four AI investigators turn a customer-reported checkout problem into an evidence-backed engineering handoff.**

Built for commerce support and engineering teams at SSI Agent-A-Thon 2026,
SupportBridge combines four LangChain ReAct
specialists with a deterministic LangGraph coordinator. Agents gather support
context, inspect pinned GitHub source, choose real checkout HTTP experiments and
independently challenge the findings. A Python host verifies the result before a
human can approve an engineering case.

The checkout application, customer incidents, policies and payment records are
**synthetic**. GitHub source reads and checkout API executions are real. Agents
cannot modify code, process payments or create external issues.

## Hosted acceptance

The participant confirmed a successful end-to-end investigation on
[Vercel](https://supportbridge-agentathon.vercel.app/), reported **2026-11-30**:

| Measurement | Observed result |
| --- | --- |
| Specialists completed | All four ReAct agents, LiteLLM Sonnet 5.5 |
| Model reservations | 9 of 10 |
| Checkout experiments | 4 of 8 |
| Recorded evidence / activity events | 36 / 122 |
| Independent host outcome | `verified_regression`; selected fresh replay accepted |
| Human review | Approved; internal synthetic engineering case saved in Neon |
| Final investigation state | `completed` |

**Paid AI execution is currently paused by the owner** (`AI_RUNS_ENABLED=false`).
The public workspace remains accessible; existing investigations belong to their
original anonymous browser session. A shared investigation URL does not grant
access, and expired sessions cannot recover another session's records. See the
[demo walkthrough](docs/DEMO_WALKTHROUGH.md) for an authorized demonstration and
submission checklist. This accepted run demonstrates feasibility, not general
model reliability or unrestricted repository support.

## What the application does

1. **Start:** submit a synthetic customer complaint in the browser. An anonymous,
   HTTP-only session owns the investigation.
2. **Investigate:** explicitly advance the workflow. Support and Repository gather
   evidence independently; Reproduction receives both handoffs and selects tests;
   Verifier inspects the evidence and selects a fresh final replay.
3. **Inspect:** view persisted agent activity, tools and arguments, policy and
   payment evidence, pinned source comparisons, actual checkout responses,
   limitations and the host's verification result.
4. **Review:** approve or reject an eligible verified draft. Approval records one
   synthetic engineering case inside SupportBridge, with an audit trail.

The workspace restores persisted progress and shows interrupted, incomplete and
completed states. Refreshing or polling does not initiate model calls. A suspected
code location is distinguished from a verified behavioral regression.

## Architecture

| Layer | Implementation |
| --- | --- |
| Browser | Next.js App Router, React, TypeScript, Tailwind |
| API and validation | FastAPI, Pydantic v2 |
| Specialists | LangChain `create_agent`, native tools, typed findings |
| Coordinator | Deterministic LangGraph routing and bounded follow-up |
| Durable state | PostgreSQL, psycopg, fenced stage leases and atomic reservations |
| Models | Shared Gemini/LiteLLM factory; server-side configuration |
| Verification | Independent policy oracle, provenance checks and fresh HTTP replay |

See [the architecture and trust boundaries](docs/ARCHITECTURE.md).

## Local setup

Requirements: Python 3.12+ (deployment targets Python 3.13), Node.js 22+ and
PostgreSQL for investigation features. Health and checkout endpoints do not need
a database or model key. Docker is optional for disposable test databases and
is not a production dependency.

From the repository root in PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements-dev.txt
Push-Location frontend
npm.cmd ci
Pop-Location
```

[.env.example](.env.example) documents configuration. Backend tools read process
environment; they do not automatically load `.env` files. Configure a local
database in the API terminal, then apply migrations explicitly:

```powershell
$env:DATABASE_URL = '<LOCAL_POSTGRESQL_CONNECTION_STRING>'
$env:PUBLIC_APP_ORIGIN = 'http://localhost:3000'
$env:SANDBOX_API_BASE_URL = 'http://127.0.0.1:8000'
$env:AI_RUNS_ENABLED = 'false'
.\.venv\Scripts\python.exe -m backend.storage.migrate
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

In a second terminal:

```powershell
Set-Location frontend
npm.cmd run dev
```

Open `http://localhost:3000`. Next.js proxies `/svc/api` to the local backend by
default. With AI disabled, sessions, investigation creation and reads remain
available; specialist execution is blocked. Setting an engine environment value
alone does not authorize ReAct on the ordinary API database.

## Checks

From the repository root:

```powershell
.\.venv\Scripts\python.exe -m pytest backend/tests
.\.venv\Scripts\python.exe -m ruff check backend
.\.venv\Scripts\python.exe -m ruff format --check backend
.\.venv\Scripts\python.exe -m pip check
Push-Location frontend
npm.cmd run test
npm.cmd run lint
npm.cmd run typecheck
npm.cmd run build
Pop-Location
```

PostgreSQL tests require `TEST_DATABASE_URL` pointing to an explicitly disposable
local test database; they skip when it is absent. Never use the production
database. Frontend tests requiring a real backend are opt-in. Controlled tests
do not substitute for live-model or hosted acceptance.

## Bounded four-ReAct evaluation (local only)

The evaluator creates disposable PostgreSQL resources, starts the checkout API
and runs the existing investigation API with all four locally authorized ReAct
specialists. Docker Desktop must be running for its temporary database.

For LiteLLM, configure only backend process variables in your own terminal:

```powershell
$env:MODEL_PROVIDER = 'litellm'
$env:MODEL_ACTION_MODE = 'native'
$env:LITELLM_BASE_URL = '<ORGANIZER_CHAT_COMPLETIONS_API_BASE>'
$env:LITELLM_MODEL = '<EXACT_ORGANIZER_MODEL_ALIAS>'
# Set LITELLM_API_KEY securely in this terminal; never paste it into source or chat.
.\.venv\Scripts\python.exe -m backend.evaluation.react --check-config
```

The configuration check makes no provider call and does not establish gateway
access. The accepted local and hosted runs used the configured alias `claude-sonnet-5-5`.
Gemini uses the same evaluator with `MODEL_PROVIDER=gemini`, `GEMINI_MODEL` and
`GEMINI_API_KEY`; native mode is required for both paths.

**Only after explicitly authorizing a paid evaluation**, run one case:

```powershell
.\.venv\Scripts\python.exe -m backend.evaluation.react --live --case regression --max-model-calls 20
```

Omit `--max-model-calls 20` to retain the ten-call default. Each invocation runs
one case with at most eight checkout attempts, 12 step requests and four clean
yield continuations. There is no preliminary model probe, automatic provider
retry or fallback. Sanitized local artifacts go under ignored `artifacts/live-3a/`.

## Deployment and limits

The existing `vercel.json` uses Vercel Services for Next.js and FastAPI on one
origin. For that layout, leave frontend `BACKEND_URL` unset. Configure backend
secrets only on the server, a TLS-enabled PostgreSQL URL and the exact HTTPS
`PUBLIC_APP_ORIGIN`; apply versioned migrations before investigation use.

Before opening PostgreSQL connections, the backend defaults `SSL_CERT_FILE` to
the packaged Certifi CA bundle when unset, preserving an explicit operator value.
This supplies trust roots for `sslrootcert=system` without changing the database
URL or relaxing `sslmode=verify-full` and `channel_binding=require`.

Code defaults remain `custom` for all four engines, with AI and hosted ReAct
disabled. Deliberate hosted activation is server-only: `HOSTED_REACT_ENABLED`,
exact `HOSTED_REACT_DATABASE_HOST` / `HOSTED_REACT_DATABASE_NAME` pins, production
Vercel context, the canonical `PUBLIC_APP_ORIGIN` / `SANDBOX_API_BASE_URL`, native
model mode and verified PostgreSQL TLS are required. Only the approved persistent
`public` schema is allowed. New native investigations capture `react_v1` in all
four `SUPPORT_`, `REPOSITORY_`, `REPRODUCTION_` and `VERIFICATION_SPECIALIST_ENGINE`
settings. Captured mappings are preserved; revoking authorization blocks execution
without changing engines or blocking owned reads. The compatible custom reader
and engine remain available for rollback.

The owner confirmed Vercel Fluid Compute's **300-second maximum**. The application
still bounds a step to 105 seconds with internal headroom. Clean yields continue
through later requests and durable evidence; uncertain calls are consumed and
never automatically replayed. One hosted success does not establish reliability
under all latency, restart or concurrency conditions. Keep paid execution paused
until a deliberate owner-authorized demonstration; this release does not change
production environment settings.

Model and database credentials must never use `NEXT_PUBLIC_*`, enter Git or
appear in browser responses. The default shared budget is ten model calls
(host-configurable up to twenty) and eight checkout attempts, including failures,
follow-up and replay. Unknown usage stays consumed. Human approval is required
for escalation; agents never fix code or write to GitHub/Jira.

The demo investigates a bounded synthetic checkout scenario. It does not provide
general repository debugging, real customer/payment integrations or automatic
remediation. Source causation remains suspected; the duplicate-payment allegation
was not verified. Approval creates an internal case, not a GitHub or Jira issue.
