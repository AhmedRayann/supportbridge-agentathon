/** Mirrors backend/storage/models.py and the public specialist assessments. */
export type Json =
  null | boolean | number | string | Json[] | { [key: string]: Json };
export type Data = { [key: string]: Json };
export const stages = [
  "support",
  "repository",
  "reproduction",
  "verification",
  "follow_up",
  "verification_recheck",
] as const;
export type Stage = (typeof stages)[number];
export type Role = "support" | "repository" | "reproduction" | "verification";
export const roleNames: Record<Role, string> = {
  support: "Support Investigator",
  repository: "Repository Investigator",
  reproduction: "Reproduction Agent",
  verification: "Evidence Verifier",
};
export type Behavior =
  | "verified_regression"
  | "not_reproduced_in_tested_scope"
  | "insufficient_evidence"
  | "environment_blocked";
export interface StageSummary {
  explanation: string;
  evidence_ids: string[];
  details: Data;
}
export interface Investigation {
  id: string;
  complaint: string;
  ticket_id: string | null;
  created_at: string;
  updated_at: string;
  current_stage: Stage;
  status:
    | "pending"
    | "running"
    | "awaiting_stage"
    | "awaiting_review"
    | "completed"
    | "failed"
    | "environment_blocked";
  state: {
    stage_outputs: Partial<Record<Stage, StageSummary>>;
    agent_steps: Record<string, string>;
    active_steps: Partial<Record<Stage, string>>;
    public_updates: Partial<Record<Stage, string>>;
    result: Data | null;
  };
  experiment_count: number;
  experiment_limit: number;
  model_call_count: number;
  model_call_limit: number;
  findings: { behavior: Behavior; cause: "suspected" | "unknown" } | null;
  event_sequence: number;
  stages: {
    stage: Stage;
    fence: number;
    expires_at: string;
    status: "running" | "completed" | "failed";
  }[];
}
export interface ActivityEvent {
  id: string;
  investigation_id: string;
  sequence: number;
  actor: string;
  stage: Stage | null;
  event_type: string;
  tool_name: string | null;
  payload: Data;
  created_at: string;
  evidence_ids: string[];
}
export interface EventPage {
  events: ActivityEvent[];
  next_after: number | null;
}
export interface Evidence {
  id: string;
  investigation_id: string;
  category: string;
  source_id: string;
  payload: Data;
  source_reference: string | null;
  historical_sha: string | null;
  observed_at: string;
  recorded_at: string;
  content_hash: string;
  provenance: Data;
  trust: "untrusted_data" | "host_assertion";
  execution_id: string | null;
}
export interface ReviewDecision {
  investigation_id: string;
  decision: "approved" | "rejected";
  reviewer_note: string;
  decided_at: string;
  escalation_id: string | null;
}
export interface Review {
  draft: { title: string; description: string; evidence_ids: string[] } | null;
  review: ReviewDecision | null;
}
export interface Quote {
  release: string;
  subtotal_cents: number;
  discount_percent: number;
  discount_cents: number;
  discounted_subtotal_cents: number;
  shipping_cents: number;
  total_cents: number;
}
