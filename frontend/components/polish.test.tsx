import { afterEach, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { StartForm, sampleComplaint } from "./start-investigation";
import {
  EngineeringCaseSummary,
  EvidenceExplorer,
  EvidenceRecord,
  VerificationPanel,
} from "./investigation-views";
import {
  evidenceId,
  event,
  id,
  investigation,
  quoteEvidence,
  readyReview,
} from "@/tests/fixtures";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  localStorage.clear();
  sessionStorage.clear();
});

function verified() {
  const i = investigation({
    status: "awaiting_review",
    findings: { behavior: "verified_regression", cause: "suspected" },
  });
  i.state.result = {
    explanation: "Independent host verification found a policy mismatch.",
    agent_assessment: {
      next_action: "Review the candidate pricing calculation.",
      limitations: ["The duplicate-payment allegation was not verified."],
      tested_scope: ["The recorded cart only."],
    },
    checks: [
      {
        evidence_id: evidenceId,
        stage: "verification",
        request: {
          release: "v1.1",
          subtotal_cents: 11000,
          discount_percent: 15,
        },
        expected: { total_cents: 9350, shipping_cents: 0 },
        actual: { total_cents: 10100, shipping_cents: 750 },
      },
    ],
    suspected_location: {
      path: "backend/sandbox/releases/v1_1.py",
      start_line: 9,
      end_line: 9,
      commit_sha: "c8473e4fcdb3f71630301c13c37fbf742c2a14ef",
      permalink:
        "https://github.com/AhmedRayann/supportbridge-agentathon/blob/c8473e4fcdb3f71630301c13c37fbf742c2a14ef/backend/sandbox/releases/v1_1.py#L9",
      evidence_id: evidenceId,
      limitation: "A candidate location, not proven causation.",
    },
  };
  return i;
}

it("uses a natural example without checkout answers and retains the demo ticket", () => {
  render(<StartForm onCreated={vi.fn()} />);
  expect(
    (screen.getByLabelText("Customer complaint") as HTMLTextAreaElement).value,
  ).toBe(sampleComplaint);
  expect(sampleComplaint).toBe(
    "I applied SAVE15 at checkout, but the final amount seems higher than expected. I also noticed two payment entries in my banking app. Could you please investigate?",
  );
  expect(sampleComplaint).not.toMatch(/110|101|93.50|v1.1|ORD-/);
  expect((screen.getByDisplayValue("TKT-1001") as HTMLInputElement).value).toBe(
    "TKT-1001",
  );
});

it("submits the shorter complaint with its existing ticket association", async () => {
  const fetch = vi
    .fn()
    .mockImplementation(async (url: string) =>
      url.endsWith("/sessions")
        ? Response.json({ id, expires_at: "2026-12-01T00:00:00Z" })
        : Response.json(investigation(), { status: 201 }),
    );
  vi.stubGlobal("fetch", fetch);
  const opened = vi.fn();
  render(<StartForm onCreated={opened} />);
  fireEvent.click(screen.getByRole("button", { name: /Create investigation/ }));
  await vi.waitFor(() => expect(opened).toHaveBeenCalledWith(id));
  expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual({
    complaint: sampleComplaint,
    ticket_id: "TKT-1001",
  });
});

it("renders actual host-recorded expectations, source, action and uncertainties", () => {
  const onSelect = vi.fn();
  render(
    <EngineeringCaseSummary
      investigation={verified()}
      review={readyReview}
      onSelect={onSelect}
    />,
  );
  const caseView = screen.getByRole("article", {
    name: "Engineering case summary",
  });
  for (const heading of [
    "Reported problem",
    "Verified finding",
    "Expected versus actual checkout behavior",
    "Customer impact and scope",
    "Suspected source",
    "Recommended engineering action",
    "Uncertainties and payment allegation",
    "Supporting evidence",
  ])
    expect(
      within(caseView).getByRole("heading", { name: heading }),
    ).toBeDefined();
  expect(within(caseView).getByText("$93.50")).toBeDefined();
  expect(within(caseView).getByText("$101.00")).toBeDefined();
  expect(
    within(caseView).getByText(
      "The duplicate-payment allegation was not verified.",
    ),
  ).toBeDefined();
  expect(
    within(caseView).getByText("Review the candidate pricing calculation."),
  ).toBeDefined();
  expect(
    within(caseView)
      .getByRole("link", { name: /View pinned source/ })
      .getAttribute("href"),
  ).toContain("c8473e4fcdb3f71630301c13c37fbf742c2a14ef");
  fireEvent.click(
    within(caseView).getAllByRole("button", { name: /20000000/ })[0],
  );
  expect(onSelect).toHaveBeenCalledWith(evidenceId);
});

