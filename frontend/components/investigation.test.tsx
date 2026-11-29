import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { StartForm } from "./start-investigation";
import InvestigationWorkspace from "./investigation-workspace";
import {
  AgentPipeline,
  BudgetStrip,
  ActivityTimeline,
  CheckoutComparison,
  EvidenceRecord,
  VerificationPanel,
} from "./investigation-views";
import {
  canReview,
  quoteFrom,
  safeSourceURL,
  stageState,
  usage,
} from "@/lib/investigation-view";
import {
  emptyReview,
  event,
  evidenceId,
  id,
  investigation,
  quoteEvidence,
  readyReview,
} from "@/tests/fixtures";
import type { Investigation } from "@/lib/investigation-types";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));
beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  HTMLDialogElement.prototype.showModal = function () {
    this.setAttribute("open", "");
  };
  HTMLDialogElement.prototype.close = function () {
    this.removeAttribute("open");
  };
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function serve(initial = investigation()) {
  let current = initial;
  const fetch = vi
    .fn()
    .mockImplementation(async (url: string, init?: RequestInit) => {
      if (url.endsWith("/sessions"))
        return Response.json({ id, expires_at: "2026-12-01T00:00:00Z" });
      if (url === "/svc/api/investigations" && init?.method === "POST")
        return Response.json(current, { status: 201 });
      if (url.includes("/events?"))
        return Response.json({ events: [], next_after: null });
      if (url.endsWith("/review")) return Response.json(emptyReview);
      if (url.endsWith(`/evidence/${evidenceId}`))
        return Response.json(quoteEvidence());
      return Response.json(current);
    });
  vi.stubGlobal("fetch", fetch);
  return {
    fetch,
    set: (i: Investigation) => {
      current = i;
    },
  };
}

describe("start and owned viewing", () => {
  it("recovers a creation response only with the original key, inputs and session", async () => {
    const { fetch } = serve();
    const opened = vi.fn();
    const original = {
      key: "original_create_key",
      owner: id,
      complaint: "Original unconfirmed complaint",
      ticket: null,
    };
    sessionStorage.setItem("supportbridge:create", JSON.stringify(original));
    render(<StartForm onCreated={opened} />);
    fireEvent.click(
      screen.getByRole("button", { name: "Recover creation response" }),
    );
    await waitFor(() => expect(opened).toHaveBeenCalledWith(id));
    const creation = fetch.mock.calls.find(
      (c) => c[0] === "/svc/api/investigations",
    )!;
    expect(creation[1].headers["Idempotency-Key"]).toBe(original.key);
    expect(JSON.parse(creation[1].body)).toEqual({
      complaint: original.complaint,
      ticket_id: null,
    });
  });
  it("does not recover or transfer creation into a changed session", async () => {
    const { fetch } = serve();
    sessionStorage.setItem(
      "supportbridge:create",
      JSON.stringify({
        key: "original_create_key",
        owner: evidenceId,
        complaint: "Original complaint",
        ticket: null,
      }),
    );
    render(<StartForm onCreated={vi.fn()} />);
    fireEvent.click(
      screen.getByRole("button", { name: "Recover creation response" }),
    );
    await screen.findByText(/original session is no longer available/);
    expect(
      fetch.mock.calls.some((c) => c[0] === "/svc/api/investigations"),
    ).toBe(false);
  });
  it("bootstraps then creates once and opens the actual returned investigation", async () => {
    const { fetch } = serve();
    const opened = vi.fn();
    render(<StartForm onCreated={opened} />);
    fireEvent.click(
      screen.getByRole("button", { name: /Create investigation/ }),
    );
    await waitFor(() => expect(opened).toHaveBeenCalledWith(id));
    expect(fetch.mock.calls.map((c) => c[0])).toEqual([
      "/svc/api/sessions",
      "/svc/api/investigations",
    ]);
    expect(JSON.parse(localStorage.getItem("supportbridge:recent")!)).toEqual([
      id,
    ]);
  });
  it("keeps an uncertain creation blocked across a remount", async () => {
    serve();
    vi.stubGlobal(
      "fetch",
      vi
        .fn()
        .mockResolvedValueOnce(Response.json({ id, expires_at: "2026-12-01" }))
        .mockRejectedValueOnce(new TypeError("Network lost")),
    );
    const first = render(<StartForm onCreated={vi.fn()} />);
    fireEvent.click(
      screen.getByRole("button", { name: /Create investigation/ }),
    );
    await screen.findByText(/Creation may have reached/);
    first.unmount();
    render(<StartForm onCreated={vi.fn()} />);
    expect(
      (
        screen.getByRole("button", {
          name: /Create investigation/,
        }) as HTMLButtonElement
      ).disabled,
    ).toBe(true);
  });
  it("shows loading then a session error without starting or bootstrapping work", async () => {
    const fetch = vi
      .fn()
      .mockResolvedValue(new Response(null, { status: 401 }));
    vi.stubGlobal("fetch", fetch);
    render(<InvestigationWorkspace id={id} />);
    expect(screen.getByText("Opening investigation…")).toBeDefined();
    await screen.findByRole("alert");
    expect(screen.getByText(/Your session has expired/)).toBeDefined();
    expect(fetch.mock.calls.every((c) => !c[1]?.body)).toBe(true);
  });
  it("refreshes owned state without any model action", async () => {
    const { fetch } = serve();
    render(<InvestigationWorkspace id={id} />);
    await screen.findByText("Checkout investigation");
    fireEvent.click(screen.getByRole("button", { name: /Refresh state/ }));
    await waitFor(() =>
      expect(fetch.mock.calls.filter((c) => c[0].endsWith(id)).length).toBe(2),
    );
    expect(fetch.mock.calls.every((c) => !c[1]?.body)).toBe(true);
  });
});

