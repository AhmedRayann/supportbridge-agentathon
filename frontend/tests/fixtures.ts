import type {
  ActivityEvent,
  Evidence,
  Investigation,
  Review,
} from "@/lib/investigation-types";

// Controlled fixtures are test-only. The application never imports this module.
export const id = "10000000-0000-4000-8000-000000000001";
export const evidenceId = "20000000-0000-4000-8000-000000000001";
export function investigation(
  overrides: Partial<Investigation> = {},
): Investigation {
  return {
    id,
    complaint: "Customer reports an unexpected checkout amount.",
    ticket_id: "TKT-1001",
    created_at: "2026-11-28T21:31:46Z",
    updated_at: "2026-11-28T21:32:34Z",
    status: "pending",
    current_stage: "support",
    state: {
      stage_outputs: {},
      agent_steps: {},
      active_steps: {},
      public_updates: {},
      result: null,
    },
    model_call_count: 0,
    model_call_limit: 10,
    experiment_count: 0,
    experiment_limit: 8,
    findings: null,
    event_sequence: 0,
    stages: [],
    ...overrides,
  };
}
export function event(
  sequence: number,
  event_type: string,
  payload: ActivityEvent["payload"] = {},
  extra: Partial<ActivityEvent> = {},
): ActivityEvent {
  return {
    id: `event-${sequence}`,
    investigation_id: id,
    sequence,
    actor: "support",
    stage: "support",
    event_type,
    payload,
    created_at: "2026-11-28T21:32:34Z",
    tool_name: null,
    evidence_ids: [],
    ...extra,
  };
}
export function quoteEvidence(release = "v1.0", total = 9350): Evidence {
  return {
    id: evidenceId,
    investigation_id: id,
    category: "checkout_observation",
    source_id: "execution-reference",
    source_reference: null,
    historical_sha: null,
    observed_at: "2026-11-28T21:32:33Z",
    recorded_at: "2026-11-28T21:32:33Z",
    content_hash: "a".repeat(64),
    provenance: { executed_at: "2026-11-28T21:32:33Z" },
    trust: "untrusted_data",
    execution_id: "30000000-0000-4000-8000-000000000001",
    payload: {
      status: "success",
      http_status: 200,
      path: "/svc/api/sandbox/quote",
      request: { release, subtotal_cents: 11000, discount_percent: 15 },
      response: {
        release,
        subtotal_cents: 11000,
        discount_percent: 15,
        discount_cents: 1650,
        discounted_subtotal_cents: 9350,
        shipping_cents: total - 9350,
        total_cents: total,
      },
    },
  };
}
export const emptyReview: Review = { draft: null, review: null };
export const readyReview: Review = {
  draft: {
    title: "Reviewable synthetic case",
    description: "Recorded host-verified observations and source hypotheses.",
    evidence_ids: [evidenceId],
  },
  review: null,
};
