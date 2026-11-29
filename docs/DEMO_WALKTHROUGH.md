# SupportBridge demo and submission checklist

## 30-second pitch

Commerce support teams often receive a vague checkout complaint, while engineering
needs reproducible inputs, relevant policy and defensible source evidence.
SupportBridge gives four autonomous specialists those bounded investigative tools,
then independently verifies their findings and asks a human to approve the
engineering handoff. The demo uses synthetic customers and checkout releases;
GitHub reads, HTTP experiments and PostgreSQL persistence are real.

## Evaluate the live website

[Open SupportBridge](https://supportbridge-agentathon.vercel.app/) in your own
browser. No account registration is required; the application creates an anonymous
session that owns your investigations. Keep using that browser session to resume
your work. Private investigations cannot be shared by copying their URL to
another anonymous session. Sessions expire (default eight hours; configuration
may differ); a new session does not inherit previous records.

AI execution is controlled by the server-side `AI_RUNS_ENABLED` flag. When enabled
with valid hosted authorization, visitors can initiate bounded investigations.
Session ownership, per-session quotas and global limits apply. This guide does not
assert a current live flag value. If a limit or execution restriction is reported,
read the displayed status instead of repeatedly submitting or advancing runs.

## Two-to-three-minute product walkthrough

This is a guide to inspecting the interface, not a guaranteed model execution
time. Judges can perform the workflow themselves; no owner presentation or
recording is required.

1. **Start with the complaint.** Use the prefilled SAVE15 complaint and its
   associated synthetic ticket `TKT-1001`. Select **Create investigation**.
   Creation does not call a model.
2. **Advance and inspect.** Select **Advance one step**, wait for the response and
   inspect persisted activity before continuing. Support retrieves ticket, payment
   and policy evidence. Repository independently reads pinned releases, source
   and comparisons. The actual tools and arguments depend on model decisions.
3. **Inspect checkout evidence.** Reproduction chooses HTTP experiments based on
   those handoffs. Open original request/response records, not just summaries.
   In the accepted regression case, a $110 subtotal with 15% discount produced
   $93.50 in v1.0 and $101.00 in v1.1, including a $7.50 delivery charge. Use the
   observations actually recorded in your run; do not assume every run follows
   the same sequence or reaches the same conclusion. A quote does not prove a
   second payment capture. Source locations remain suspected causes.
4. **Check independent verification.** Advance when eligible to let the Verifier
   inspect original evidence and policy and select a fresh replay. The host checks
   policy applicability, citations, provenance, expected cents and replay identity.
   Read the host outcome even if it differs from the model's recommendation.
5. **Review the handoff.** For a verified regression awaiting review, inspect the
   readable engineering summary and expand **Technical details / Raw evidence**
   if needed. Approve or reject explicitly after reviewing the evidence; the
   decision is final. Approval saves one internal synthetic case, not a GitHub or
   Jira issue. Inspect remaining uncertainties and recorded resource usage.

Refreshing reads persisted state without initiating a model call. If a step is
slow, wait and inspect refreshed activity. Interrupted or uncertain actions are
not automatically retried; follow the displayed recovery controls and retain the
same session. An inconclusive outcome is valid when evidence is insufficient.
Optional screenshots or recordings can supplement a submission, but are not a
prerequisite for evaluating the website. Never publish credentials or cookies.

## Completed hosted acceptance

The participant confirmed a hosted production investigation, reported 2026-11-30:
all four ReAct specialists completed using LiteLLM Sonnet 5.5, consuming nine of
ten model reservations and four of eight checkout attempts. It recorded 36
evidence records and 122 activity events. Independent host verification accepted
the selected fresh replay and `verified_regression`; human approval saved one
internal engineering case and completed the investigation. These are results of
that accepted run, not a guarantee for every invocation. Its private record is
not a public sample investigation that another anonymous session can reopen.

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
| What if a judge has no session? | The website bootstraps an anonymous session. With AI enabled and valid hosted authorization, judges can create and advance their own bounded investigation within quotas. Existing private cases remain isolated. |

## Final submission checklist

The [official submission form](https://ssi-ai-hackathon.vercel.app/submit), checked
on 2026-11-30, lists a deadline of **Monday, November 30, 2026, 2:00 PM PKT**.
Recheck the portal for updates. The owner must submit and verify confirmation;
this repository release does not submit an entry.

- [ ] Public canonical app: `https://supportbridge-agentathon.vercel.app/`.
      Check it in a private window; confirm health, session bootstrap, assets and
      mobile layout. A live end-to-end investigation consumes model and experiment
      budgets; keep administrative smoke checks separate from that evaluation.
- [ ] Public source: `https://github.com/AhmedRayann/supportbridge-agentathon`.
      Confirm the final release SHA, build success, README and architecture diagram.
- [ ] Registered company email, project name and the appropriate use-case choice
      entered by the owner. Supply repository URL, canonical live URL and a
      **30–600 character** project summary.
- [ ] Confirm the intended server-side execution configuration and available quota
      through authorized operational access. Repository defaults do not establish
      live settings. Exercise the main feature in a fresh private window, as the
      portal asks, within the configured model, experiment and admission limits.
- [ ] Ensure judges can follow the website walkthrough independently. An optional
      genuine recording can supplement the entry; it is not required by this guide
      and does not grant access to an existing private investigation.
- [ ] Keep keys server-side, environment files and live artifacts out of Git;
      preserve verified database TLS, origin checks, session isolation and budgets.
- [ ] Privately check the organizer gateway's **remaining credit/quota** before any
      bounded live evaluation. Run reservation counts are not a monetary balance.
      No remaining gateway budget was inspected for this documentation update.
- [ ] Keep the deployment working until winners are announced, as the form asks.
      Confirm the submitted entry/acknowledgement; latest pre-deadline resubmission
      is evaluated according to the form.

Suggested summary (within the form's length bounds):

> SupportBridge turns a synthetic checkout complaint into an evidence-backed engineering handoff. Four autonomous LangGraph ReAct specialists retrieve support policies, inspect pinned GitHub source, choose real HTTP experiments and independently verify a fresh replay. A deterministic host checks the result before human approval saves an internal case.

See [architecture](ARCHITECTURE.md) and [setup/configuration](DEVELOPMENT.md).
