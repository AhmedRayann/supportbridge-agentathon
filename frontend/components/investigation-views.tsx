"use client";

import { useState } from "react";
import type {
  ActivityEvent,
  Data,
  Evidence,
  Investigation,
  Review,
  Role,
} from "@/lib/investigation-types";
import { roleNames } from "@/lib/investigation-types";
import {
  canReview,
  humanize,
  money,
  quoteFrom,
  record,
  roleFor,
  safeSourceURL,
  stageState,
  strings,
  text,
  usage,
} from "@/lib/investigation-view";

export function Badge({
  children,
  tone = "neutral",
}: {
  children: React.ReactNode;
  tone?: string;
}) {
  return <span className={`badge ${tone}`}>{children}</span>;
}
export function JsonView({
  value,
  label = "Original recorded JSON",
}: {
  value: unknown;
  label?: string;
}) {
  const [all, setAll] = useState(false);
  const raw = JSON.stringify(value, null, 2) ?? "null";
  return (
    <details className="json-details">
      <summary>{label}</summary>
      <pre>{all ? raw : raw.slice(0, 16000)}</pre>
      {raw.length > 16000 && !all && (
        <button className="text-button" onClick={() => setAll(true)}>
          Show full record ({raw.length.toLocaleString()} characters)
        </button>
      )}
    </details>
  );
}
export function EvidenceLinks({
  ids,
  onSelect,
}: {
  ids: string[];
  onSelect: (id: string) => void;
}) {
  return (
    <div className="citation-links">
      {ids.map((id) => (
        <button
          className="citation mono"
          key={id}
          title={id}
          onClick={() => onSelect(id)}
        >
          ↗ {id.slice(0, 8)}
        </button>
      ))}
    </div>
  );
}
export function AgentPipeline({
  investigation: i,
  events,
}: {
  investigation: Investigation;
  events: ActivityEvent[];
}) {
  const roles: Role[] = [
    "support",
    "repository",
    "reproduction",
    "verification",
  ];
  return (
    <section aria-labelledby="pipeline-title">
      <div className="section-heading">
        <h2 id="pipeline-title">Investigation team</h2>
        <span className="muted">4 specialists · 1 evidence ledger</span>
      </div>
      <div className="agent-grid">
        {roles.map((role, index) => {
          const state = stageState(i, role, events);
          const alternate =
            role === "reproduction"
              ? "follow_up"
              : role === "verification"
                ? "verification_recheck"
                : role;
          const progress =
            i.state.public_updates[alternate] || i.state.public_updates[role];
          return (
            <article
              key={role}
              className={`agent-card ${state.replaceAll(" ", "-")}`}
            >
              <div className="agent-top">
                <span className="agent-symbol" aria-hidden="true">
                  {["◷", "⌘", "⇄", "◇"][index]}
                </span>
                <span
                  className={`state-dot ${state.replaceAll(" ", "-")}`}
                  aria-hidden="true"
                />
              </div>
              <h3>{roleNames[role]}</h3>
              <Badge
                tone={
                  state === "completed"
                    ? "success"
                    : ["interrupted", "failed"].includes(state)
                      ? "danger"
                      : state === "in progress"
                        ? "info"
                        : "neutral"
                }
              >
                {humanize(state)}
              </Badge>
              <p>
                {progress ||
                  [
                    "Customer symptoms and policy context",
                    "Pinned source and release history",
                    "Evidence-driven checkout experiments",
                    "Independent challenge and fresh replay",
                  ][index]}
              </p>
            </article>
          );
        })}
      </div>
      <p className="section-footnote">
        Statuses reflect persisted stage receipts and events. A completed
        handoff is not a verified verdict.
      </p>
    </section>
  );
}

