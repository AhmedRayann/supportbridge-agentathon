"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { api } from "@/lib/investigation-api";
import type { Evidence } from "@/lib/investigation-types";
import {
  activeLease,
  humanize,
  terminal,
  text,
} from "@/lib/investigation-view";
import { useInvestigation } from "@/lib/use-investigation";
import {
  ActivityTimeline,
  AgentPipeline,
  Badge,
  BudgetStrip,
  CheckoutComparison,
  Empty,
  EvidenceRecord,
  Handoffs,
  VerificationPanel,
} from "./investigation-views";

export default function InvestigationWorkspace({ id }: { id: string }) {
  const run = useInvestigation(id);
  const { investigation: i, events } = run;
  const [tab, setTab] = useState("overview");
  const [evidence, setEvidence] = useState<Record<string, Evidence>>({});
  const [quoteError, setQuoteError] = useState("");
  const [selected, setSelected] = useState<string | null>(null);
  const [evidenceError, setEvidenceError] = useState("");
  const [recoveryCheck, setRecoveryCheck] = useState(false);
  const fetchingQuotes = useRef(new Set<string>());
  const cache = useRef<Record<string, Evidence>>({});
  const dialog = useRef<HTMLDialogElement>(null);
  const quoteIds = useMemo(
    () =>
      events
        .filter(
          (e) =>
            e.event_type === "evidence_recorded" &&
            e.payload.category === "checkout_observation",
        )
        .flatMap((e) => e.evidence_ids),
    [events],
  );
  const preloadIds = useMemo(
    () => [
      ...new Set([
        ...quoteIds,
        ...events
          .filter(
            (e) =>
              e.event_type === "evidence_recorded" &&
              e.payload.category === "support_ticket",
          )
          .flatMap((e) => e.evidence_ids)
          .slice(0, 10),
      ]),
    ],
    [quoteIds, events],
  );
  const evidenceIds = useMemo(
    () => [
      ...new Set([
        ...events.flatMap((e) => e.evidence_ids),
        ...Object.values(i?.state.stage_outputs || {}).flatMap(
          (s) => s?.evidence_ids || [],
        ),
      ]),
    ],
    [events, i?.state.stage_outputs],
  );
  const fetchEvidence = useCallback(
    async (uuid: string) => {
      if (cache.current[uuid]) return cache.current[uuid];
      const result = await api.evidence(id, uuid);
      cache.current[uuid] = result;
      setEvidence((old) => ({ ...old, [uuid]: result }));
      return result;
    },
    [id],
  );
  useEffect(() => {
    const pending = preloadIds
      .filter(
        (uuid) => !cache.current[uuid] && !fetchingQuotes.current.has(uuid),
      )
      .slice(0, 18);
    if (!pending.length) return;
    pending.forEach((uuid) => fetchingQuotes.current.add(uuid));
    void (async () => {
      for (let n = 0; n < pending.length; n += 2) {
        const results = await Promise.allSettled(
          pending.slice(n, n + 2).map(fetchEvidence),
        );
        if (results.some((r) => r.status === "rejected"))
          setQuoteError(
            "Some original records could not be loaded. Open their evidence IDs to retry a read.",
          );
      }
    })();
  }, [preloadIds, fetchEvidence]);
  useEffect(() => {
    if (!selected) return;
    let active = true;
    if (!dialog.current?.open) dialog.current?.showModal();
    void fetchEvidence(selected).catch((e) => {
      if (active)
        setEvidenceError(
          e instanceof Error ? e.message : "Evidence unavailable.",
        );
    });
    return () => {
      active = false;
    };
  }, [selected, fetchEvidence]);
  function closeEvidence() {
    dialog.current?.close();
    setSelected(null);
  }
  function selectEvidence(uuid: string) {
    setEvidenceError("");
    setSelected(uuid);
  }

  if (!i)
    return (
      <main id="main" className="workspace">
        <div className="page-intro">
          <span className="eyebrow">INVESTIGATION WORKSPACE</span>
          <h1>
            {run.loading
              ? "Opening investigation…"
              : "Investigation unavailable"}
          </h1>
        </div>
        {run.loading ? (
          <div className="loading-panel" role="status">
            <span className="loader" />
            Reading session-owned state…
          </div>
        ) : (
          <div className="notice danger" role="alert">
            <p>{run.error}</p>
            <div className="button-row">
              <button
                className="button secondary"
                onClick={() => void run.refresh()}
              >
                Retry read
              </button>
              <Link className="button secondary" href="/">
                Back to investigations
              </Link>
            </div>
          </div>
        )}
      </main>
    );
  const evidenceList = Object.values(evidence);
  const quoteLoading = !quoteError && quoteIds.some((uuid) => !evidence[uuid]);
  const ticket = evidenceList.find(
    (e) => e.category === "support_ticket" && e.source_id === i.ticket_id,
  );
  const orderEvent = events.find(
    (e) =>
      e.tool_name === "get_order_payment_events" &&
      e.event_type === "tool_arguments",
  );
  const order =
    text(ticket?.payload.order_id) || text(orderEvent?.payload.order_id);
  const leaseActive = activeLease(i);
  const budgetAvailable = i.model_call_count < i.model_call_limit;
  return (
    <main id="main" className="workspace">
      <div className="page-intro workspace-intro">
        <div>
          <Link className="back-link" href="/">
            ← Investigations
          </Link>
          <div className="heading-row">
            <h1>Checkout investigation</h1>
            <Badge
              tone={i.status === "awaiting_review" ? "success" : "neutral"}
            >
              {humanize(i.status)}
            </Badge>
          </div>
          <p className="muted mono">{i.id}</p>
        </div>
        <div className="button-row">
          <button
            className="button secondary"
            onClick={() => void run.refresh()}
            disabled={run.busy}
          >
            ↻ Refresh state
          </button>
          <button
            className="button primary"
            disabled={
              run.busy ||
              run.blocked ||
              !run.fresh ||
              terminal(i) ||
              leaseActive ||
              !budgetAvailable
            }
            onClick={() => void run.advance()}
          >
            {run.busy ? "Awaiting backend…" : "Advance one step"}
            <span aria-hidden="true">→</span>
          </button>
        </div>
      </div>
      <p className="execution-note">
        Each advance may make paid model calls within the captured budget. State
        refreshes only read data. No step runs automatically.
      </p>
      {run.error && (
        <div className="notice danger" role="alert">
          {run.error} Last loaded evidence remains visible; execution controls
          require a successful refresh.
        </div>
      )}
      {run.notice && (
        <div className="notice info" role="status">
          {run.notice}
        </div>
      )}
      {run.blocked && (
        <div className="notice warning">
          <strong>Uncertain or interrupted execution</strong>
          <p>
            Inspect the activity and consumed budgets. No request will be
            retried automatically. An active lease must expire before a new
            attempt.
          </p>
          {!leaseActive && run.fresh && !run.busy && !terminal(i) && (
            <>
              <label className="check-label">
                <input
                  type="checkbox"
                  checked={recoveryCheck}
                  onChange={(e) => setRecoveryCheck(e.target.checked)}
                />
                I inspected the persisted activity and accept a new bounded
                attempt without replaying uncertain actions.
              </label>
              <button
                className="button secondary"
                disabled={!recoveryCheck}
                onClick={() => {
                  run.acknowledgeRecovery();
                  setRecoveryCheck(false);
                }}
              >
                Enable a new attempt
              </button>
            </>
          )}
        </div>
      )}
      {!budgetAvailable && !terminal(i) && (
        <div className="notice warning">
          The shared model-call budget is exhausted. Evidence remains available;
          no further model step is enabled.
        </div>
      )}
      <section className="complaint-card">
        <div className="complaint-icon" aria-hidden="true">
          “
        </div>
        <div>
          <div className="panel-heading">
            <span className="eyebrow">CUSTOMER-REPORTED SYMPTOM</span>
            <Badge>Allegation · not a finding</Badge>
          </div>
          <p>{i.complaint}</p>
          <div className="case-meta">
            <span>
              Ticket <strong>{i.ticket_id || "Not supplied"}</strong>
            </span>
            <span>
              Order <strong>{order || "Not retrieved"}</strong>
            </span>
            <span>
              Affected release{" "}
              <strong>
                {text(ticket?.payload.reported_release) ||
                  "See reported complaint"}
              </strong>
            </span>
          </div>
        </div>
      </section>
      <BudgetStrip investigation={i} events={events} />
      <AgentPipeline investigation={i} events={events} />
      <nav className="workspace-tabs" aria-label="Investigation sections">
        {["overview", "activity", "evidence", "review"].map((name) => (
          <button
            key={name}
            className={tab === name ? "active" : ""}
            aria-current={tab === name ? "page" : undefined}
            onClick={() => setTab(name)}
          >
            {name === "review" ? "Verification & review" : humanize(name)}
            {name === "evidence" && <span>{evidenceIds.length}</span>}
          </button>
        ))}
      </nav>
      {tab === "overview" && (
        <div className="workspace-columns">
          <div className="main-column">
            <CheckoutComparison
              evidence={evidenceList}
              onSelect={selectEvidence}
              pending={quoteLoading}
            />
            {quoteError && (
              <p className="notice warning" role="alert">
                {quoteError}
              </p>
            )}
            <Handoffs investigation={i} onSelect={selectEvidence} />
            <VerificationPanel
              investigation={i}
              review={run.review}
              busy={run.busy}
              authorized={run.fresh}
              onSelect={selectEvidence}
              onDecide={run.decide}
            />
          </div>
          <ActivityTimeline
            events={events}
            onSelect={selectEvidence}
            more={run.more}
            refresh={() => void run.refresh()}
          />
        </div>
      )}
      {tab === "activity" && (
        <ActivityTimeline
          events={events}
          onSelect={selectEvidence}
          more={run.more}
          refresh={() => void run.refresh()}
        />
      )}
      {tab === "evidence" && (
        <section className="panel">
          <div className="panel-heading">
            <h2>Evidence explorer</h2>
            <Badge>{evidenceIds.length} recorded references</Badge>
          </div>
          <p className="muted">
            Original owned records. Source IDs identify business records;
            evidence UUIDs identify immutable investigation citations.
          </p>
          {!evidenceIds.length && (
            <Empty
              title="No evidence recorded"
              description="Evidence is retrieved through the real specialist tools."
            />
          )}
          <div className="evidence-grid">
            {evidenceIds.map((uuid) => {
              const event = events.find(
                (e) =>
                  e.event_type === "evidence_recorded" &&
                  e.evidence_ids.includes(uuid),
              );
              return (
                <button
                  className="evidence-item"
                  key={uuid}
                  onClick={() => selectEvidence(uuid)}
                >
                  <span className="eyebrow">
                    {humanize(
                      evidence[uuid]?.category ||
                        text(event?.payload.category) ||
                        "recorded citation",
                    )}
                  </span>
                  <strong>
                    {evidence[uuid]?.source_id || "Inspect original record"}
                  </strong>
                  <span className="mono">{uuid}</span>
                  <span className="source-link">Open evidence ↗</span>
                </button>
              );
            })}
          </div>
        </section>
      )}
      {tab === "review" && (
        <VerificationPanel
          investigation={i}
          review={run.review}
          busy={run.busy}
          authorized={run.fresh}
          onSelect={selectEvidence}
          onDecide={run.decide}
        />
      )}
      <dialog
        className="evidence-dialog"
        ref={dialog}
        onCancel={closeEvidence}
        aria-labelledby="evidence-dialog-title"
      >
        <div className="drawer-heading">
          <div>
            <span className="eyebrow">EVIDENCE EXPLORER</span>
            <h2 id="evidence-dialog-title">Original recorded evidence</h2>
          </div>
          <button
            className="icon-button"
            aria-label="Close evidence"
            onClick={closeEvidence}
          >
            ×
          </button>
        </div>
        {selected &&
          (evidence[selected] ? (
            <EvidenceRecord key={selected} evidence={evidence[selected]} />
          ) : evidenceError ? (
            <div className="notice danger" role="alert">
              {evidenceError}
              <button
                className="button secondary"
                onClick={() => {
                  setEvidenceError("");
                  void fetchEvidence(selected).catch((e) =>
                    setEvidenceError(
                      e instanceof Error ? e.message : "Evidence unavailable.",
                    ),
                  );
                }}
              >
                Retry evidence read
              </button>
            </div>
          ) : (
            <div role="status" className="loading-panel">
              Loading original evidence…
            </div>
          ))}
      </dialog>
    </main>
  );
}