describe("safe advancement and interruption", () => {
  it("does not dispatch when another browser tab owns the execution lock", async () => {
    const { fetch } = serve();
    vi.stubGlobal("navigator", {
      locks: {
        request: vi.fn(async (_name, _options, handler) => handler(null)),
      },
    });
    render(<InvestigationWorkspace id={id} />);
    const button = await screen.findByRole("button", {
      name: /Advance one step/,
    });
    await waitFor(() =>
      expect((button as HTMLButtonElement).disabled).toBe(false),
    );
    fireEvent.click(button);
    await screen.findByText(/Another tab owns this execution action/);
    expect(fetch.mock.calls.some((c) => c[0].endsWith("/step"))).toBe(false);
  });
  it("requires explicit recovery after an expired pending step and does not dispatch during recovery", async () => {
    const i = investigation({
      status: "running",
      current_stage: "reproduction",
    });
    i.state.agent_steps.old_pending_key = "pending";
    i.state.active_steps.reproduction = "old_pending_key";
    i.stages = [
      {
        stage: "reproduction",
        fence: 1,
        expires_at: "2026-11-01T00:00:00Z",
        status: "running",
      },
    ];
    const { fetch } = serve(i);
    render(<InvestigationWorkspace id={id} />);
    await screen.findByText("Uncertain or interrupted execution");
    expect(
      (
        screen.getByRole("button", {
          name: "Enable a new attempt",
        }) as HTMLButtonElement
      ).disabled,
    ).toBe(true);
    fireEvent.click(
      screen.getByRole("checkbox", {
        name: /inspected the persisted activity/,
      }),
    );
    fireEvent.click(
      screen.getByRole("button", { name: "Enable a new attempt" }),
    );
    await waitFor(() =>
      expect(
        (
          screen.getByRole("button", {
            name: /Advance one step/,
          }) as HTMLButtonElement
        ).disabled,
      ).toBe(false),
    );
    expect(fetch.mock.calls.some((c) => c[0].endsWith("/step"))).toBe(false);
  });
  it("blocks recovery while a stage lease is still active", async () => {
    const i = investigation({ status: "running" });
    i.state.agent_steps.active_pending = "pending";
    i.state.active_steps.support = "active_pending";
    i.stages = [
      {
        stage: "support",
        fence: 1,
        expires_at: new Date(Date.now() + 60000).toISOString(),
        status: "running",
      },
    ];
    serve(i);
    render(<InvestigationWorkspace id={id} />);
    await screen.findByText("Uncertain or interrupted execution");
    expect(
      screen.queryByRole("button", { name: "Enable a new attempt" }),
    ).toBeNull();
  });
  it("sends only one step during rapid clicks and accepts a clean yield", async () => {
    const { fetch } = serve();
    let finish: (r: Response) => void = () => {};
    const fallback = fetch.getMockImplementation()!;
    fetch.mockImplementation((url: string, init?: RequestInit) =>
      url.endsWith("/step")
        ? new Promise<Response>((resolve) => {
            finish = resolve;
          })
        : fallback(url, init),
    );
    render(<InvestigationWorkspace id={id} />);
    const button = await screen.findByRole("button", {
      name: /Advance one step/,
    });
    await waitFor(() =>
      expect((button as HTMLButtonElement).disabled).toBe(false),
    );
    fireEvent.click(button);
    fireEvent.click(button);
    await waitFor(() =>
      expect(
        fetch.mock.calls.filter((c) => c[0].endsWith("/step")).length,
      ).toBe(1),
    );
    const call = fetch.mock.calls.find((c) => c[0].endsWith("/step"))!;
    const key = call[1].headers["Idempotency-Key"];
    const yielded = investigation({
      status: "awaiting_stage",
      event_sequence: 1,
    });
    yielded.state.agent_steps[key] = "completed";
    await act(async () => {
      finish(Response.json(yielded));
    });
    await screen.findByText(/Step acknowledged/);
    expect(localStorage.getItem(`supportbridge:step:${id}`)).toBeNull();
    expect(fetch.mock.calls.filter((c) => c[0].endsWith("/step")).length).toBe(
      1,
    );
  });
  it("retains an uncertain step across refresh and does not retry it", async () => {
    const { fetch, set } = serve();
    const fallback = fetch.getMockImplementation()!;
    fetch.mockImplementation(async (url: string, init?: RequestInit) => {
      if (url.endsWith("/step")) {
        const pending = investigation({
          status: "running",
          current_stage: "reproduction",
          model_call_count: 8,
          experiment_count: 2,
          event_sequence: 9,
        });
        const key = (init!.headers as Record<string, string>)[
          "Idempotency-Key"
        ];
        pending.state.agent_steps[key] = "pending";
        set(pending);
        return Response.json(
          { detail: "provider_failed_or_interrupted" },
          { status: 503 },
        );
      }
      return fallback(url, init);
    });
    const first = render(<InvestigationWorkspace id={id} />);
    const advance = await screen.findByRole("button", {
      name: /Advance one step/,
    });
    await waitFor(() =>
      expect((advance as HTMLButtonElement).disabled).toBe(false),
    );
    fireEvent.click(advance);
    await screen.findByText("Uncertain or interrupted execution");
    first.unmount();
    render(<InvestigationWorkspace id={id} />);
    await screen.findByText("Uncertain or interrupted execution");
    fireEvent.click(screen.getByRole("button", { name: /Refresh state/ }));
    expect(
      (
        screen.getByRole("button", {
          name: /Advance one step/,
        }) as HTMLButtonElement
      ).disabled,
    ).toBe(true);
    expect(fetch.mock.calls.filter((c) => c[0].endsWith("/step")).length).toBe(
      1,
    );
  });
  it("recognizes a completed receipt after a lost reply without replaying", async () => {
    const i = investigation({ event_sequence: 5 });
    i.state.agent_steps["lost_step_key"] = "completed";
    localStorage.setItem(`supportbridge:step:${id}`, "lost_step_key");
    const { fetch } = serve(i);
    render(<InvestigationWorkspace id={id} />);
    await screen.findByText("Checkout investigation");
    await waitFor(() =>
      expect(localStorage.getItem(`supportbridge:step:${id}`)).toBeNull(),
    );
    expect(fetch.mock.calls.some((c) => c[0].endsWith("/step"))).toBe(false);
  });
});

