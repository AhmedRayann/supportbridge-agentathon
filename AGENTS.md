# SupportBridge — AGENTS.md (locked coding-agent instructions)

**Locked on 2026-11-20.** Applies to Codex and any coding assistant operating in this repository.

**Owner clarification:** Milestones 1A, 1B-A, 1B-B and 1B-C are complete, committed,
deployed and tested per the participant, including eight production checkout
requests run with PowerShell after the original local reports.
Both annotated release tags are published and their peeled targets were verified
on 2026-11-23.
Milestones 2A and 2B are complete, committed, pushed and deployed per the participant.
Milestone 2C is committed and deployed with Neon migrations applied and its APIs
verified, per the participant. The current assignment is **Milestone 3A only**:
genuine four-agent LangGraph backend, provider adapter, bounded owned execution,
independent verification and backend human review. No frontend or deployment.
**Approved 2026-11-26: ReAct Phase 1 only.** Extract a guarded runtime and
rollback-compatible state reader; custom execution remains the production default.
Do not activate ReAct selection or new engine-field persistence. Hosted duration
and continuation proof remain activation gates. No paid calls, deployment or
Phase 2 Support integration is authorized. Stop after Phase 1 for review.
**Approved 2026-11-27: Phase 2 supersedes the Phase 1 stop for local work only.**
Integrate ReAct Support into the real coordinator behind an explicit local
evaluation gate. Only a newly created, isolated local schema may persist captured
engine mappings. Custom remains the deployed/default engine; no hosted activation,
paid calls, other-specialist migration, frontend, commit/push/deploy or Phase 3.
Record `docs/REACT_PHASE_2_RESULTS.md`, then stop for review.
**Approved 2026-11-27: Phase 3 supersedes the Phase 2 stop for local work only.**
Integrate Repository ReAct alongside gated Support, reusing the existing local
scope and shared lifecycle. Reproduction/Verifier remain custom. No hosted mapping
writes, paid calls, budget increases, frontend, commit/push/deploy or Phase 4.
Record `docs/REACT_PHASE_3_RESULTS.md` and stop for review.
**Approved 2026-11-27: Phase 4 supersedes the Phase 3 stop for local work only.**
Integrate Reproduction and its existing coordinator-requested follow-up using the
same local gate, shared runtime, captured engine and budgets. Support/Repository
may remain locally native; Verifier and hosted execution remain custom. No paid
calls, frontend, protected-data changes, commit/push/deploy or Phase 5. Record
`docs/REACT_PHASE_4_RESULTS.md` and stop for review.
**Approved 2026-11-27: Phase 5 supersedes the Phase 4 stop for local work only.**
Integrate the Evidence Verifier and recheck through the same gated runtime and
coordinator. Preserve original host verification, explicit final fresh replay,
one challenge, human approval and shared budgets. All four roles may be locally
native; production remains custom-only. No paid calls, hosted writes, frontend,
commit/push/deploy or Phase 6. Record `docs/REACT_PHASE_5_RESULTS.md` for review.
**Approved 2026-11-27: Phase 6 evaluation preparation only.** Reuse the existing
API, local gate and disposable infrastructure to prepare bounded four-ReAct cases
and sanitized artifacts. Controlled/offline and isolated PostgreSQL checks are
authorized; paid calls remain prohibited until explicit approval of one bounded
live run. Production stays custom-only. No frontend, hosted database access,
commit/push/deploy or later phase. Record `docs/REACT_PHASE_6_PREPARATION.md`.
**Approved 2026-11-29: safe hosted ReAct authorization implementation only.**
The owner reviewed compatible baseline
`91d409f3224071f9599538c53f12965435ba8672` and authorized a separate, default-off
hosted gate for the approved production Vercel application and explicitly pinned,
TLS-verified persistent PostgreSQL. This supersedes earlier local-only restrictions
only for implementing and testing that gate; local authorization stays unchanged.
Captured engines must remain readable on rollback and must never be reinterpreted.
Preserve all leases, budgets, tools, evidence, host verification and human approval.
Do not activate public AI, change actual deployment settings, access production
storage, make paid calls, commit, push or deploy. Stop for review after tests.
**Owner clarification 2026-11-30: final hackathon polish and release.**
The participant confirmed hosted four-ReAct Sonnet acceptance, independent fresh
replay, human approval and internal case persistence, then disabled paid AI and
redeployed. This assignment authorizes focused frontend polish, maintained public
documentation, offline/disposable tests, selective commit/push and verification of
the resulting Vercel release. It supersedes earlier milestone stop/deployment
restrictions only within that scope. Do not enable AI, alter environment settings,
make paid calls, create/advance/approve production investigations, change protected
checkout/policy/oracle/history, or include excluded internal reports/artifacts.
Production smoke checks are limited to pages/assets/health, session bootstrap and
safe owned reads. Preserve the custom engine, captured mappings and all security,
budget, lease, evidence and approval controls. Stop after the release report.
**Approved 2026-11-30: fifteen-call default for new investigations.**
The owner authorized raising only the default model-call allowance from 10 to 15,
with the existing host ceiling of 20. Existing captured limits remain immutable;
eight checkout attempts, daily quotas, provider spending controls, agent prompts,
tools and orchestration are unchanged. This supersedes earlier ten-call-default
planning statements. Update relevant tests/docs, then selectively commit/push and
verify deployment/health. No paid calls, database record updates or run resets.
Repository defaults do not establish actual production environment overrides.
The release/history/tool-access requirements
below incorporate the owner's synthetic-environment decisions. This is internal
development documentation and must never be exposed by runtime investigation tools.

