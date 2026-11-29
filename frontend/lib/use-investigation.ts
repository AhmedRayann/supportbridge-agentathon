"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { api, operationKey, readActivity } from "./investigation-api";
import {
  activeLease,
  canReview,
  clearIntent,
  hasUncertainStep,
  pendingIntent,
  rememberInvestigation,
  saveIntent,
  terminal,
} from "./investigation-view";
import type {
  ActivityEvent,
  Investigation,
  Review,
} from "./investigation-types";

const message = (e: unknown) =>
  e instanceof Error ? e.message : "The operation could not be confirmed.";

export function useInvestigation(id: string) {
  const [investigation, setInvestigation] = useState<Investigation | null>(
    null,
  );
  const [events, setEvents] = useState<ActivityEvent[]>([]);
  const [review, setReview] = useState<Review | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [blocked, setBlocked] = useState(false);
  const [fresh, setFresh] = useState(false);
  const [more, setMore] = useState(false);
  const cursor = useRef(0),
    fetching = useRef(false),
    mutating = useRef(false),
    alive = useRef(true),
    recovery = useRef(false);

  const refresh = useCallback(async () => {
    if (fetching.current) return;
    fetching.current = true;
    try {
      const inv = await api.investigation(id);
      const activity = await readActivity(id, cursor.current);
      const reviewData = await api.review(id);
      if (!alive.current) return;
      cursor.current = activity.cursor;
      setInvestigation((old) =>
        !old || old.event_sequence <= inv.event_sequence ? inv : old,
      );
      setEvents((old) =>
        [
          ...new Map(
            [...old, ...activity.events].map((e) => [e.sequence, e]),
          ).values(),
        ].sort((a, b) => a.sequence - b.sequence),
      );
      setReview(reviewData);
      setMore(activity.more);
      setError("");
      setFresh(true);
      const intent = pendingIntent(id);
      if (intent && inv.state.agent_steps[intent] === "completed")
        clearIntent(id);
      setBlocked(
        !!pendingIntent(id) || (hasUncertainStep(inv) && !recovery.current),
      );
      rememberInvestigation(id);
    } catch (e) {
      if (alive.current) {
        setError(message(e));
        setFresh(false);
      }
    } finally {
      fetching.current = false;
      if (alive.current) setLoading(false);
    }
  }, [id]);

  useEffect(() => {
    alive.current = true;
    const start = window.setTimeout(() => void refresh(), 0);
    const timer = window.setInterval(() => {
      if (!document.hidden) void refresh();
    }, 5000);
    const onStorage = (e: StorageEvent) => {
      if (e.key === `supportbridge:step:${id}`) void refresh();
    };
    window.addEventListener("storage", onStorage);
    return () => {
      alive.current = false;
      window.clearTimeout(start);
      window.clearInterval(timer);
      window.removeEventListener("storage", onStorage);
    };
  }, [id, refresh]);

  async function advance() {
    if (
      mutating.current ||
      !investigation ||
      !fresh ||
      blocked ||
      investigation.model_call_count >= investigation.model_call_limit ||
      terminal(investigation) ||
      activeLease(investigation)
    )
      return;
    mutating.current = true;
    setBusy(true);
    setNotice("");
    setError("");
    const execute = async () => {
      // Re-read intention inside the cross-tab lock; never dispatch two new keys together.
      if (pendingIntent(id)) {
        setBlocked(true);
        return;
      }
      const key = operationKey();
      saveIntent(id, key);
      setBlocked(true);
      try {
        const inv = await api.step(id, key);
        if (alive.current) setInvestigation(inv);
        if (inv.state.agent_steps[key] === "completed") {
          clearIntent(id);
          recovery.current = false;
          const failed = Object.values(inv.state.agent_steps).includes(
            "interrupted",
          );
          if (alive.current)
            setNotice(
              failed
                ? "The backend acknowledged this step. Inspect interrupted attempts before continuing."
                : "Step acknowledged. Inspect recorded activity before advancing again.",
            );
        } else if (alive.current)
          setNotice(
            "The reply did not acknowledge a completed step receipt. Inspect persisted state; no retry was sent.",
          );
      } catch (e) {
        if (alive.current) {
          setNotice(
            message(e) +
              " No retry was sent. The reservation may remain consumed.",
          );
          setBlocked(true);
        }
      }
    };
    try {
      if (navigator.locks)
        await navigator.locks.request(
          `supportbridge:step:${id}`,
          { ifAvailable: true },
          async (lock) => {
            if (lock) await execute();
            else
              setNotice(
                "Another tab owns this execution action. Refresh to inspect its progress.",
              );
          },
        );
      else await execute(); // SQL leases remain authoritative on browsers without Web Locks.
    } catch (e) {
      if (alive.current) {
        setError(message(e));
        setBlocked(true);
      }
    } finally {
      mutating.current = false;
      if (alive.current) {
        setBusy(false);
        await refresh();
      }
    }
  }

  async function acknowledgeRecovery() {
    if (
      !investigation ||
      !fresh ||
      activeLease(investigation) ||
      busy ||
      mutating.current ||
      terminal(investigation)
    )
      return;
    mutating.current = true;
    setBusy(true);
    // Check current leases under the same browser lock. This only enables a new step.
    const inspect = async () => {
      const current = await api.investigation(id);
      setInvestigation(current);
      if (activeLease(current) || terminal(current)) {
        setNotice(
          "The backend state changed. Inspect current activity before enabling another attempt.",
        );
        return;
      }
      clearIntent(id);
      recovery.current = true;
      setBlocked(false);
      setNotice(
        "A new bounded attempt is enabled. Prior attempts and consumed budgets remain recorded. No action has been dispatched.",
      );
    };
    try {
      if (navigator.locks)
        await navigator.locks.request(
          `supportbridge:step:${id}`,
          { ifAvailable: true },
          async (lock) => {
            if (lock) await inspect();
            else
              setNotice(
                "Another tab is still executing. Recovery was not enabled.",
              );
          },
        );
      else await inspect();
    } catch (e) {
      setError(message(e));
      setFresh(false);
    } finally {
      mutating.current = false;
      setBusy(false);
    }
  }
  async function decide(decision: "approved" | "rejected", note: string) {
    if (
      mutating.current ||
      !investigation ||
      !fresh ||
      !canReview(investigation, review)
    )
      return;
    mutating.current = true;
    setBusy(true);
    setNotice("");
    try {
      await api.decide(id, decision, note);
      setNotice(`Human review recorded: ${decision}.`);
    } catch (e) {
      setNotice(
        message(e) + " Refresh the review record before another decision.",
      );
      setFresh(false);
    } finally {
      mutating.current = false;
      setBusy(false);
      await refresh();
    }
  }
  return {
    investigation,
    events,
    review,
    error,
    notice,
    loading,
    busy,
    blocked,
    fresh,
    more,
    refresh,
    advance,
    acknowledgeRecovery,
    decide,
  };
}