it("keeps the exact legacy description and complete payload behind expandable details", () => {
  const description =
    'Original case description\n{"unmodified":"<script>alert(1)</script>"}';
  const review = {
    ...readyReview,
    draft: { ...readyReview.draft!, description },
  };
  const before = JSON.stringify(review);
  const { container } = render(
    <EngineeringCaseSummary
      investigation={verified()}
      review={review}
      onSelect={vi.fn()}
    />,
  );
  const summary = screen.getByText("Technical details / Raw evidence");
  const details = summary.closest("details")!;
  expect(details.open).toBe(false);
  fireEvent.click(summary);
  expect(details.open).toBe(true);
  expect(details.querySelector("pre")?.textContent).toBe(description);
  expect(
    within(details).getByText("Machine-readable case payload"),
  ).toBeDefined();
  expect(container.querySelector("script")).toBeNull();
  expect(JSON.stringify(review)).toBe(before);
});

it("renders old drafts with missing structured findings without manufacturing prices", () => {
  render(
    <EngineeringCaseSummary
      investigation={investigation()}
      review={readyReview}
      onSelect={vi.fn()}
    />,
  );
  expect(
    screen.getByText(/Structured host findings are unavailable/),
  ).toBeDefined();
  expect(screen.queryByRole("table")).toBeNull();
  expect(
    screen.getByText("No defensible source location recorded."),
  ).toBeDefined();
  expect(screen.getByText("Technical details / Raw evidence")).toBeDefined();
});

it("uses recorded expected values rather than recomputing demo answers", () => {
  const i = verified();
  const checks = i.state.result!.checks as {
    expected: { total_cents: number; shipping_cents: number };
  }[];
  checks[0].expected = { total_cents: 12345, shipping_cents: 123 };
  render(
    <EngineeringCaseSummary
      investigation={i}
      review={readyReview}
      onSelect={vi.fn()}
    />,
  );
  expect(screen.getByText("$123.45")).toBeDefined();
  expect(screen.queryByText("$93.50")).toBeNull();
});

it("does not grant approval to a completed or stale investigation", () => {
  const onDecide = vi.fn();
  const i = verified();
  i.status = "completed";
  render(
    <VerificationPanel
      investigation={i}
      review={readyReview}
      busy={false}
      authorized={false}
      onSelect={vi.fn()}
      onDecide={onDecide}
    />,
  );
  expect(
    (
      screen.getByRole("button", {
        name: "Approve engineering case",
      }) as HTMLButtonElement
    ).disabled,
  ).toBe(true);
  expect(
    (screen.getByRole("button", { name: "Reject draft" }) as HTMLButtonElement)
      .disabled,
  ).toBe(true);
  expect(onDecide).not.toHaveBeenCalled();
});

it("distinguishes execution envelopes without deleting citations for the same execution", () => {
  const observation = quoteEvidence();
  const toolId = "20000000-0000-4000-8000-000000000002";
  const envelope = { ...observation, id: toolId, category: "tool_result" };
  const records = { [observation.id]: observation, [toolId]: envelope };
  const before = JSON.stringify(records);
  const selected = vi.fn();
  const { container } = render(
    <EvidenceExplorer
      ids={[observation.id, toolId]}
      evidence={records}
      events={[]}
      onSelect={selected}
    />,
  );
  expect(screen.getByText("2 recorded references")).toBeDefined();
  expect(
    screen.getByRole("heading", { name: /Checkout HTTP observations/ }),
  ).toBeDefined();
  const details = container.querySelector("details")!;
  expect(details.open).toBe(false);
  fireEvent.click(screen.getByText("Tool execution records (1)"));
  expect(details.open).toBe(true);
  fireEvent.click(
    screen.getByRole("button", { name: /Tool execution record/ }),
  );
  expect(selected).toHaveBeenCalledWith(toolId);
  fireEvent.click(
    screen.getByRole("button", { name: /Checkout HTTP observation/ }),
  );
  expect(selected).toHaveBeenCalledWith(observation.id);
  expect(JSON.stringify(records)).toBe(before);
});

it("groups metadata-only policy/source records and keeps unknown citations visible", () => {
  const ids = [
    evidenceId,
    "20000000-0000-4000-8000-000000000002",
    "20000000-0000-4000-8000-000000000003",
  ];
  render(
    <EvidenceExplorer
      ids={ids}
      evidence={{}}
      events={[
        event(
          1,
          "evidence_recorded",
          { category: "github_source" },
          { evidence_ids: [ids[0]] },
        ),
        event(
          2,
          "evidence_recorded",
          { category: "policy_section" },
          { evidence_ids: [ids[1]] },
        ),
      ]}
      onSelect={vi.fn()}
    />,
  );
  expect(screen.getAllByRole("button")).toHaveLength(3);
  expect(
    screen.getByRole("heading", { name: /GitHub source evidence/ }),
  ).toBeDefined();
  expect(
    screen.getByRole("heading", { name: /Policy evidence/ }),
  ).toBeDefined();
});

it("shows shared execution identity and neutral envelope semantics in the inspector", () => {
  const e = { ...quoteEvidence(), category: "tool_result" };
  render(<EvidenceRecord evidence={e} />);
  expect(screen.getByText("Tool execution record")).toBeDefined();
  expect(screen.getByText(/not an additional experiment/)).toBeDefined();
  expect(screen.getByText(/Tool execution ID:/).textContent).toContain(
    e.execution_id,
  );
});
