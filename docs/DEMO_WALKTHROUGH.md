# SupportBridge website walkthrough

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