describe("evidence, hypotheses and verification", () => {
  it("renders actual submitted arguments, execution status and public revisions", () => {
    const events = [
      event(1, "tool_selected", {}, { tool_name: "search_policy_documents" }),
      event(
        2,
        "tool_arguments",
        { query: "checkout delivery", limit: 3 },
        { tool_name: "search_policy_documents" },
      ),
      event(
        3,
        "tool_result",
        { status: "received" },
        { tool_name: "search_policy_documents" },
      ),
      event(4, "hypothesis_revised", {
        hypothesis: "The initial explanation needs further testing.",
      }),
    ];
    render(
      <ActivityTimeline
        events={events}
        onSelect={vi.fn()}
        more={false}
        refresh={vi.fn()}
      />,
    );
    expect(
      screen.getByText(/checkout delivery/, { selector: ".arguments" }),
    ).toBeDefined();
    expect(screen.getByText("received")).toBeDefined();
    expect(
      screen.getByText("The initial explanation needs further testing."),
    ).toBeDefined();
  });
  it("shows a completed human decision without offering another approval", () => {
    const i = investigation({
      status: "completed",
      findings: { behavior: "verified_regression", cause: "suspected" },
    });
    const review = {
      ...readyReview,
      review: {
        investigation_id: id,
        decision: "approved" as const,
        reviewer_note: "Evidence reviewed",
        decided_at: "2026-11-28T21:34:00Z",
        escalation_id: evidenceId,
      },
    };
    render(
      <VerificationPanel
        investigation={i}
        review={review}
        busy={false}
        authorized
        onSelect={vi.fn()}
        onDecide={vi.fn()}
      />,
    );
    expect(screen.getByText("Human decision: approved")).toBeDefined();
    expect(screen.getByText(/Saved synthetic case:/)).toBeDefined();
    expect(
      screen.queryByRole("button", { name: "Approve engineering case" }),
    ).toBeNull();
  });
  it("does not compare different cart inputs or contradictory totals as a single difference", () => {
    const a = quoteEvidence();
    const b = quoteEvidence("v1.1", 10100);
    b.id = evidenceId.slice(0, -1) + "2";
    b.payload.request = {
      release: "v1.1",
      subtotal_cents: 12000,
      discount_percent: 15,
    };
    b.payload.response = {
      ...(b.payload.response as object),
      subtotal_cents: 12000,
    };
    const view = render(
      <CheckoutComparison
        evidence={[a, b]}
        onSelect={vi.fn()}
        pending={false}
      />,
    );
    expect(screen.queryByText("OBSERVED TOTAL DIFFERENCE")).toBeNull();
    b.payload.request = a.payload.request; // mismatched release must also be rejected.
    view.rerender(
      <CheckoutComparison
        evidence={[a, b]}
        onSelect={vi.fn()}
        pending={false}
      />,
    );
    expect(screen.queryByText("OBSERVED TOTAL DIFFERENCE")).toBeNull();
  });
  it("renders an interrupted run with completed investigators and no fabricated verifier completion", () => {
    const i = investigation({
      status: "running",
      current_stage: "reproduction",
    });
    i.state.stage_outputs = {
      support: {
        explanation: "Customer context gathered",
        evidence_ids: [],
        details: {},
      },
      repository: {
        explanation: "Suspected location identified",
        evidence_ids: [],
        details: {},
      },
    };
    render(
      <AgentPipeline
        investigation={i}
        events={[event(7, "error", {}, { stage: "reproduction" })]}
      />,
    );
    expect(screen.getAllByText("completed")).toHaveLength(2);
    expect(screen.getByText("interrupted")).toBeDefined();
    expect(screen.getByText("pending")).toBeDefined();
  });
  it("shows actual recorded checkout amounts without calculating expected results", () => {
    const second = {
      ...quoteEvidence("v1.1", 10100),
      id: "20000000-0000-4000-8000-000000000002",
    };
    render(
      <CheckoutComparison
        evidence={[quoteEvidence(), second]}
        onSelect={vi.fn()}
        pending={false}
      />,
    );
    expect(
      screen.getByText("$93.50", { selector: ".total-cell" }),
    ).toBeDefined();
    expect(
      screen.getByText("$101.00", { selector: ".total-cell" }),
    ).toBeDefined();
    expect(screen.queryByText("verified regression")).toBeNull();
  });
  it("does not display a successful price for an HTTP failure or mismatched input", () => {
    const e = quoteEvidence();
    e.payload.http_status = 503;
    expect(quoteFrom(e)).toBeNull();
    e.payload.http_status = 200;
    e.payload.request = {
      release: "v1.1",
      subtotal_cents: 11000,
      discount_percent: 15,
    };
    expect(quoteFrom(e)).toBeNull();
  });
  it("renders original evidence and neutralizes markup and unsafe links", () => {
    const e = quoteEvidence();
    e.category = "support_ticket";
    e.source_reference = "javascript:alert(1)";
    e.payload = {
      title: "Customer report",
      customer_message: "<script>secret()</script>",
    };
    const { container } = render(<EvidenceRecord evidence={e} />);
    expect(screen.getByText("<script>secret()</script>")).toBeDefined();
    expect(container.querySelector("script")).toBeNull();
    expect(screen.queryByRole("link")).toBeNull();
  });
  it("opens owned evidence from actual timeline IDs", async () => {
    const { fetch } = serve();
    const fallback = fetch.getMockImplementation()!;
    fetch.mockImplementation(async (url: string, init?: RequestInit) =>
      url.includes("/events?")
        ? Response.json({
            events: [
              event(
                1,
                "evidence_recorded",
                { category: "checkout_observation" },
                { evidence_ids: [evidenceId] },
              ),
            ],
            next_after: null,
          })
        : fallback(url, init),
    );
    render(<InvestigationWorkspace id={id} />);
    await screen.findByText("$93.50", { selector: ".total-cell" });
    fireEvent.click(screen.getByRole("button", { name: /20000000 ↗/ }));
    const drawer = screen.getByRole("dialog");
    expect(
      within(drawer).getByText("Original recorded evidence"),
    ).toBeDefined();
    expect(within(drawer).getByText(evidenceId)).toBeDefined();
  });
  it("shows unknown token usage instead of a fabricated complete total", () => {
    const result = usage(
      [
        event(1, "usage_recorded", {
          kind: "model",
          outcome: "succeeded",
          input_tokens: 100,
          output_tokens: 20,
        }),
        event(2, "usage_recorded", {
          kind: "model",
          outcome: "unknown",
          input_tokens: null,
          output_tokens: null,
        }),
      ],
      2,
    );
    expect(result).toEqual({ input: 100, output: 20, unknown: true });
  });
  it.each(["running", "failed", "completed", "environment_blocked"] as const)(
    "locks review for %s investigations",
    (status) => {
      const i = investigation({
        status,
        findings: { behavior: "verified_regression", cause: "suspected" },
      });
      render(
        <VerificationPanel
          investigation={i}
          review={readyReview}
          busy={false}
          authorized
          onSelect={vi.fn()}
          onDecide={vi.fn()}
        />,
      );
      expect(
        (
          screen.getByRole("button", {
            name: "Approve engineering case",
          }) as HTMLButtonElement
        ).disabled,
      ).toBe(true);
    },
  );
  it("requires owned refresh, host verification, a draft and explicit human confirmation", () => {
    const i = investigation({
      status: "awaiting_review",
      findings: { behavior: "verified_regression", cause: "unknown" },
    });
    expect(canReview(i, emptyReview)).toBe(false);
    const decide = vi.fn();
    const view = render(
      <VerificationPanel
        investigation={i}
        review={readyReview}
        busy={false}
        authorized={false}
        onSelect={vi.fn()}
        onDecide={decide}
      />,
    );
    expect(
      (
        screen.getByRole("button", {
          name: "Approve engineering case",
        }) as HTMLButtonElement
      ).disabled,
    ).toBe(true);
    view.rerender(
      <VerificationPanel
        investigation={i}
        review={readyReview}
        busy={false}
        authorized
        onSelect={vi.fn()}
        onDecide={decide}
      />,
    );
    fireEvent.click(screen.getByRole("checkbox"));
    fireEvent.change(screen.getByLabelText(/Reviewer note/), {
      target: { value: "Reviewed original observations" },
    });
    fireEvent.click(
      screen.getByRole("button", { name: "Approve engineering case" }),
    );
    expect(decide).toHaveBeenCalledWith(
      "approved",
      "Reviewed original observations",
    );
  });
  it("shows the accepted replay selected by host evidence IDs rather than the first quote", () => {
    const preliminary = "20000000-0000-4000-8000-000000000009";
    const i = investigation({
      findings: { behavior: "verified_regression", cause: "unknown" },
    });
    i.state.result = {
      evidence_ids: [evidenceId],
      checks: [
        { evidence_id: preliminary, stage: "verification" },
        { evidence_id: evidenceId, stage: "verification" },
      ],
    };
    render(
      <VerificationPanel
        investigation={i}
        review={null}
        busy={false}
        authorized
        onSelect={vi.fn()}
        onDecide={vi.fn()}
      />,
    );
    const accepted = screen.getByText(
      "Host-accepted fresh replay",
    ).parentElement!;
    expect(within(accepted).getByRole("button").title).toBe(evidenceId);
  });
  it("recognizes a challenge and only allows SHA-pinned source links", () => {
    const i = investigation();
    i.state.stage_outputs.verification = {
      explanation: "Retest requested",
      evidence_ids: [],
      details: { challenge: "Need a distinguishing observation" },
    };
    expect(stageState(i, "verification", [])).toBe("challenged");
    expect(
      safeSourceURL(
        `https://github.com/owner/repo/blob/${"a".repeat(40)}/sandbox/file.py#L9`,
      ),
    ).toBeDefined();
    for (const url of [
      "https://github.com/owner/repo/blob/main/file.py",
      "https://evil.example/a",
      "javascript:alert(1)",
      `https://github.com@evil.example/blob/${"a".repeat(40)}/a`,
    ])
      expect(safeSourceURL(url)).toBeUndefined();
  });
});


it.each([10, 15])(
  "renders the persisted %i-call allowance without assuming a default",
  (limit) => {
    render(
      <BudgetStrip
        investigation={investigation({ model_call_limit: limit })}
        events={[]}
      />,
    );
    const label = screen.getByText("Model reservations");
    expect(label.parentElement?.querySelector("strong")?.textContent).toBe(
      `0 / ${limit}`,
    );
  },
);

it.each([10, 15])(
  "blocks advancing at the persisted %i-call limit",
  async (limit) => {
    const i = investigation({
      model_call_limit: limit,
      model_call_count: limit,
    });
    const { fetch } = serve(i);
    render(<InvestigationWorkspace id={id} />);
    await screen.findByText(/The shared model-call budget is exhausted/);
    const advance = screen.getByRole("button", {
      name: /Advance one step/,
    }) as HTMLButtonElement;
    expect(advance.disabled).toBe(true);
    fireEvent.click(advance);
    expect(fetch.mock.calls.some((c) => c[0].endsWith("/step"))).toBe(false);
  },
);
