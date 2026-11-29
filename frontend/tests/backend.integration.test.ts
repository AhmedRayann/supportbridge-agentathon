// @vitest-environment node
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { api } from "@/lib/investigation-api";

// Opt-in against the task-owned, AI-disabled disposable backend only.
const origin = process.env.SUPPORTBRIDGE_TEST_ORIGIN;
const enabled = process.env.SUPPORTBRIDGE_DISPOSABLE_TEST === "1" && !!origin;
describe
  .skipIf(!enabled)
  .sequential("actual FastAPI / PostgreSQL contracts", () => {
    const nativeFetch = globalThis.fetch;
    let cookie = "",
      id = "";
    const key = "frontend_contract_create_001";
    beforeAll(() => {
      if (!origin || !/^http:\/\/127\.0\.0\.1:[0-9]+$/.test(origin))
        throw new Error(
          "Integration tests require an explicit disposable loopback backend.",
        );
      vi.stubGlobal("fetch", async (path: string, init?: RequestInit) => {
        const headers = new Headers(init?.headers);
        if (cookie) headers.set("Cookie", cookie);
        if (init?.method === "POST")
          headers.set("Origin", "http://127.0.0.1:3013");
        const response = await nativeFetch(origin + path, { ...init, headers });
        const issued = response.headers.get("set-cookie");
        if (issued) cookie = issued.split(";")[0];
        return response;
      });
    });
    afterAll(() => vi.unstubAllGlobals());
    it("bootstraps an HTTP-only owned session", async () => {
      const session = await api.bootstrap();
      expect(session.id).toMatch(/^[0-9a-f-]{36}$/);
      expect(cookie.startsWith("sb_session=")).toBe(true);
    });
    it("creates and idempotently reads the same pending investigation", async () => {
      const run = await api.create(
        "Synthetic frontend contract smoke check",
        "TKT-1001",
        key,
      );
      id = run.id;
      const repeated = await api.create(
        "Synthetic frontend contract smoke check",
        "TKT-1001",
        key,
      );
      expect(repeated.id).toBe(id);
      expect((await api.investigation(id)).status).toBe("pending");
      expect(run.model_call_count).toBe(0);
      expect(run.model_call_limit).toBe(15);
      expect(run.experiment_limit).toBe(8);
      expect(repeated.model_call_limit).toBe(15);
    });
    it("reads real creation events and the empty review contract", async () => {
      const events = await api.events(id, 0);
      expect(events.events[0].event_type).toBe("investigation_created");
      expect(events.next_after).toBeNull();
      expect(await api.review(id)).toEqual({ draft: null, review: null });
    });
    it("rejects premature approval and preserves the pending investigation", async () => {
      await expect(
        api.decide(id, "approved", "Not eligible"),
      ).rejects.toMatchObject({ status: 409 });
      expect((await api.investigation(id)).status).toBe("pending");
    });
    it("fails closed with AI disabled and consumes no model calls", async () => {
      await expect(
        api.step(id, "frontend_contract_step_001"),
      ).rejects.toMatchObject({ status: 503 });
      const run = await api.investigation(id);
      expect(run.model_call_count).toBe(0);
      expect(run.experiment_count).toBe(0);
    });
    it("denies evidence that is not recorded for the investigation", async () => {
      await expect(
        api.evidence(id, "20000000-0000-4000-8000-000000000099"),
      ).rejects.toMatchObject({ status: 404 });
    });
    it("rejects cross-origin writes and unauthenticated reads", async () => {
      const deniedOrigin = await nativeFetch(origin + "/svc/api/sessions", {
        method: "POST",
        headers: { Origin: "https://untrusted.example" },
      });
      expect(deniedOrigin.status).toBe(403);
      const deniedRead = await nativeFetch(
        origin + `/svc/api/investigations/${id}`,
      );
      expect(deniedRead.status).toBe(401);
    });
  });