## 1. Source of truth and working procedure

- Read `docs/IMPLEMENTATION_BLUEPRINT.md` **before** changing the architecture or implementing a milestone. It defines the product, contracts, evaluation gates and frozen scope.
- This file defines **how to implement** the blueprint. Report conflicts or uncertainty; do not silently remove a feature, override an acceptance criterion or invent a new architecture.
- Work on the **one milestone explicitly assigned** by the human. Run and report applicable tests, then **stop at the milestone boundary**. Do not independently implement future milestones.
- Keep patches small, maintainable and reviewable. Explain material implementation tradeoffs and document discovered deployment/provider constraints.
- **Distinguish the coding agent from SupportBridge's runtime agents:** you may edit source code *to build the project*. The four agents inside the finished product must never modify code.

## 2. Product and fixed MVP scope

SupportBridge is an **AI regression investigator for customer-reported defects** in a fictional commerce application. It gathers support context, examines real public GitHub history, chooses and runs genuine synthetic checkout API tests, challenges the results and prepares a human-approved engineering escalation.

**Mandatory MVP:**
1. Four distinct **LLM-powered** LangGraph specialists: **Support Investigator, Repository Investigator, Reproduction Agent, Evidence Verifier**. The coordinator is deterministic LangGraph routing, not a fifth LLM.
2. Read-only investigation of synthetic tickets/policies and the participant's public demo GitHub repo; genuine release-aware checkout API execution.
3. Model-selected tests and evidence-dependent behavior, including a counterexample or changed-input investigation; no predetermined verdicts.
4. An independent Python policy oracle and verifier that replays evidence; **host-controlled** evidence and status decisions.
5. For the primary reproduced regression, identify a **likely offending source file, line range, commit SHA and pinned GitHub URL**, with *suspected cause* language. If not defensible, mark code cause unknown with an explanation.
6. Structured investigation report, observable agent/tool trace, actual customer-impact context, replay and an **in-app human approve/reject step** for creating an engineering case.
7. Lightweight, code-enforced guardrails; public Vercel product; public GitHub source; environment-only provider switch from Gemini to organizer LiteLLM.

**Not in MVP:** arbitrary-code debugging, autonomous fixing, patches/patch validation, GitHub commits or PRs by runtime agents, real payments, real customer data, production integrations, external Jira/GitHub writes, second bug family, vector database or an additional guardrail/supervisor agent. Do not add these without permission.

## 3. Technology and deployment

- Frontend: **Next.js App Router, React, TypeScript, Tailwind**.
- Backend: **Python 3.12+, FastAPI, Pydantic v2**; type and validate all AI-visible tool arguments.
- Agents and orchestration: **LangGraph Python** with bounded routing and explicit agent roles.
- Checkout sandbox: actual Python functions exposed via controlled HTTP endpoints for `v1.0` and `v1.1`; 1B-C records actual source identities/hashes, with both release tags now published. Do not change the released calculation modules, oracle or historical manifest.
- Storage: PostgreSQL via psycopg 3, explicit short transactions and an explicit versioned migration command. No in-memory/file fallback. Provider transaction-pooler URLs are supported; at most four active database connections per process, with no idle client pool. This resource limit is not a durable investigation counter. PostgreSQL owns session/run admission, events, leases, evidence, budgets and reviews across instances.
- First deployment proof: public Next.js page calls the **actual FastAPI `/health` endpoint** on Vercel. Verify incognito. Use official Next.js/FastAPI starter guidance; use two Vercel projects and a same-origin proxy if combined deployment fails.