export function BudgetStrip({
  investigation: i,
  events,
}: {
  investigation: Investigation;
  events: ActivityEvent[];
}) {
  const tokens = usage(events, i.model_call_count);
  const resultDuration = i.state.result?.duration_ms;
  const elapsed =
    typeof resultDuration === "number"
      ? resultDuration
      : Math.max(0, Date.parse(i.updated_at) - Date.parse(i.created_at));
  return (
    <section className="budget-strip" aria-label="Recorded resource usage">
      <div>
        <span>Model reservations</span>
        <strong>
          {i.model_call_count}
          <small> / {i.model_call_limit}</small>
        </strong>
      </div>
      <div>
        <span>Checkout attempts</span>
        <strong>
          {i.experiment_count}
          <small> / {i.experiment_limit}</small>
        </strong>
      </div>
      <div>
        <span>Reported input / output tokens</span>
        <strong className="token-value">
          {tokens.input.toLocaleString()} / {tokens.output.toLocaleString()}
        </strong>
        <small>
          {tokens.unknown
            ? "Partial totals · remaining usage unknown"
            : "Observed counts only · no cost estimate"}
        </small>
      </div>
      <div>
        <span>
          {typeof resultDuration === "number"
            ? "Host-recorded duration"
            : "Created → last update"}
        </span>
        <strong>
          {Number.isFinite(elapsed)
            ? `${(elapsed / 1000).toFixed(1)}s`
            : "Unknown"}
        </strong>
        <small>Wall time, includes pauses</small>
      </div>
    </section>
  );
}

export function Handoffs({
  investigation: i,
  onSelect,
}: {
  investigation: Investigation;
  onSelect: (id: string) => void;
}) {
  const entries = Object.entries(i.state.stage_outputs);
  return (
    <section className="panel" aria-labelledby="handoffs-title">
      <div className="panel-heading">
        <h2 id="handoffs-title">Specialist handoffs</h2>
        <Badge>{entries.length} recorded</Badge>
      </div>
      {!entries.length && (
        <Empty
          title="No handoff yet"
          description="Completed specialist findings will appear here after backend validation."
        />
      )}
      {entries.map(([stage, summary]) => (
        <article className="handoff" key={stage}>
          <div className="panel-heading">
            <h3>{roleNames[roleFor(stage)] || humanize(stage)}</h3>
            <span className="eyebrow">{humanize(stage)}</span>
          </div>
          <p>{summary.explanation}</p>
          {["symptom", "challenge", "next_action"].map(
            (key) =>
              typeof summary.details[key] === "string" && (
                <p key={key}>
                  <strong>{humanize(key)}: </strong>
                  {text(summary.details[key])}
                </p>
              ),
          )}
          {[
            "hypotheses",
            "tested_scope",
            "contradictions",
            "hypothesis_updates",
            "missing_information",
            "limitations",
          ].map(
            (key) =>
              strings(summary.details[key]).length > 0 && (
                <div className="finding-group" key={key}>
                  <h4>
                    {humanize(key)}
                    {key === "hypotheses" ? " · claims to test" : ""}
                  </h4>
                  <ul>
                    {strings(summary.details[key]).map((line, n) => (
                      <li key={n}>{line}</li>
                    ))}
                  </ul>
                </div>
              ),
          )}
          {summary.details.suspected_location && (
            <SourceLocation
              location={record(summary.details.suspected_location)}
              onSelect={onSelect}
            />
          )}
          <EvidenceLinks ids={summary.evidence_ids} onSelect={onSelect} />
        </article>
      ))}
    </section>
  );
}
export function SourceLocation({
  location,
  onSelect,
}: {
  location: Data;
  onSelect: (id: string) => void;
}) {
  const url = safeSourceURL(location.permalink);
  return (
    <div className="source-location">
      <Badge tone="warning">Suspected source · causation unproven</Badge>
      <p className="mono">
        {text(location.path)}:{String(location.start_line)}–
        {String(location.end_line)}
      </p>
      <p className="mono muted">{text(location.commit_sha)}</p>
      {url && (
        <a
          href={url}
          target="_blank"
          rel="noopener noreferrer"
          className="source-link"
        >
          View pinned source ↗
        </a>
      )}
      <p>{text(location.limitation)}</p>
      {typeof location.evidence_id === "string" && (
        <EvidenceLinks ids={[location.evidence_id]} onSelect={onSelect} />
      )}
    </div>
  );
}

