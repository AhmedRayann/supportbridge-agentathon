import type {
  EventPage,
  Evidence,
  Investigation,
  Review,
  ReviewDecision,
} from "./investigation-types";
import { stages } from "./investigation-types";

const base = "/svc/api";
export const isUUID = (value: string) =>
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(value);
const object = (v: unknown): v is Record<string, unknown> =>
  typeof v === "object" && v !== null && !Array.isArray(v);
const citationList = (v: unknown) =>
  Array.isArray(v) && v.every((id) => typeof id === "string" && isUUID(id));
const stage = (v: unknown) =>
  typeof v === "string" && (stages as readonly string[]).includes(v);
const date = (v: unknown) =>
  typeof v === "string" && Number.isFinite(Date.parse(v));
export class ApiError extends Error {
  constructor(
    public status: number,
    public operation: string,
  ) {
    super(
      status === 401
        ? "Your session has expired or is unavailable. Previous investigations cannot be transferred to a new session."
        : status === 403
          ? "This action requires the application's configured origin and an authorized session."
          : status === 404
            ? "This investigation or evidence is not available to your session."
            : status === 409
              ? "The backend could not accept this action in the current state. Refresh and inspect activity before continuing."
              : status === 429
                ? "A usage or capacity limit was reached. Existing evidence is still available."
                : `${operation} could not be confirmed. Refresh persisted state before taking another action.`,
    );
    this.name = "ApiError";
  }
}

// No retries, provider tokens, browser-supplied ownership, or cross-origin targets.
async function request<T>(
  path: string,
  operation: string,
  valid: (body: unknown) => boolean,
  body?: object,
  key?: string,
): Promise<T> {
  const response = await fetch(base + path, {
    method: body === undefined ? "GET" : "POST",
    credentials: "same-origin",
    cache: "no-store",
    headers: {
      Accept: "application/json",
      ...(body === undefined ? {} : { "Content-Type": "application/json" }),
      ...(key ? { "Idempotency-Key": key } : {}),
    },
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  });
  if (!response.ok) throw new ApiError(response.status, operation);
  let data: unknown;
  try {
    data = await response.json();
  } catch {
    throw new Error(
      `${operation} returned an unreadable response. Refresh before continuing.`,
    );
  }
  if (!valid(data))
    throw new Error(
      `${operation} returned an unexpected response. Refresh before continuing.`,
    );
  return data as T;
}

const validInvestigation = (v: unknown) =>
  object(v) &&
  typeof v.id === "string" &&
  isUUID(v.id) &&
  typeof v.complaint === "string" &&
  [
    "pending",
    "running",
    "awaiting_stage",
    "awaiting_review",
    "completed",
    "failed",
    "environment_blocked",
  ].includes(String(v.status)) &&
  stage(v.current_stage) &&
  date(v.created_at) &&
  date(v.updated_at) &&
  object(v.state) &&
  object(v.state.stage_outputs) &&
  Object.entries(v.state.stage_outputs).every(
    ([key, summary]) =>
      stage(key) &&
      object(summary) &&
      typeof summary.explanation === "string" &&
      citationList(summary.evidence_ids) &&
      object(summary.details),
  ) &&
  object(v.state.agent_steps) &&
  object(v.state.active_steps) &&
  object(v.state.public_updates) &&
  (v.findings === null ||
    (object(v.findings) &&
      [
        "verified_regression",
        "not_reproduced_in_tested_scope",
        "insufficient_evidence",
        "environment_blocked",
      ].includes(String(v.findings.behavior)) &&
      ["suspected", "unknown"].includes(String(v.findings.cause)))) &&
  (v.state.result === null || object(v.state.result)) &&
  Object.values(v.state.agent_steps).every(
    (value) => typeof value === "string",
  ) &&
  Object.values(v.state.public_updates).every(
    (value) => typeof value === "string",
  ) &&
  Array.isArray(v.stages) &&
  v.stages.every(
    (s) =>
      object(s) &&
      stage(s.stage) &&
      date(s.expires_at) &&
      ["running", "completed", "failed"].includes(String(s.status)),
  ) &&
  Number.isSafeInteger(v.event_sequence) &&
  [
    v.model_call_count,
    v.model_call_limit,
    v.experiment_count,
    v.experiment_limit,
  ].every((x) => Number.isSafeInteger(x) && Number(x) >= 0);