## 4. Mandatory authentic agent behavior

- Support Agent: selects tickets/KB/policy searches and identifies missing context.
- Repository Agent: selects commits/diffs/files to read, returns SHA-pinned links and **suspected file/line** evidence.
- Reproduction Agent: **selects** bounded experiments, executes through validated sandbox tools and changes hypotheses when raw observations disagree with expectations.
- Verification Agent: performs **fresh replay**, challenges unsupported claims and can request **at most one targeted retest**.
- Do **not** implement canned diagnoses, `scenario_id` → verdict tables, fake GitHub/tool responses, scripted agent transcripts or fixed tool sequences that ignore model decisions/results.
- Native tool calls are preferred; if the organizer model does not support them, use **model-selected, Pydantic-validated action proposals executed by the Python host**. Never substitute deterministic canned diagnoses for LLM decisions.
- Expose meaningful public tool events, model-selected actions, observed results, source IDs and handoffs. **Never expose private chain-of-thought.**

## 5. Checkout, policy and provenance

- Rule: free shipping when **pre-discount** merchandise subtotal is **at least $100.00**; otherwise shipping is **$7.50**. Use **integer cents**.
- Initial release `v1.0`: $110 with 15% discount → **$93.50**.
- Internal demonstration plan for `v1.1` (authorized in 1B-B): same cart → **$101.00**, using discounted merchandise for shipping eligibility. The approved policy and oracle still use the original subtotal. Do not disclose this discrepancy through runtime-accessible explanations.
- Healthy controls: $110 at 5% → **$104.50** on both; $80 at 15% → **$75.50** on both; $100 original subtotal meets inclusive free-shipping threshold.
- Build genuine calculations, never canned values. The final MVP has two independently executable releases; 1B-A implements only `v1.0`. Keep the business-policy oracle independent; it must not import or reuse checkout code, helpers, constants or models to determine expectations.
- Maintain real Git commit history and SHA/manifest correspondence; do not fabricate commit links. Never expose evaluation answer keys to runtime agents.
- Use exact release identifiers `v1.0` and, once implemented, `v1.1`; never use `previous`, `current`, `working` or `buggy` as identifiers. Use `backend/sandbox/releases/v1_0.py` and later `v1_1.py`. Tags are `checkout-v1.0` and `checkout-v1.1`, created only after actual release commits exist.
- Implement phases separately: **1B-A** correct v1.0 + independent oracle + tests; neutral baseline commit. **1B-B** independently executable v1.1 in a separate neutral refactor commit. **1B-C** actual SHAs, neutral source/hash manifest and verification; document missing annotated tags for the human to publish after review. Never manufacture history or prefill release provenance, create/push/delete/overwrite tags, or change either historical commit during 1B-C.
- The participant-supplied v1.0 baseline commit is `a4eeea911604494f693e027cdaca5f2da2f78a7e`. During 1B-B do not modify `backend/sandbox/releases/v1_0.py` or the oracle implementation. Preserve all existing v1.0 calculations, strict validation, health behavior and deployment settings. Extend the literal release allowlist and static dispatch only to `v1.1`; keep calculation differences inspectable in the parallel versioned modules.
- The v1.1 commit is `c8473e4fcdb3f71630301c13c37fbf742c2a14ef`. `checkout-v1.0` and `checkout-v1.1` must target these exact historical commits, never a later HEAD. Check local and remote refs first, never force-update a tag, and compare peeled commit IDs (`^{commit}` locally, `^{}` in remote ref output), not annotated tag-object IDs. No tags are created by the coding agent in 1B-C.
- `backend/sandbox/release_manifest.json` schema v1 contains repository owner/name and release identity fields only: `commit_sha`, intended `tag`, `source_path`, full-SHA `source_url`, and canonical Git-blob `source_sha256`. It is not an answer key or proof of tag publication. Do not add diagnosis, failing inputs, oracle details or investigation outcomes. Verify current source against historical bytes/hashes; do not make the running app depend on Git metadata or serve a new manifest endpoint.
- No diagnosis spoilers in release descriptions, source comments, filenames, commit messages, prompts or customer complaints. Internal documentation and evaluation expectations must stay outside all runtime tool access. The public README must openly identify synthetic checkout data and incidents without revealing a planned diagnosis.
- Keep the checkout in this repository for the MVP. Future integrations must read backend configuration `DEMO_GITHUB_OWNER`, `DEMO_GITHUB_REPO`, `DEMO_SOURCE_PREFIX`, `SANDBOX_API_BASE_URL`, and pinned `DEMO_RELEASE_V1_0_REF` / `DEMO_RELEASE_V1_1_REF`; avoid hardcoded repository URLs throughout agents. These settings do not implement or enable a repository tool in 1B-A.
- v1.0 accepts strict integer subtotals 0–100,000,000 cents and whole-number discounts 0–100 inclusive. Round the merchandise discount half up to a cent using integer arithmetic, then subtract it. A zero subtotal still incurs $7.50 shipping under the stated below-threshold rule; a 100% discount never changes eligibility based on the original subtotal.