const eventLabels: Record<string, string> = {
  investigation_created: "Investigation created",
  stage_started: "Stage started",
  stage_completed: "Stage completed",
  tool_selected: "Tool selected",
  tool_arguments: "Tool arguments recorded",
  tool_result: "Tool result recorded",
  evidence_recorded: "Evidence recorded",
  hypothesis_proposed: "Public update",
  hypothesis_revised: "Hypothesis revised",
  contradiction_observed: "Contradiction observed",
  follow_up_requested: "Follow-up requested",
  verification_challenged: "Verification challenged",
  error: "Execution interrupted",
  budget_exhausted: "Budget exhausted",
  investigation_completed: "Investigation completed",
  review_requested: "Human review requested",
  review_decided: "Human decision recorded",
  usage_reserved: "Usage reserved",
  usage_recorded: "Usage recorded",
};
export function ActivityTimeline({
  events,
  onSelect,
  more,
  refresh,
}: {
  events: ActivityEvent[];
  onSelect: (id: string) => void;
  more: boolean;
  refresh: () => void;
}) {
  const [filter, setFilter] = useState("all");
  const [count, setCount] = useState(60);
  const filtered = events.filter(
    (e) => filter === "all" || roleFor(e.stage || e.actor) === filter,
  );
  const visible = filtered.slice(-count).reverse();
  return (
    <section className="panel activity-panel" aria-labelledby="activity-title">
      <div className="panel-heading">
        <h2 id="activity-title">Activity ledger</h2>
        <Badge>{events.length} events</Badge>
      </div>
      <div className="activity-controls">
        <label className="sr-only" htmlFor="agent-filter">
          Filter activity by agent
        </label>
        <select
          id="agent-filter"
          value={filter}
          onChange={(e) => setFilter(e.target.value)}
        >
          <option value="all">All agents & coordinator</option>
          {Object.entries(roleNames).map(([role, name]) => (
            <option key={role} value={role}>
              {name}
            </option>
          ))}
        </select>
        <span className="muted">Newest first</span>
      </div>
      {visible.length === 0 && (
        <Empty
          title="Waiting for recorded activity"
          description="Advancing a step will record actual actions here. No progress is simulated."
        />
      )}
      <ol className="timeline">
        {visible.map((event) => {
          const detail = [
            "public_update",
            "purpose",
            "hypothesis",
            "contradiction",
            "challenge",
            "request",
            "detail",
            "decision",
            "status",
          ]
            .map((k) => text(event.payload[k]))
            .filter(Boolean)
            .join(" · ");
          return (
            <li
              key={event.id}
              className={event.event_type === "error" ? "event-error" : ""}
            >
              <span className="timeline-marker" aria-hidden="true" />
              <div className="event-meta">
                <strong>
                  {roleNames[roleFor(event.stage || event.actor)] ||
                    humanize(event.actor)}
                </strong>
                <time dateTime={event.created_at}>
                  {new Date(event.created_at).toLocaleTimeString([], {
                    hour: "2-digit",
                    minute: "2-digit",
                    second: "2-digit",
                  })}
                </time>
              </div>
              <h3>
                {eventLabels[event.event_type] || humanize(event.event_type)}
              </h3>
              {event.tool_name && (
                <code className="tool-name">{event.tool_name}</code>
              )}
              {detail && <p>{detail}</p>}
              {event.event_type === "tool_arguments" && (
                <pre className="arguments">
                  {JSON.stringify(event.payload, null, 2)}
                </pre>
              )}
              {["usage_recorded", "usage_reserved"].includes(
                event.event_type,
              ) && (
                <p className="muted">
                  {text(event.payload.kind)}
                  {event.payload.ordinal ? ` #${event.payload.ordinal}` : ""}
                  {event.event_type === "usage_recorded"
                    ? ` · ${text(event.payload.outcome)} · input ${event.payload.input_tokens ?? "unknown"}, output ${event.payload.output_tokens ?? "unknown"}`
                    : " · consumed slot"}
                </p>
              )}
              <EvidenceLinks ids={event.evidence_ids} onSelect={onSelect} />
              <details className="event-record">
                <summary>Event #{event.sequence}</summary>
                <pre>{JSON.stringify(event.payload, null, 2)}</pre>
              </details>
            </li>
          );
        })}
      </ol>
      {filtered.length > count && (
        <button
          className="button secondary full"
          onClick={() => setCount((n) => n + 100)}
        >
          Show earlier recorded events
        </button>
      )}
      {more && (
        <button className="button secondary full" onClick={refresh}>
          Read next activity page
        </button>
      )}
    </section>
  );
}

