# SupportBridge website walkthrough

SupportBridge helps commerce support and engineering teams investigate customer
complaints using support evidence, pinned GitHub source and real checkout HTTP
experiments. Four AI specialists produce findings; deterministic Python checks
validate the evidence before a human can approve an internal engineering case.

## The synthetic SAVE15 scenario

Ticket `TKT-1001` reports an unexpectedly high checkout total after SAVE15 and a
possible duplicate payment. Its $110 merchandise subtotal and 15% discount should
produce **$93.50 with free shipping**: approved policy bases the $100 shipping
threshold on the original subtotal. The deliberately introduced v1.1 regression
checks the discounted subtotal instead, adds $7.50 shipping and quotes **$101.00**;
v1.0 quotes $93.50. The payment ledger records one authorization and one linked
capture. The alleged duplicate bank charge remains unverified.

Tickets, policies, payment events and checkout are synthetic; versioned source is
read from pinned GitHub commits. Conclusions are not prewritten: agents choose
retrievals, source comparisons and HTTP experiments. No real customer data or
payments are involved. Inspect the evidence recorded in your own run rather than
assuming it follows the same sequence or reaches the same result.

## Start in your own browser

[Open SupportBridge](https://supportbridge-agentathon.vercel.app/). No account
registration is required; an anonymous session owns your investigations. Continue
in the same browser session to resume your work. Copying an investigation URL to
another anonymous session does not grant access. Sessions expire (default eight
hours; configuration may differ), and a new session does not inherit old records.

Execution depends on the server-side `AI_RUNS_ENABLED` flag, valid hosted
authorization and available quota. New investigations default to **15 model
reservations and eight checkout attempts**; each run displays its captured limits.
Per-session and global limits apply. If a restriction is reported, inspect the
status instead of repeatedly submitting or advancing runs.

## Run and inspect an investigation

This is a self-service guide, not a promise of a two-to-three-minute execution.
Model latency and the chosen investigation steps affect duration.

1. **Create the investigation.** Keep the prefilled SAVE15 complaint and ticket
   `TKT-1001`, then select **Create investigation**. Creation does not call a model.
2. **Advance the specialists.** Repeatedly select **Advance one step** when enabled,
   wait for the response and inspect activity before continuing. Some stages need
   another step. Support separates the reported claims and retrieves
   policies/payment events; Repository independently compares pinned source and
   history. LangGraph passes structured findings and evidence between stages.
3. **Inspect Reproduction's experiments.** It builds on both handoffs to choose
   checkout inputs and releases. Open the original HTTP requests/responses and
   compare equivalent inputs across releases. The example discrepancy is $7.50;
   a quote difference alone does not prove a policy violation or a second capture.
   Source file/line references remain suspected causes.
4. **Distinguish the two verification layers.** The LLM Evidence Verifier reviews
   original evidence and policies independently, challenges claims and selects a
   fresh replay. Python executes that selected final HTTP request, then checks
   policy applicability, citations, provenance, expected cents and replay identity
   using deterministic rules and the independent oracle. Read the host outcome,
   which can differ from the model's recommendation. If a targeted follow-up is
   requested, inspect it in activity and continue only when eligible.
5. **Review the engineering handoff.** For a verified regression awaiting review,
   inspect the readable summary, supporting evidence and remaining uncertainties.
   Expand **Technical details / Raw evidence** for the recorded payload. Approve
   or reject explicitly after review; the decision is final. Approval saves one
   internal synthetic engineering case, not a GitHub/Jira ticket. The
   duplicate-payment allegation remains unverified.

Refreshing only reads persisted state. If a step is slow, wait and inspect
refreshed activity. Uncertain actions are not automatically retried; follow the
recovery controls and retain the same session. Inconclusive findings are valid
when evidence is insufficient. No presentation, recording or screenshots are
required to evaluate the website.

## Completed hosted acceptance

The participant confirmed a hosted production investigation, reported 2026-11-30:
all four ReAct specialists completed through LiteLLM Sonnet 5.5, using nine of its
then-captured **ten model reservations** and four of eight checkout attempts. It
recorded 36 evidence records and 122 activity events. Independent host checks
accepted the selected fresh replay and `verified_regression`; human approval
saved one internal case and completed the investigation. New investigations now
default to 15 calls; existing runs retain their original limits. This historical
result is not a guarantee for every run, and its private record cannot be reopened
by another anonymous session.
