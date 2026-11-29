"use client";

import { useRef, useState, useSyncExternalStore, type FormEvent } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { api, ApiError, isUUID, operationKey } from "@/lib/investigation-api";
import {
  recentInvestigations,
  rememberInvestigation,
} from "@/lib/investigation-view";

// A customer allegation from the public synthetic demo, never an investigation result.
export const sampleComplaint =
  "The demo store cart showed $110.00 of merchandise and SAVE15 at 15%. The confirmation total was $101.00. Our buyer says the bank app shows two entries and thinks the payment was duplicated. We expected a lower amount after the promotion. The merchant console shows checkout v1.1. Order ORD-4101.";
const subscribe = (notify: () => void) => {
  window.addEventListener("storage", notify);
  return () => window.removeEventListener("storage", notify);
};
const creationSnapshot = () => {
  try {
    return !!sessionStorage.getItem("supportbridge:create");
  } catch {
    return false;
  }
};
const recentSnapshot = () => JSON.stringify(recentInvestigations());

export function StartForm({ onCreated }: { onCreated: (id: string) => void }) {
  const [complaint, setComplaint] = useState(sampleComplaint);
  const [ticket, setTicket] = useState("TKT-1001");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [uncertain, setUncertain] = useState(false);
  const [resume, setResume] = useState("");
  const pending = useRef(false);
  const savedCreation = useSyncExternalStore(
    subscribe,
    creationSnapshot,
    () => false,
  );
  const creationBlocked = uncertain || savedCreation;
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (pending.current || savedCreation) return;
    pending.current = true;
    setBusy(true);
    setError("");
    let sent = false;
    try {
      const owner = await api.bootstrap();
      const key = operationKey();
      // Persist before dispatch. A lost creation reply must never silently create another run.
      sessionStorage.setItem(
        "supportbridge:create",
        JSON.stringify({
          key,
          owner: owner.id,
          complaint: complaint.trim(),
          ticket: ticket.trim() || null,
        }),
      );
      sent = true;
      const result = await api.create(
        complaint.trim(),
        ticket.trim() || null,
        key,
      );
      sessionStorage.removeItem("supportbridge:create");
      rememberInvestigation(result.id);
      onCreated(result.id);
    } catch (e) {
      setError(
        e instanceof Error
          ? e.message
          : "Investigation creation could not be confirmed.",
      );
      if (sent && !(e instanceof ApiError && e.status >= 400 && e.status < 500))
        setUncertain(true);
      else {
        try {
          sessionStorage.removeItem("supportbridge:create");
        } catch {
          /* No creation was sent when operation storage was unavailable. */
        }
        pending.current = false;
      }
    } finally {
      setBusy(false);
    }
  }
  async function recoverCreation() {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      const saved = JSON.parse(
        sessionStorage.getItem("supportbridge:create") || "null",
      );
      if (
        !saved ||
        typeof saved.key !== "string" ||
        !isUUID(saved.owner) ||
        typeof saved.complaint !== "string" ||
        !(saved.ticket === null || typeof saved.ticket === "string")
      )
        throw new Error(
          "The original creation request is unavailable. Open a known investigation link instead.",
        );
      const owner = await api.bootstrap();
      if (owner.id !== saved.owner)
        throw new Error(
          "The original session is no longer available. Its investigation cannot be recovered or transferred to this session.",
        );
      const result = await api.create(saved.complaint, saved.ticket, saved.key);
      sessionStorage.removeItem("supportbridge:create");
      rememberInvestigation(result.id);
      onCreated(result.id);
    } catch (e) {
      setError(
        e instanceof Error
          ? e.message
          : "Creation recovery could not be confirmed.",
      );
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      <form onSubmit={submit} className="start-form">
        <div className="panel-heading">
          <span className="eyebrow">NEW INVESTIGATION</span>
          <span className="badge neutral">Synthetic demo</span>
        </div>
        <h2>Start with the customer’s report.</h2>
        <p className="muted">
          Give the specialists a symptom to investigate. Their findings must
          earn their evidence.
        </p>
        <label htmlFor="complaint">Customer complaint</label>
        <textarea
          id="complaint"
          value={complaint}
          onChange={(e) => setComplaint(e.target.value)}
          required
          maxLength={4000}
          rows={6}
          disabled={busy || creationBlocked}
        />
        <div className="form-row">
          <div>
            <label htmlFor="ticket">
              Support ticket <span className="muted">(optional)</span>
            </label>
            <input
              id="ticket"
              value={ticket}
              onChange={(e) => setTicket(e.target.value)}
              pattern="TKT-[0-9]{4}"
              maxLength={8}
              placeholder="TKT-1001"
              disabled={busy || creationBlocked}
            />
          </div>
          <p className="field-hint">
            Only synthetic information.
            <br />
            No customer or payment credentials.
          </p>
        </div>
        {error && (
          <p role="alert" className="notice danger">
            {error}
          </p>
        )}
        {creationBlocked && (
          <div className="notice warning" role="status">
            Creation may have reached the backend. Automatic retries are
            disabled. Open a known investigation link below; do not submit
            another run until the outcome is confirmed.
            <button
              type="button"
              className="button secondary"
              disabled={busy}
              onClick={() => void recoverCreation()}
            >
              Recover creation response
            </button>
          </div>
        )}
        <div className="form-bottom">
          <span className="muted">
            Creation does not call a model.
            <br />
            You control each execution step.
          </span>
          <button
            className="button primary"
            disabled={busy || creationBlocked || !complaint.trim()}
            type="submit"
          >
            {busy ? "Creating…" : "Create investigation"}
            <span aria-hidden="true">↗</span>
          </button>
        </div>
      </form>
      <form
        className="resume-form"
        onSubmit={(e) => {
          e.preventDefault();
          if (isUUID(resume.trim())) onCreated(resume.trim().toLowerCase());
        }}
      >
        <label htmlFor="resume">Open an investigation by ID</label>
        <div className="inline-form">
          <input
            id="resume"
            placeholder="Investigation UUID"
            value={resume}
            onChange={(e) => setResume(e.target.value)}
            pattern="[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
            required
          />
          <button className="button secondary">Open</button>
        </div>
        <small className="muted">
          Requires the original browser session. An ID does not grant access.
        </small>
      </form>
    </>
  );
}

export default function StartInvestigation() {
  const router = useRouter();
  const snapshot = useSyncExternalStore(subscribe, recentSnapshot, () => "[]");
  const recent = JSON.parse(snapshot) as string[];
  return (
    <>
      <StartForm onCreated={(id) => router.push(`/investigations/${id}`)} />
      {recent.length > 0 && (
        <section className="recent">
          <h2>Recently opened in this browser</h2>
          <p className="muted">
            Navigation history only. The backend verifies session ownership.
          </p>
          {recent.map((id) => (
            <Link
              key={id}
              href={`/investigations/${id}`}
              className="recent-link"
            >
              <span className="mono">{id}</span>
              <span aria-hidden="true">↗</span>
            </Link>
          ))}
        </section>
      )}
    </>
  );
}
