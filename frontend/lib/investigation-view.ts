import type {
  ActivityEvent,
  Data,
  Evidence,
  Investigation,
  Quote,
  Review,
  Role,
  Stage,
} from "./investigation-types";

export const humanize = (text: string) => text.replaceAll("_", " ");
export const money = (cents: number) =>
  new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" }).format(
    cents / 100,
  );
export const record = (v: unknown): Data =>
  v && typeof v === "object" && !Array.isArray(v) ? (v as Data) : {};
export const text = (v: unknown) => (typeof v === "string" ? v : "");
export const strings = (v: unknown) =>
  Array.isArray(v) ? v.filter((s): s is string => typeof s === "string") : [];
export const terminal = (i: Investigation) =>
  !["pending", "running", "awaiting_stage"].includes(i.status);
export const roleFor = (stage: Stage | string): Role =>
  stage === "follow_up"
    ? "reproduction"
    : stage === "verification_recheck"
      ? "verification"
      : (stage as Role);
export function stageState(
  i: Investigation,
  role: Role,
  events: ActivityEvent[],
) {
  const related: Stage[] =
    role === "reproduction"
      ? ["reproduction", "follow_up"]
      : role === "verification"
        ? ["verification", "verification_recheck"]
        : [role];
  const stage = related.includes(i.current_stage) ? i.current_stage : role;
  const key = i.state.active_steps[stage];
  const receipt = key ? i.state.agent_steps[key] : undefined;
  if (receipt === "interrupted") return "interrupted";
  if (
    receipt === "pending" &&
    i.stages.some((s) => s.stage === stage && s.status === "running")
  )
    return i.stages.some(
      (s) =>
        s.stage === stage &&
        s.status === "running" &&
        Date.parse(s.expires_at) > Date.now(),
    )
      ? "in progress"
      : "interrupted";
  if (i.state.stage_outputs[stage])
    return stage === "verification" &&
      i.state.stage_outputs.verification?.details.challenge
      ? "challenged"
      : "completed";
  if (i.stages.some((s) => s.stage === stage && s.status === "failed"))
    return "failed";
  if (events.some((e) => e.stage === stage && e.event_type === "error"))
    return "interrupted";
  if (key && receipt === "completed") return "paused";
  return "pending";
}
export function hasUncertainStep(i: Investigation) {
  return Object.values(i.state.agent_steps).some(
    (v) => v === "pending" || v === "interrupted",
  );
}
export function activeLease(i: Investigation, now = Date.now()) {
  return i.stages.some(
    (s) => s.status === "running" && Date.parse(s.expires_at) > now,
  );
}
export function canReview(i: Investigation, review: Review | null) {
  return (
    i.status === "awaiting_review" &&
    i.findings?.behavior === "verified_regression" &&
    !!review?.draft &&
    !review.review
  );
}
export function usage(events: ActivityEvent[], modelCount: number) {
  const calls = events.filter(
    (e) => e.event_type === "usage_recorded" && e.payload.kind === "model",
  );
  const input = calls.reduce(
    (sum, e) =>
      sum +
      (typeof e.payload.input_tokens === "number" ? e.payload.input_tokens : 0),
    0,
  );
  const output = calls.reduce(
    (sum, e) =>
      sum +
      (typeof e.payload.output_tokens === "number"
        ? e.payload.output_tokens
        : 0),
    0,
  );
  const unknown =
    calls.length < modelCount ||
    calls.some(
      (e) =>
        typeof e.payload.input_tokens !== "number" ||
        typeof e.payload.output_tokens !== "number" ||
        e.payload.outcome === "unknown",
    );
  return { input, output, unknown };
}
export function quoteFrom(e: Evidence): Quote | null {
  const p = e.payload,
    q = record(p.response),
    request = record(p.request);
  if (
    e.category !== "checkout_observation" ||
    p.status !== "success" ||
    p.http_status !== 200 ||
    !["v1.0", "v1.1"].includes(text(q.release)) ||
    q.release !== request.release ||
    q.subtotal_cents !== request.subtotal_cents ||
    q.discount_percent !== request.discount_percent ||
    ![
      "subtotal_cents",
      "discount_percent",
      "discount_cents",
      "discounted_subtotal_cents",
      "shipping_cents",
      "total_cents",
    ].every(
      (k) =>
        typeof q[k] === "number" &&
        Number.isSafeInteger(q[k]) &&
        Number(q[k]) >= 0,
    )
  )
    return null;
  return q as unknown as Quote;
}
export function safeSourceURL(value: unknown): string | undefined {
  if (typeof value !== "string") return;
  try {
    const u = new URL(value);
    if (
      u.protocol === "https:" &&
      u.hostname === "github.com" &&
      !u.port &&
      !u.username &&
      !u.password &&
      !u.search &&
      /^\/[^/]+\/[^/]+\/(blob\/[0-9a-f]{40}\/.+|compare\/[0-9a-f]{40}\.\.[0-9a-f]{40})$/.test(
        u.pathname,
      ) &&
      (!u.hash || /^#L\d+(-L\d+)?$/.test(u.hash))
    )
      return u.href;
  } catch {
    /* Source text remains visible without a navigable URL. */
  }
}

// Only browser navigation hints and operation intentions are retained, never API credentials or evidence.
const recentKey = "supportbridge:recent";
export function recentInvestigations(): string[] {
  try {
    return strings(JSON.parse(localStorage.getItem(recentKey) || "[]"))
      .filter((v) => /^[0-9a-f-]{36}$/i.test(v))
      .slice(0, 8);
  } catch {
    return [];
  }
}
export function rememberInvestigation(id: string) {
  try {
    localStorage.setItem(
      recentKey,
      JSON.stringify(
        [id, ...recentInvestigations().filter((v) => v !== id)].slice(0, 8),
      ),
    );
  } catch {
    /* Navigation still works when storage is blocked. */
  }
}
export function intentKey(id: string) {
  return `supportbridge:step:${id}`;
}
export function pendingIntent(id: string) {
  return localStorage.getItem(intentKey(id));
}
export function saveIntent(id: string, key: string) {
  localStorage.setItem(intentKey(id), key);
}
export function clearIntent(id: string) {
  localStorage.removeItem(intentKey(id));
}
