# SupportBridge

**Four AI investigators turn a customer-reported checkout problem into an evidence-backed engineering handoff.**

Built for SSI Agent-A-Thon 2026, SupportBridge combines four LangChain ReAct
specialists with a deterministic LangGraph coordinator. Agents gather support
context, inspect pinned GitHub source, choose real checkout HTTP experiments and
independently challenge the findings. A Python host verifies the result before a
human can approve an engineering case.

The checkout application, customer incidents, policies and payment records are
**synthetic**. GitHub source reads and checkout API executions are real. Agents
cannot modify code, process payments or create external issues.

## Verified status

A real local Sonnet 5.5 evaluation through the organizer's LiteLLM gateway passed
on **2026-11-29**:

| Measurement | Observed result |
| --- | --- |
| Specialists completed | All four |
| Model calls | 10 of an explicitly configured 20-call allowance |
| Checkout experiments | 5 of 8 allowed attempts |
| Independent host outcome | `verified_regression`; selected final replay accepted |
| Workflow state | `awaiting_review` |

Execution and diagnosis both succeeded. The run reached human review; it did not
automatically approve a case. This is one successful local regression evaluation,
not proof of general reliability or hosted execution.

**Hosted ReAct deployment is pending.** The existing
[Vercel deployment](https://supportbridge-agentathon.vercel.app/) provides the
deployed foundation; the new investigation workspace and four-ReAct workflow
still require release and hosted acceptance. Custom execution remains the default
and fallback. Live ReAct acceptance is local; hosted execution remains disabled
by default.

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
access. The successful local run used the configured alias `claude-sonnet-5-5`.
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

The initial compatible baseline must retain `AI_RUNS_ENABLED=false` and all four
specialist engines set to `custom`. Verify actual deployment settings: defaults
do not override existing environment variables. Hosted ReAct authorization is
disabled by default. A separate server-only opt-in requires production Vercel
context, the canonical app/sandbox origin, pinned PostgreSQL host/database and
certificate-verified TLS. This implementation has not been activated or verified
on Vercel. Activation requires owner review and verification of hosted duration,
cookies and cross-request continuation. The application's 105-second ceiling
does not configure Vercel's function duration.

Model and database credentials must never use `NEXT_PUBLIC_*`, enter Git or
appear in browser responses. The default shared budget is ten model calls
(host-configurable up to twenty) and eight checkout attempts, including failures,
follow-up and replay. Unknown usage stays consumed. Human approval is required
for escalation; agents never fix code or write to GitHub/Jira.

The demo investigates a bounded synthetic checkout scenario. It does not provide
general repository debugging, real customer/payment integrations or automatic
remediation. Hosted end-to-end acceptance remains outstanding.