function pathFor(id: string) {
  if (!isUUID(id)) throw new Error("Invalid investigation ID.");
  return `/investigations/${id}`;
}
function owned(v: unknown, id: string) {
  return validInvestigation(v) && (v as Investigation).id === id;
}
export const api = {
  bootstrap: () =>
    request<{ id: string; expires_at: string }>(
      "/sessions",
      "Session setup",
      (v) =>
        object(v) &&
        typeof v.id === "string" &&
        isUUID(v.id) &&
        typeof v.expires_at === "string",
      {},
    ),
  create: (complaint: string, ticket_id: string | null, key: string) =>
    request<Investigation>(
      "/investigations",
      "Investigation creation",
      validInvestigation,
      { complaint, ticket_id },
      key,
    ),
  investigation: (id: string) =>
    request<Investigation>(pathFor(id), "Investigation refresh", (v) =>
      owned(v, id),
    ),
  step: (id: string, key: string) =>
    request<Investigation>(
      pathFor(id) + "/step",
      "Step execution",
      (v) => owned(v, id),
      {},
      key,
    ),
  events: (id: string, after: number) =>
    request<EventPage>(
      pathFor(id) + `/events?after=${after}&limit=100`,
      "Activity refresh",
      (v) =>
        object(v) &&
        Array.isArray(v.events) &&
        v.events.every(
          (e, index) =>
            object(e) &&
            e.investigation_id === id &&
            typeof e.id === "string" &&
            Number.isSafeInteger(e.sequence) &&
            Number(e.sequence) > after &&
            (index === 0 ||
              Number(e.sequence) >
                Number(
                  (v.events as Record<string, unknown>[])[index - 1].sequence,
                )) &&
            typeof e.actor === "string" &&
            typeof e.event_type === "string" &&
            date(e.created_at) &&
            (e.stage === null || stage(e.stage)) &&
            (e.tool_name === null || typeof e.tool_name === "string") &&
            object(e.payload) &&
            citationList(e.evidence_ids),
        ) &&
        (v.next_after === null ||
          (Number.isSafeInteger(v.next_after) && Number(v.next_after) > after)),
    ),
  evidence: (id: string, evidenceId: string) => {
    if (!isUUID(evidenceId)) throw new Error("Invalid evidence ID.");
    return request<Evidence>(
      pathFor(id) + `/evidence/${evidenceId}`,
      "Evidence retrieval",
      (v) =>
        object(v) &&
        v.id === evidenceId &&
        v.investigation_id === id &&
        typeof v.category === "string" &&
        typeof v.source_id === "string" &&
        date(v.observed_at) &&
        date(v.recorded_at) &&
        typeof v.content_hash === "string" &&
        ["untrusted_data", "host_assertion"].includes(String(v.trust)) &&
        object(v.payload) &&
        object(v.provenance),
    );
  },
  review: (id: string) =>
    request<Review>(
      pathFor(id) + "/review",
      "Review refresh",
      (v) =>
        object(v) &&
        (v.draft === null ||
          (object(v.draft) &&
            typeof v.draft.title === "string" &&
            typeof v.draft.description === "string" &&
            Array.isArray(v.draft.evidence_ids))) &&
        (v.review === null ||
          (object(v.review) &&
            v.review.investigation_id === id &&
            ["approved", "rejected"].includes(String(v.review.decision)))),
    ),
  decide: (
    id: string,
    decision: "approved" | "rejected",
    reviewer_note: string,
  ) =>
    request<ReviewDecision>(
      pathFor(id) + `/${decision === "approved" ? "approve" : "reject"}`,
      "Review decision",
      (v) => object(v) && v.investigation_id === id && v.decision === decision,
      { reviewer_note },
    ),
};

export function operationKey() {
  return crypto.randomUUID();
}

/** A bounded read: every event is retained; pagination never dispatches work. */
export async function readActivity(id: string, after: number) {
  const events: EventPage["events"] = [];
  let cursor = after,
    more = false;
  for (let page = 0; page < 4; page++) {
    const result = await api.events(id, cursor);
    events.push(...result.events);
    cursor = Math.max(cursor, ...result.events.map((e) => e.sequence));
    more = result.next_after !== null;
    if (!more) break;
    if (result.next_after! > cursor)
      throw new Error("Activity cursor skipped recorded events.");
  }
  return { events, cursor, more };
}
