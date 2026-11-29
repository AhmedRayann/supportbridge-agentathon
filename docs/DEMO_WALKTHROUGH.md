# SupportBridge demo and submission checklist

## 30-second pitch

Commerce support teams often receive a vague checkout complaint, while engineering
needs reproducible inputs, relevant policy and defensible source evidence.
SupportBridge gives four autonomous specialists those bounded investigative tools,
then independently verifies their findings and asks a human to approve the
engineering handoff. The demo uses synthetic customers and checkout releases;
GitHub reads, HTTP experiments and PostgreSQL persistence are real.

## Demonstration access

[Open the public workspace](https://supportbridge-agentathon.vercel.app/).
**Paid AI is currently disabled by the owner. Do not start or advance a new run
for this walkthrough.** Use the already-completed investigation in its original,
authorized browser session. An investigation URL is not a shareable credential;
private/incognito browsers and judges cannot inherit ownership. Sessions expire
(default eight hours; actual configuration may differ). A fresh anonymous session
does not recover the old investigation.

The participant confirmed this accepted hosted run, reported 2026-11-30:

- Investigation: `baeb885a-4be1-4107-84df-ca4e810175dc`
- Internal case: `68a6c45f-b50d-4c59-a3a9-405c55358f92`
- Four specialists; 9/10 model reservations; 4/8 checkout attempts.
- 36 evidence records; 122 activity events; accepted fresh replay.
- Host `verified_regression`; human approval saved the case; status `completed`.

These are participant-confirmed results, not a claim that anonymous public readers
can retrieve that record. While authorized access remains available, the owner
should capture a short genuine screen recording and sanitized screenshots of the
trace, original responses, host verdict and saved case. Never include cookies,
authorization headers, keys, database URLs or browser developer-tool secrets.
Use those authentic captures if the session expires or calls are slow; label them
as a recorded run. Controlled test fixtures are not production proof. No public
case-sharing/recovery feature is implemented.

## Two-to-three-minute walkthrough

1. **0:00–0:25 — Customer problem.** Show the public landing page and short SAVE15
   complaint. The demo remains associated with synthetic ticket `TKT-1001`.
   Explain the target users: support escalation and commerce engineering teams.
2. **0:25–1:00 — Four investigators.** In the authorized completed record or its
   recording, open the activity trace. Show the actual chosen tools/arguments:
   Support reads ticket/payment/policy evidence; Repository reads pinned releases,
   source and comparisons. Each model chooses its actions; the coordinator only
   controls prerequisites, permissions and stage transitions.
3. **1:00–1:35 — Reproduce, then inspect.** Show the original checkout HTTP records,
   not just a model explanation. For the reported $110 merchandise subtotal with
   15% discount, the policy expectation is $93.50 and no shipping. The v1.0 quote
   matches; v1.1 quotes $101.00 with $7.50 shipping. This is a quoted-price
   regression, not evidence of a second payment capture. Open the pinned source
   comparison and describe the location as a suspected cause.
4. **1:35–2:10 — Independent verification.** Show the Verifier's policy citations
   and explicitly selected fresh replay, then the deterministic host outcome.
   Policy applicability, ownership, provenance, expected cents and replay identity
   are checked in Python. A convincing model verdict alone is insufficient.
5. **2:10–2:45 — Human handoff.** Open the readable engineering summary: reported
   problem, expected/actual values, scope, source, evidence and uncertainties.
   Expand **Technical details / Raw evidence** to show the unchanged payload.
   Point to the existing human decision and saved internal case. Do not approve
   again or claim a GitHub/Jira issue was created. Close with observed usage and
   the limit that the duplicate-payment allegation remains unverified.

If only the public page is available, show the architecture and authentic recording
instead of claiming that a judge can reopen the private completed investigation.
Re-enabling paid execution requires a separate owner decision, remaining gateway
budget and a bounded acceptance plan; it is outside this release.

## Technical questions

| Question | Short answer |
| --- | --- |
| Are the agents autonomous? | Four `create_agent` specialists select tools and arguments from observations. A deterministic LangGraph coordinator controls lifecycle, not investigative answers. |
| Why not trust the final LLM? | The host checks independent policy calculations, citations, provenance and the selected fresh HTTP replay before accepting a verdict. |
| Can an agent change code or pay money? | No. Repository access is allowlisted/read-only; checkout is a synthetic quote API with one approved target. |
| How does it survive serverless requests? | Neon holds evidence, state, fenced leases, receipts and reservations. Safe yields reconstruct context on later steps. Unknown calls remain consumed; no hidden retries. |
| What are the limits? | Ten shared model calls by default, host-configurable up to twenty; eight checkout attempts across reproduction, follow-up and replay. |
| Why two evidence entries for one tool? | The execution envelope and structured observation retain different immutable UUIDs. The explorer separates them; they are not two experiment attempts. |
| What did approval do? | Saved one internal synthetic engineering case with an audit trail, not an external issue or patch. |
| What remains unproven? | Duplicate-payment capture, general client-repository support, broad model reliability and independently proven source causation. |
| What if a judge has no session? | The homepage and docs are public. The owner presents an authentic authorized capture; there is no authentication bypass or public case-sharing feature. |

## Final submission checklist

The [official submission form](https://ssi-ai-hackathon.vercel.app/submit), checked
on 2026-11-30, lists a deadline of **Monday, November 30, 2026, 2:00 PM PKT**.
Recheck the portal for updates. The owner must submit and verify confirmation;
this repository release does not submit an entry.

- [ ] Public canonical app: `https://supportbridge-agentathon.vercel.app/`.
      Check it in a private window; confirm health, session bootstrap, assets and
      mobile layout without triggering paid work.
- [ ] Public source: `https://github.com/AhmedRayann/supportbridge-agentathon`.
      Confirm the final release SHA, build success, README and architecture diagram.
- [ ] Registered company email, project name and the appropriate use-case choice
      entered by the owner. Supply repository URL, canonical live URL and a
      **30–600 character** project summary.
- [ ] Be explicit about the demonstration limitation: the portal asks entrants to
      exercise the main feature end to end in a private window. While AI is paused,
      a fresh visitor cannot execute that workflow. The owner must decide how to
      satisfy that expectation; do not claim the paused demo meets it automatically.
- [ ] Have an authentic authorized recording/screenshots ready for the completed
      run and its human-approved case. These are helpful presentation backups,
      not an invented competition requirement or an authentication substitute.
- [ ] Keep keys server-side, environment files and live artifacts out of Git;
      preserve verified database TLS, origin checks, session isolation and budgets.
- [ ] Privately check the organizer gateway's **remaining credit/quota** before any
      separately authorized live demo. Run reservation counts are not a monetary
      balance. No remaining gateway budget was inspected for this release.
- [ ] Keep the deployment working until winners are announced, as the form asks.
      Confirm the submitted entry/acknowledgement; latest pre-deadline resubmission
      is evaluated according to the form.

Suggested summary (within the form's length bounds):

> SupportBridge turns a synthetic checkout complaint into an evidence-backed engineering handoff. Four autonomous LangGraph ReAct specialists retrieve support policies, inspect pinned GitHub source, choose real HTTP experiments and independently verify a fresh replay. A deterministic host checks the result before human approval saves an internal case.

See [architecture](ARCHITECTURE.md) and [setup/configuration](../README.md).