export function CheckoutComparison({
  evidence,
  onSelect,
  pending,
}: {
  evidence: Evidence[];
  onSelect: (id: string) => void;
  pending: boolean;
}) {
  const observations = evidence
    .filter((e) => e.category === "checkout_observation")
    .sort((a, b) => a.recorded_at.localeCompare(b.recorded_at));
  const comparisons = new Map<
    string,
    { subtotal: number; discount: number; totals: Record<string, Set<number>> }
  >();
  for (const observation of observations) {
    const q = quoteFrom(observation);
    if (!q) continue;
    const key = `${q.subtotal_cents}:${q.discount_percent}`;
    const group = comparisons.get(key) || {
      subtotal: q.subtotal_cents,
      discount: q.discount_percent,
      totals: {},
    };
    (group.totals[q.release] ||= new Set()).add(q.total_cents);
    comparisons.set(key, group);
  }
  return (
    <section className="panel" aria-labelledby="checkout-title">
      <div className="panel-heading">
        <h2 id="checkout-title">Checkout observations</h2>
        <Badge tone="info">Recorded HTTP</Badge>
      </div>
      <p className="muted">
        Original responses with the exact inputs tested. Differences alone do
        not establish a policy violation.
      </p>
      {[...comparisons.entries()].map(([key, group]) => {
        if (
          group.totals["v1.0"]?.size !== 1 ||
          group.totals["v1.1"]?.size !== 1
        )
          return null;
        const delta =
          [...group.totals["v1.1"]][0] - [...group.totals["v1.0"]][0];
        return (
          <div className="observed-difference" key={key}>
            <span className="eyebrow">OBSERVED TOTAL DIFFERENCE</span>
            <p>
              For {money(group.subtotal)} / {group.discount}% off, v1.1 returned{" "}
              {delta === 0
                ? "the same total as v1.0"
                : `${money(Math.abs(delta))} ${delta > 0 ? "more" : "less"} than v1.0`}
              . <span className="muted">Not a verification verdict.</span>
            </p>
          </div>
        );
      })}
      {!observations.length && (
        <Empty
          title={
            pending
              ? "Loading recorded experiments…"
              : "No checkout evidence yet"
          }
          description="Prices appear only after real tool executions have been recorded."
        />
      )}
      {observations.length > 0 && (
        <div className="table-scroll">
          <table>
            <thead>
              <tr>
                <th>Release / input</th>
                <th>Discount</th>
                <th>Merchandise</th>
                <th>Shipping</th>
                <th>Total</th>
                <th>Record</th>
              </tr>
            </thead>
            <tbody>
              {observations.map((e) => {
                const quote = quoteFrom(e);
                return quote ? (
                  <tr key={e.id}>
                    <td>
                      <strong>{quote.release}</strong>
                      <small>
                        {money(quote.subtotal_cents)} subtotal ·{" "}
                        {quote.discount_percent}% off
                      </small>
                    </td>
                    <td>−{money(quote.discount_cents)}</td>
                    <td>{money(quote.discounted_subtotal_cents)}</td>
                    <td>{money(quote.shipping_cents)}</td>
                    <td className="total-cell">{money(quote.total_cents)}</td>
                    <td>
                      <button
                        className="citation mono"
                        title={e.id}
                        onClick={() => onSelect(e.id)}
                      >
                        {e.id.slice(0, 8)} ↗
                      </button>
                    </td>
                  </tr>
                ) : (
                  <tr key={e.id}>
                    <td colSpan={5}>
                      Recorded experiment:{" "}
                      {text(e.payload.status) || "response unavailable"} · HTTP{" "}
                      {String(e.payload.http_status ?? "unknown")}. No valid
                      price shown.
                    </td>
                    <td>
                      <button
                        className="citation"
                        onClick={() => onSelect(e.id)}
                      >
                        Inspect
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

export function EvidenceRecord({ evidence: e }: { evidence: Evidence }) {
  const p = e.payload,
    doc = record(p.document),
    section = record(p.section);
  const sourceURL = safeSourceURL(e.source_reference || p.permalink);
  return (
    <div className="evidence-record">
      <div className="panel-heading">
        <Badge tone={e.trust === "host_assertion" ? "success" : "neutral"}>
          {evidenceDescriptions[e.category]?.[0] || humanize(e.category)}
        </Badge>
        <span className="muted">
          {e.trust === "host_assertion"
            ? "Host assertion"
            : "Untrusted source data"}
        </span>
      </div>
      <h3>{e.source_id}</h3>
      {evidenceDescriptions[e.category] && (
        <p className="muted evidence-description">
          {evidenceDescriptions[e.category][1]}
        </p>
      )}
      {e.execution_id && (
        <p className="mono muted">Tool execution ID: {e.execution_id}</p>
      )}
      {e.category === "support_ticket" && (
        <>
          <h4>{text(p.title)}</h4>
          <blockquote>{text(p.customer_message)}</blockquote>
          <dl className="record-grid">
            {[
              "ticket_id",
              "order_id",
              "reported_release",
              "promotion_label",
            ].map((k) => (
              <div key={k}>
                <dt>{humanize(k)}</dt>
                <dd>{text(p[k]) || "Unknown"}</dd>
              </div>
            ))}
          </dl>
        </>
      )}
      {e.category === "policy_section" && (
        <>
          <h4>
            {text(doc.title)} · {text(section.section_id)}
          </h4>
          <p>{text(section.text) || text(section.content)}</p>
          <JsonView
            value={doc}
            label="Policy approval, revision & applicability"
          />
        </>
      )}
      {e.category === "payment_event" && (
        <>
          <p>
            Recorded payment event. An authorization is not a second capture;
            missing records do not prove absence.
          </p>
          <JsonView value={p} label="Original payment event" />
        </>
      )}
      {e.category === "github_source" && (
        <>
          <p className="mono">{text(p.path)}</p>
          <div className="source-code">
            {Array.isArray(p.lines) ? (
              p.lines.map((line, n) => {
                const source = record(line);
                return (
                  <div className="source-line" key={n}>
                    <span>{String(source.number ?? n + 1)}</span>
                    <code>{text(source.text)}</code>
                  </div>
                );
              })
            ) : (
              <pre>{text(p.content)}</pre>
            )}
          </div>
        </>
      )}
      {e.category === "github_comparison" && (
        <>
          <p>
            {text(p.from_release)} → {text(p.to_release)} · local comparison of
            pinned GitHub sources
          </p>
          <pre className="source-diff">
            {text(p.unified_diff)
              .split("\n")
              .map((line, n) => (
                <span
                  key={n}
                  className={
                    line.startsWith("+")
                      ? "diff-add"
                      : line.startsWith("-")
                        ? "diff-remove"
                        : ""
                  }
                >
                  {line}
                  {"\n"}
                </span>
              ))}
          </pre>
        </>
      )}
      {e.category === "checkout_observation" && (
        <>
          <p>
            POST {text(p.path)} · HTTP {String(p.http_status ?? "unknown")} ·{" "}
            {text(p.status)}
          </p>
          <JsonView value={p.request} label="Original checkout request" />
          <JsonView value={p.response} label="Original checkout response" />
        </>
      )}
      {sourceURL && (
        <a
          className="source-link"
          href={sourceURL}
          target="_blank"
          rel="noopener noreferrer"
        >
          Open SHA-pinned GitHub source ↗
        </a>
      )}
      <dl className="provenance">
        <div>
          <dt>Evidence UUID</dt>
          <dd className="mono">{e.id}</dd>
        </div>
        <div>
          <dt>Observed</dt>
          <dd>{e.observed_at}</dd>
        </div>
        {e.historical_sha && (
          <div>
            <dt>Historical SHA</dt>
            <dd className="mono">{e.historical_sha}</dd>
          </div>
        )}
        <div>
          <dt>Content SHA-256</dt>
          <dd className="mono">{e.content_hash}</dd>
        </div>
      </dl>
      <JsonView value={e.provenance} label="Recorded provenance" />
      <JsonView value={p} />
    </div>
  );
}

const evidenceDescriptions: Record<string, [string, string]> = {
  checkout_observation: [
    "Checkout HTTP observation",
    "Original sandbox request and response; not a payment capture.",
  ],
  tool_result: [
    "Tool execution record",
    "Execution envelope. One tool call may produce several evidence records; this is not an additional experiment.",
  ],
  github_source: [
    "GitHub source snapshot",
    "Read-only source at a pinned commit.",
  ],
  github_comparison: [
    "GitHub source comparison",
    "Comparison of two genuine pinned source snapshots.",
  ],
  policy_section: [
    "Policy evidence",
    "A retrieved policy section; approval and applicability must be verified.",
  ],
  payment_event: [
    "Recorded payment event",
    "Ledger evidence; an authorization and a capture are different events.",
  ],
  support_ticket: [
    "Customer support evidence",
    "A customer report, not an established diagnosis.",
  ],
  verified_assertion: [
    "Independent host assertion",
    "Deterministic verification recorded by the host.",
  ],
};

export function EvidenceExplorer({
  ids,
  evidence,
  events,
  onSelect,
}: {
  ids: string[];
  evidence: Record<string, Evidence>;
  events: ActivityEvent[];
  onSelect: (id: string) => void;
}) {
  const category = (id: string) =>
    evidence[id]?.category ||
    text(
      events.find(
        (event) =>
          event.event_type === "evidence_recorded" &&
          event.evidence_ids.includes(id),
      )?.payload.category,
    ) ||
    "recorded citation";
  const groups = [
    {
      title: "Checkout HTTP observations",
      matches: (c: string) => c === "checkout_observation",
    },
    {
      title: "GitHub source evidence",
      matches: (c: string) => c.startsWith("github_"),
    },
    {
      title: "Policy evidence",
      matches: (c: string) => c === "policy_section",
    },
    {
      title: "Support, payment & host evidence",
      matches: (c: string) =>
        c !== "tool_result" &&
        c !== "checkout_observation" &&
        c !== "policy_section" &&
        !c.startsWith("github_"),
    },
    {
      title: "Tool execution records",
      matches: (c: string) => c === "tool_result",
    },
  ];
  function cards(references: string[]) {
    return (
      <div className="evidence-grid">
        {references.map((id) => {
          const kind = category(id);
          const [label, description] = evidenceDescriptions[kind] || [
            humanize(kind),
            "Original immutable evidence record.",
          ];
          return (
            <button
              className="evidence-item"
              key={id}
              onClick={() => onSelect(id)}
            >
              <span className="eyebrow">{label}</span>
              <strong>
                {evidence[id]?.source_id || "Inspect original record"}
              </strong>
              <span className="muted evidence-description">{description}</span>
              <span className="mono">{id}</span>
              <span className="source-link">Open evidence</span>
            </button>
          );
        })}
      </div>
    );
  }
  return (
    <section className="panel" aria-labelledby="explorer-title">
      <div className="panel-heading">
        <h2 id="explorer-title">Evidence explorer</h2>
        <Badge>{ids.length} recorded references</Badge>
      </div>
      <p className="muted">
        Source IDs identify business records; evidence UUIDs identify immutable
        citations. Execution envelopes and structured observations can describe
        the same tool call. Both records remain available.
      </p>
      {!ids.length && (
        <Empty
          title="No evidence recorded"
          description="Evidence is retrieved through the real specialist tools."
        />
      )}
      {groups.map((group) => {
        const references = ids.filter((id) => group.matches(category(id)));
        if (!references.length) return null;
        return group.title === "Tool execution records" ? (
          <details className="execution-records" key={group.title}>
            <summary>
              {group.title} ({references.length})
            </summary>
            <p className="muted">
              Separate evidence IDs preserve the original tool envelopes. Expand
              to inspect them without counting them as extra checkout attempts.
            </p>
            {cards(references)}
          </details>
        ) : (
          <div className="evidence-group" key={group.title}>
            <h3>
              {group.title} <span className="muted">({references.length})</span>
            </h3>
            {cards(references)}
          </div>
        );
      })}
    </section>
  );
}

export function EngineeringCaseSummary({
  investigation: i,
  review,
  onSelect,
}: {
  investigation: Investigation;
  review: Review;
  onSelect: (id: string) => void;
}) {
  if (!review.draft) return null;
  const result = i.state.result;
  const assessment = record(result?.agent_assessment);
  const checks = Array.isArray(result?.checks) ? result.checks.map(record) : [];
  const support = i.state.stage_outputs.support?.details;
  const limitations = [
    ...new Set([
      ...strings(assessment.limitations),
      ...strings(support?.limitations),
    ]),
  ];
  const amount = (value: unknown) =>
    typeof value === "number" && Number.isSafeInteger(value)
      ? money(value)
      : "Not recorded";
  return (
    <article className="review-draft" aria-label="Engineering case summary">
      <span className="eyebrow">
        {review.review?.decision === "approved"
          ? "APPROVED ENGINEERING CASE"
          : "ENGINEERING CASE DRAFT"}
      </span>
      <h3>{review.draft.title}</h3>
      <p className="muted">
        Verification status:{" "}
        {i.findings ? humanize(i.findings.behavior) : "not recorded"}. Human
        approval remains separate.
      </p>
      <div className="case-section">
        <h4>Reported problem</h4>
        <p>{i.complaint}</p>
      </div>
      <div className="case-section">
        <h4>Verified finding</h4>
        <p>
          {text(result?.explanation) ||
            "Structured host findings are unavailable. Inspect the original case details below."}
        </p>
      </div>
      {checks.length > 0 && (
        <div className="case-section">
          <h4>Expected versus actual checkout behavior</h4>
          <p className="muted">
            Expectations below were recorded by the independent host, not
            calculated by this page.
          </p>
          <div className="table-scroll">
            <table>
              <thead>
                <tr>
                  <th>Tested release / input</th>
                  <th>Expected total / shipping</th>
                  <th>Actual total / shipping</th>
                  <th>Evidence</th>
                </tr>
              </thead>
              <tbody>
                {checks.map((check, n) => {
                  const request = record(check.request),
                    actual = record(check.actual),
                    expected = record(check.expected);
                  return (
                    <tr key={text(check.evidence_id) || n}>
                      <td>
                        <strong>
                          {text(request.release) || "Unknown release"}
                        </strong>
                        <small>
                          {amount(request.subtotal_cents)} subtotal /{" "}
                          {typeof request.discount_percent === "number"
                            ? `${request.discount_percent}% off`
                            : "Discount not recorded"}
                        </small>
                      </td>
                      <td>
                        {amount(expected.total_cents)}
                        <small>
                          Shipping {amount(expected.shipping_cents)}
                        </small>
                      </td>
                      <td>
                        {amount(actual.total_cents)}
                        <small>Shipping {amount(actual.shipping_cents)}</small>
                      </td>
                      <td>
                        <EvidenceLinks
                          ids={
                            text(check.evidence_id)
                              ? [text(check.evidence_id)]
                              : []
                          }
                          onSelect={onSelect}
                        />
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}
      <div className="case-section">
        <h4>Customer impact and scope</h4>
        <p>
          {i.findings?.behavior === "verified_regression"
            ? "The recorded checkout discrepancy can affect what customers are quoted for the tested carts. It does not establish settlement amounts or customer-wide impact."
            : "Impact remains limited to the recorded evidence and tested scope."}
        </p>
        {strings(assessment.tested_scope).length > 0 && (
          <ul>
            {strings(assessment.tested_scope).map((scope, n) => (
              <li key={n}>{scope}</li>
            ))}
          </ul>
        )}
      </div>
      <div className="case-section">
        <h4>Suspected source</h4>
        {result?.suspected_location ? (
          <SourceLocation
            location={record(result.suspected_location)}
            onSelect={onSelect}
          />
        ) : (
          <p>No defensible source location recorded.</p>
        )}
      </div>
      <div className="case-section">
        <h4>Recommended engineering action</h4>
        <p>
          {text(assessment.next_action) ||
            "No recommended engineering action recorded."}
        </p>
      </div>
      <div className="case-section">
        <h4>Uncertainties and payment allegation</h4>
        <p>
          Payment-entry allegations require separate payment evidence. A
          checkout quote is not proof of an additional capture.
        </p>
        {limitations.length > 0 && (
          <ul>
            {limitations.map((limitation, n) => (
              <li key={n}>{limitation}</li>
            ))}
          </ul>
        )}
      </div>
      <div className="case-section">
        <h4>Supporting evidence</h4>
        <EvidenceLinks ids={review.draft.evidence_ids} onSelect={onSelect} />
      </div>
      <details className="json-details">
        <summary>Technical details / Raw evidence</summary>
        <h4>Original engineering case description</h4>
        <pre>{review.draft.description}</pre>
        <JsonView value={review.draft} label="Machine-readable case payload" />
        <JsonView value={result} label="Structured host findings" />
      </details>
    </article>
  );
}

export function VerificationPanel({
  investigation: i,
  review,
  busy,
  authorized,
  onSelect,
  onDecide,
}: {
  investigation: Investigation;
  review: Review | null;
  busy: boolean;
  authorized: boolean;
  onSelect: (id: string) => void;
  onDecide: (decision: "approved" | "rejected", note: string) => void;
}) {
  const [note, setNote] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const result = i.state.result;
  const eligible = authorized && canReview(i, review) && !busy;
  const assessment = record(result?.agent_assessment);
  const challenge = i.state.stage_outputs.verification?.details.challenge;
  const checks = Array.isArray(result?.checks) ? result.checks.map(record) : [];
  // The host gate persists policy IDs first, then its explicitly accepted replay.
  const acceptedReplay = strings(result?.evidence_ids).find((id) =>
    checks.some(
      (c) =>
        c.evidence_id === id &&
        ["verification", "verification_recheck"].includes(text(c.stage)),
    ),
  );
  return (
    <section
      className="panel verification-panel"
      aria-labelledby="verification-title"
    >
      <div className="panel-heading">
        <h2 id="verification-title">Verification & human review</h2>
        <Badge
          tone={
            i.findings?.behavior === "verified_regression"
              ? "success"
              : "neutral"
          }
        >
          {i.findings ? humanize(i.findings.behavior) : "Not verified"}
        </Badge>
      </div>
      <p>
        {text(result?.explanation) ||
          "The host has not recorded a final verification outcome. Agent hypotheses and checkout differences remain preliminary."}
      </p>
      {challenge && (
        <div className="notice warning">
          <strong>Verifier challenge</strong>
          <p>{text(challenge)}</p>
          <p>
            Follow-up:{" "}
            {i.state.stage_outputs.follow_up
              ? "handoff recorded"
              : "not completed"}{" "}
            · Recheck:{" "}
            {i.state.stage_outputs.verification_recheck
              ? "handoff recorded"
              : "not completed"}
          </p>
        </div>
      )}
      {text(assessment.proposed_behavior) && (
        <p className="muted">
          Agent recommendation: {humanize(text(assessment.proposed_behavior))}.
          The host outcome above is authoritative.
        </p>
      )}
      {acceptedReplay &&
        i.findings &&
        ["verified_regression", "not_reproduced_in_tested_scope"].includes(
          i.findings.behavior,
        ) && (
          <div className="accepted-replay">
            <strong>Host-accepted fresh replay</strong>
            <EvidenceLinks ids={[acceptedReplay]} onSelect={onSelect} />
          </div>
        )}
      {checks.length > 0 && (
        <JsonView
          value={checks}
          label="Host checks · actual and expected observations"
        />
      )}
      {!review?.draft && result?.suspected_location && (
        <SourceLocation
          location={record(result.suspected_location)}
          onSelect={onSelect}
        />
      )}
      {strings(assessment.limitations).length > 0 && (
        <div className="finding-group">
          <h4>Remaining uncertainty</h4>
          <ul>
            {strings(assessment.limitations).map((s, n) => (
              <li key={n}>{s}</li>
            ))}
          </ul>
        </div>
      )}
      {review?.draft && (
        <EngineeringCaseSummary
          investigation={i}
          review={review}
          onSelect={onSelect}
        />
      )}
      {review?.review ? (
        <div className="notice success">
          <strong>Human decision: {review.review.decision}</strong>
          <p>{review.review.reviewer_note || "No reviewer note."}</p>
          <small>{review.review.decided_at}</small>
          {review.review.escalation_id && (
            <p className="mono">
              Saved synthetic case: {review.review.escalation_id}
            </p>
          )}
        </div>
      ) : (
        <div className="review-actions">
          <p className="muted">
            {eligible
              ? "Review the evidence and draft before making a final decision. Approval saves one synthetic engineering case within SupportBridge."
              : "Review is locked until the owned investigation awaits review with a host-verified regression and a recorded draft."}
          </p>
          <label htmlFor="review-note">
            Reviewer note <span className="muted">(optional)</span>
          </label>
          <textarea
            id="review-note"
            maxLength={2000}
            rows={2}
            value={note}
            onChange={(e) => setNote(e.target.value)}
            disabled={!eligible}
          />
          <label className="check-label">
            <input
              type="checkbox"
              checked={confirmed}
              onChange={(e) => setConfirmed(e.target.checked)}
              disabled={!eligible}
            />
            I have reviewed the evidence and understand this decision is final.
          </label>
          <div className="button-row">
            <button
              className="button primary"
              disabled={!eligible || !confirmed}
              onClick={() => onDecide("approved", note)}
            >
              Approve engineering case
            </button>
            <button
              className="button secondary"
              disabled={!eligible || !confirmed}
              onClick={() => onDecide("rejected", note)}
            >
              Reject draft
            </button>
          </div>
        </div>
      )}
    </section>
  );
}
export function Empty({
  title,
  description,
}: {
  title: string;
  description: string;
}) {
  return (
    <div className="empty-state">
      <span aria-hidden="true">◇</span>
      <h3>{title}</h3>
      <p>{description}</p>
    </div>
  );
}
