import { afterEach, describe, expect, it, vi } from "vitest";
import { api, readActivity } from "./investigation-api";
import { event, evidenceId, id, investigation } from "@/tests/fixtures";

afterEach(() => vi.unstubAllGlobals());
describe("owned investigation API", () => {
  it("creates with same-origin cookies and an idempotency key, never owner/engine fields", async () => {
    const fetch = vi.fn().mockResolvedValue(Response.json(investigation()));
    vi.stubGlobal("fetch", fetch);
    await api.create("Customer report", "TKT-1001", "create_key_001");
    expect(fetch).toHaveBeenCalledWith(
      "/svc/api/investigations",
      expect.objectContaining({
        method: "POST",
        credentials: "same-origin",
        cache: "no-store",
        body: JSON.stringify({
          complaint: "Customer report",
          ticket_id: "TKT-1001",
        }),
        headers: expect.objectContaining({
          "Idempotency-Key": "create_key_001",
        }),
      }),
    );
  });
  it("sends one bounded step with no engine, budget or tool overrides", async () => {
    const fetch = vi.fn().mockResolvedValue(Response.json(investigation()));
    vi.stubGlobal("fetch", fetch);
    await api.step(id, "step_key_0001");
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(fetch).toHaveBeenCalledWith(
      `/svc/api/investigations/${id}/step`,
      expect.objectContaining({
        body: "{}",
        headers: expect.objectContaining({
          "Idempotency-Key": "step_key_0001",
        }),
      }),
    );
  });
  it.each([401, 403, 404, 409, 429, 503])(
    "does not retry HTTP %s or echo raw server content",
    async (status) => {
      const fetch = vi
        .fn()
        .mockResolvedValue(
          Response.json({ detail: "sensitive-provider-response" }, { status }),
        );
      vi.stubGlobal("fetch", fetch);
      await expect(api.step(id, "step_key_0001")).rejects.not.toThrow(
        "sensitive-provider-response",
      );
      expect(fetch).toHaveBeenCalledTimes(1);
    },
  );
  it("does not bootstrap/rotate a session during owned reads", async () => {
    const fetch = vi
      .fn()
      .mockResolvedValue(new Response(null, { status: 401 }));
    vi.stubGlobal("fetch", fetch);
    await expect(api.investigation(id)).rejects.toThrow("expired");
    expect(fetch).toHaveBeenCalledTimes(1);
  });
  it("rejects malformed or cross-investigation responses", async () => {
    const fetch = vi
      .fn()
      .mockResolvedValueOnce(Response.json({ status: "completed" }))
      .mockResolvedValueOnce(Response.json(investigation({ id: evidenceId })));
    vi.stubGlobal("fetch", fetch);
    await expect(api.investigation(id)).rejects.toThrow("unexpected");
    await expect(api.investigation(id)).rejects.toThrow("unexpected");
  });
  it("rejects invalid IDs before any request", () => {
    const fetch = vi.fn();
    vi.stubGlobal("fetch", fetch);
    expect(() => api.investigation("../another/path")).toThrow("Invalid");
    expect(() => api.evidence(id, "POL-110-S2")).toThrow("Invalid");
    expect(fetch).not.toHaveBeenCalled();
  });
  it("follows actual event cursors and retains records", async () => {
    const fetch = vi
      .fn()
      .mockResolvedValueOnce(
        Response.json({ events: [event(1, "tool_selected")], next_after: 1 }),
      )
      .mockResolvedValueOnce(
        Response.json({
          events: [event(2, "tool_arguments", { query: "checkout" })],
          next_after: null,
        }),
      );
    vi.stubGlobal("fetch", fetch);
    const result = await readActivity(id, 0);
    expect(result.events.map((e) => e.sequence)).toEqual([1, 2]);
    expect(result.cursor).toBe(2);
    expect(result.more).toBe(false);
    expect(fetch.mock.calls[1][0]).toContain("after=1");
  });
  it("bounds pagination to four reads without starting a step", async () => {
    let n = 0;
    const fetch = vi.fn().mockImplementation(() => {
      n++;
      return Promise.resolve(
        Response.json({ events: [event(n, "tool_selected")], next_after: n }),
      );
    });
    vi.stubGlobal("fetch", fetch);
    expect((await readActivity(id, 0)).more).toBe(true);
    expect(fetch).toHaveBeenCalledTimes(4);
  });
});
