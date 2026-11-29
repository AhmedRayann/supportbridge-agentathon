# Developer guide

Setup, controlled evaluation and operational reference for SupportBridge.
Run commands from the repository root unless a block changes directory.
See the [product overview](../README.md) and [architecture](ARCHITECTURE.md).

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

[.env.example](../.env.example) documents configuration. Backend tools read process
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
access. The accepted local and hosted runs used the configured alias
`claude-sonnet-5-5`.
Gemini uses the same evaluator with `MODEL_PROVIDER=gemini`, `GEMINI_MODEL` and
`GEMINI_API_KEY`; native mode is required for both paths.

**Only after explicitly authorizing a paid evaluation**, run one case:

```powershell
.\.venv\Scripts\python.exe -m backend.evaluation.react --live --case regression --max-model-calls 20
```

Omit `--max-model-calls 20` to use the fifteen-call default. The evaluator also
accepts explicit ten-call runs for compatibility. Each invocation runs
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

Repository defaults are `custom` for all four engines, with AI and hosted ReAct
disabled by default. These defaults do not establish the live Vercel environment.
The accepted hosted run used all four ReAct specialists with explicit hosted
authorization. AI execution is controlled by the server-side `AI_RUNS_ENABLED`
flag; when enabled with valid hosted authorization, visitors can initiate bounded
investigations. Session ownership, per-session quotas and global limits apply.
Current production flag values have not been independently inspected for this
documentation update. Deliberate hosted activation is server-only:
`HOSTED_REACT_ENABLED`, exact `HOSTED_REACT_DATABASE_HOST` / `HOSTED_REACT_DATABASE_NAME` pins, production
Vercel context, the canonical `PUBLIC_APP_ORIGIN` / `SANDBOX_API_BASE_URL`, native
model mode and verified PostgreSQL TLS are required. Only the approved persistent
`public` schema is allowed. New native investigations capture `react_v1` in all
four specialist settings: `SUPPORT_SPECIALIST_ENGINE`,
`REPOSITORY_SPECIALIST_ENGINE`, `REPRODUCTION_SPECIALIST_ENGINE` and
`VERIFICATION_SPECIALIST_ENGINE`. Captured mappings are preserved; revoking
authorization blocks execution without changing engines or blocking owned reads. The compatible custom reader
and engine remain available for rollback.

The owner confirmed Vercel Fluid Compute's **300-second maximum**. The application
still bounds a step to 105 seconds with internal headroom. Clean yields continue
through later requests and durable evidence; uncertain calls are consumed and
never automatically replayed. One hosted success does not establish reliability
under all latency, restart or concurrency conditions. Configure execution only
through trusted server-side settings. This documentation does not change or
independently verify production environment values.

Model and database credentials must never use `NEXT_PUBLIC_*`, enter Git or
appear in browser responses. The default shared budget is fifteen model calls
(host-configurable up to twenty) and eight checkout attempts, including failures,
follow-up and replay. Unknown usage stays consumed. Human approval is required
for escalation; agents never fix code or write to GitHub/Jira.

The demo investigates a bounded synthetic checkout scenario. It does not provide
general repository debugging, real customer/payment integrations or automatic
remediation. Source causation remains suspected; the duplicate-payment allegation
was not verified. Approval creates an internal case, not a GitHub or Jira issue.

New investigations capture `MAX_MODEL_CALLS_PER_RUN` at creation (default 15;
maximum 20). An existing Vercel override of `10` still wins over the code default:
set that single server-side value to `15`, or leave it unset to use the default.
Existing investigations retain their captured limits; no database migration,
record update or budget reset is required. The allowance is not a usage target.