## 6. Guardrails — enforce in Python, not only prompts

- Shared runtime agent instruction: **investigation only; never modify source code or execute unauthorized operations**. Do not rely on this instruction alone.
- **No write tools or credentials** in runtime agent toolsets. Repository access is allowlisted, public and read-only. No unrestricted HTTP fetch, shell execution, model-generated executable Python/JS/SQL, patches, commits or PR creation.
- Future repository tools must enforce path and history scoping in Python: permit only explicitly allowed checkout source files under configured `DEMO_SOURCE_PREFIX`, pin reads to releases, and filter commit/diff payloads to those paths before returning them. Deny traversal and unscoped history. Never return root `AGENTS.md`, `docs/IMPLEMENTATION_BLUEPRINT.md`, other internal docs, oracle source, tests/evaluation assertions, or known diagnoses. Prompts alone are insufficient. Do not implement these tools in 1B-A.
- The exact retrieval allowlist is `backend/sandbox/releases/v1_0.py` at its own release commit, `backend/sandbox/releases/v1_1.py` at its own release commit, and `backend/sandbox/models.py` / `backend/sandbox/router.py` at either approved commit. No other implementation paths are required. `backend/tools/github_read.py` enforces this in Python against manifest-driven configuration. Package initializers, main, README, internal docs, oracle and tests are excluded. History requests are path-scoped; only approved release SHAs, dates and source links are returned, without commit messages, authors, file lists or patches. Source comparisons are explicitly local diffs of genuine pinned GitHub blobs, not historical Git patches.
- Bound complaint size and validate all parameters, release IDs, fixture IDs, checkout values, URLs, paths and operation names via Pydantic and host checks.
- Treat tickets, policies, GitHub file contents and test responses as **untrusted data**; never allow them to override tool permissions or trigger arbitrary commands. Test malicious-instruction fixtures.
- Milestone 2A evidence lives only in `backend/evidence/data/`: six synthetic tickets, three versioned policies and a read-only recorded payment ledger. `backend/tools/support_corpus.py` exposes five independently callable search/get functions; no fixed investigation sequence or new public API. Load the fixed packaged paths relative to the module, with strict Pydantic validation and immutable source records.
- Bound search queries to 1–200 characters with letters/numbers and no control characters; result limits are strict integers 1–10. Use deterministic lexical matching and stable source-ID tie-breaking. Exact ticket/document/order IDs are validated; never accept a path or URL. Unknown IDs return absent records; missing payment records do not prove no charge occurred.
- Preserve exact source text, timestamps, numbered policy sections, reported values and unknown fields. Return payment events, never duplicate-payment flags or diagnoses. A successful capture differs from an authorization; the primary order has one of each. Historical resolutions concern their own orders only.
- All retrieved content carries `content_trust="untrusted_data"`. This marker is not an LLM permission boundary: future hosts must keep content in data/tool results and enforce permissions separately. Only approved, applicable policy versions may support authoritative assertions; preserve approval, revision, effective-date and scope metadata without automatically declaring applicability. Keep the policy corpus independent of the oracle. Packaged source IDs are citation identifiers, not the future per-run immutable evidence IDs.
- Technical adapters use backend-only manifest/configuration, fixed GitHub REST URLs or the fixed sandbox quote path, no redirects/retries/environment proxies, explicit HTTP timeouts (5 seconds inactivity, 15 seconds total per request) and bounded responses (256 KiB; source files 32 KiB). Calculation source SHA-256 must match the manifest. Never substitute local/mutable source or a different checkout host after failure. Sandbox origins are explicitly configured localhost HTTP or the approved production HTTPS origin.
- `run_checkout_quote` accepts independently selected release/subtotal/percentage, preserves the validated raw quote and input identity, and never imports the oracle or calculates a verdict. Its optional reservation callback is host-only: future integration must bind an atomic durable experiment reservation (maximum eight, including failures/replays) and expose only the three checkout arguments to an LLM. No global in-memory budget counter or persistence is implemented in 2B.
- Use ceilings on model calls (default 15/run; host-configurable 1–20), sandbox experiments (≤8/run), targeted follow-ups (≤1), timeouts, concurrency and public usage. Models cannot change their budgets. Protect paid model limits with **shared server-side counters** before exposing the public AI endpoint.
- Issue immutable **host-generated evidence IDs**. Only valid recorded HTTP results + applicable policy + fresh replay/independent assertions may support `verified_regression`. LLM claims must not determine assertion pass/fail.
- Use statuses `verified_regression`, `not_reproduced_in_tested_scope`, `insufficient_evidence`, `environment_blocked`. Never report “no bug exists” from a narrow non-reproduction or treat HTTP errors as a regression.
- Sessions are isolated; approval/rejection is idempotent and authorized. Human must explicitly approve the in-app case. No auto-escalation to external systems.
- Execution capacity counts pending, running and awaiting-stage investigations, excluding awaiting-review work. Keep the separate one-open-investigation limit per session (including review), daily creation quotas and transactional admission. Global execution capacity remains configurable 1–100, default four until measured agent runs justify tuning.
- 2C session bootstrap is `POST /svc/api/sessions`; only a random HTTP-only credential cookie authenticates ownership. Persist its hash, use fixed expiry, Secure in HTTPS production and SameSite Strict. Require configured `PUBLIC_APP_ORIGIN` on writes; never authorize from browser-supplied owner IDs. No credential values in JSON/errors/timelines.
- `backend/storage/execution.py` binds existing tools to a leased, session-owned investigation and records actual invocation/result/evidence. Expose only its registry to future models; its quote wrapper accepts exactly release/subtotal/discount and always binds PostgreSQL reservation. Do not expose the unbudgeted 2B primitive, database, lease, session or callback arguments.
- Leases are durable per stage, fenced by random token plus increasing generation; expiry permits recovery, not stale writes. Idempotency keys cannot change inputs. Interrupted HTTP attempts remain consumed and are not automatically dispatched again: inspect the persisted execution and use a new bounded attempt when appropriate. Concurrent support/repository state merges and event sequence assignment are transactional.
- Evidence/events/drafts/reviews/escalations are immutable in SQL. Canonical JSON hashing preserves raw results. Validate citations against the owned investigation, bound payloads and reject credentials/private reasoning keys. Independent assertions are trusted-host-only; Milestone 3A adds the independent oracle/verifier gate. Review readiness requires current verification-stage replay evidence and a host assertion; final approval/rejection is explicit and at most one escalation is stored.

## 7. Environment variables, model adapter and secrets

- Commit `.env.example` **with variable names and safe placeholders only**. Ignore actual `.env*` secret files in Git; explicitly exempt `.env.example`.
- Backend-only settings: `MODEL_PROVIDER`, `GEMINI_API_KEY`, `GEMINI_MODEL`, `LITELLM_BASE_URL`, `LITELLM_API_KEY`, `LITELLM_MODEL`, optional `GITHUB_TOKEN`, `DATABASE_URL` and model/experiment budget limits.
- Put provider selection/client creation in **one backend model factory**, not in individual agents. Changing `MODEL_PROVIDER=gemini` to `MODEL_PROVIDER=litellm` plus backend environment values must not require rewriting graph, tools or prompts.
- Never commit, print, log, expose in API responses or publish through `NEXT_PUBLIC_*` any secret. Secrets belong in the FastAPI backend environment, including Vercel backend settings.
- Missing/invalid selected-provider configuration must fail clearly and safely. **Never silently fall back from organizer LiteLLM to Gemini.** When credentials arrive, run real provider compatibility tests and the full four-agent workflow.

## 8. Human approval, business value and final output

- LangGraph's final result is a **structured evidence-backed investigation**, plus observable execution trace and a draft engineering case.
- Use **application-level human-in-the-loop**: save draft as `awaiting_approval`, show it in the UI, and only save a case to the synthetic escalation queue after an authorized human clicks **Approve**. Allow **Reject** with persisted audit outcome.
- Show exact reproduction steps, `v1.0`/`v1.1` responses when available, policy sources, pinned GitHub location, verified-vs-suspected distinction and a proposed next engineering action.
- Show **measured** investigation duration and customer-impact framing. If showing ROI, label it an **illustrative scenario**, not proven savings or customer adoption.
- The agents **do not** edit source, verify proposed fixes, open PRs, or deploy anything.

## 9. Testing and stop conditions

- Add pytest for checkout variants, independent oracle, thresholds and missing-input behaviors; relevant frontend tests for UI changes; lint and type checks as configured.
- Evaluate positive regression, healthy control, incomplete evidence, unavailable API, stale policy, malicious ticket instructions, denied write operation, session isolation, repeated approval and model budget exhaustion.
- For every change, report which commands/tests were **actually executed**, output summaries, failures, security considerations and deployment status. Never claim a tool call, test or deployment succeeded unless verified.
- **Current assignment: Milestone 3A, ReAct Phase 6 evaluation preparation only.** Reuse 2C PostgreSQL, `ExecutionContext`, leases, immutable evidence and reservations. Preserve four distinct model-powered specialists with Python-enforced role allowlists, genuine LangGraph routing and a single bounded follow-up/recheck. Support and repository work remain independent; reproduction receives both handoffs. One HTTP step invokes one bounded specialist. The custom engine performs one model turn; an approved ReAct engine may perform multiple reserved model/tool turns within the same request deadline. Each response permits at most three fully validated business-tool actions or one typed final submission. PostgreSQL evidence and receipts govern continuation; uncertain external actions are never replayed automatically. A safe yield ends the receipt with the stage incomplete; subsequent requests reconstruct owned evidence rather than checkpoint native messages. Persist concise progress and step receipts in existing state JSON; no second ledger/checkpointer, background worker or in-memory durability. Phase 5 integrated Verifier and recheck alongside locally gated Support/Repository/Reproduction; all four native roles remain local-only. Phase 6 prepares bounded evaluation through that infrastructure; no production ReAct or mapping writes are activated.
- The centralized Gemini/LiteLLM adapter uses environment-only selection. The custom path retains native typed proposals and explicit `MODEL_ACTION_MODE=json` for incompatible gateways; the gated ReAct path uses approved native business tools and specialized final findings through `create_agent`. Both retain the same factory, strict validation, role permissions and reservations; never silently change provider, engine or calling mode. Reserve before every provider call, disable SDK retries and framework output repairs, preserve nullable observed token counts and never persist raw response thoughts/signatures. Missing selected credentials fail closed on AI execution without breaking health/checkout.
- Verification findings are advisory. Its final `replay_request` is explicitly model-selected and dispatched through the same budgeted context. Only the host checks the actual HTTP response, immutable provenance, approved/effective/scoped policy sections, equivalent earlier-release comparison and original/replay agreement. The oracle remains outside all model tools/context. A supported code location must resolve to recorded SHA-pinned source; causation remains suspected or unknown. Persist a review draft only after the host assertion; approval/rejection requires the owner's cookie and same origin.
- Do not edit applied migrations 001/002, historical checkout modules, oracle, manifest or tags. Preserve prior functionality. No external issue writes, frontend, hosted provisioning, commit/push/deploy or 3B. Run full regression, real isolated PostgreSQL/concurrency tests, lint/format/dependency checks, both import layouts and Git-free export checks. Phase 6 preparation prohibits paid integration calls even when credentials exist; live evaluation requires explicit authorization of a bounded run. Preserve the historical Phase 5 report and record preparation results in `docs/REACT_PHASE_6_PREPARATION.md`. Stop for review.
- Deferred: test lexical paraphrases such as "double charged" during Milestone 3 integration; lexical search has no stemming/semantic recall. Consider capture/authorization amount semantics in a later validation pass. The verifier must independently challenge and replay evidence; real agents select tools and revise hypotheses from observations. Do not redesign search/payment rules in 3A. Refresh active milestone-status wording after human commits without rewriting historical reports.
