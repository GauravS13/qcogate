/**
 * First-time-user walkthrough: state and step definitions.
 *
 * Auto-open: the tour opens once on the first visit. "Seen" is remembered in localStorage under
 * `qcogate.tour.v1`. Every storage access is wrapped in try/catch so the app works when storage is blocked
 * (in that case the tour simply opens on each fresh page load).
 *
 * Suppression flag: add `tour=off` to the URL query to stop the tour opening automatically, for example
 * `#/monitor?tour=off`. Use it when recording a demo video or taking screenshots. The "Take the tour" button
 * still works when the flag is present.
 */
export const TOUR_STORAGE_KEY = "qcogate.tour.v1";

export function hasSeenTour(): boolean {
  try {
    return window.localStorage.getItem(TOUR_STORAGE_KEY) === "1";
  } catch {
    return false;
  }
}

export function markTourSeen(): void {
  try {
    window.localStorage.setItem(TOUR_STORAGE_KEY, "1");
  } catch {
    /* storage blocked: nothing to remember */
  }
}

/** True when the URL carries `tour=off`, either in the hash route query (#/monitor?tour=off) or the real query string. */
export function tourSuppressed(): boolean {
  try {
    const hashQuery = window.location.hash.split("?")[1] ?? "";
    return new URLSearchParams(hashQuery).get("tour") === "off" || new URLSearchParams(window.location.search).get("tour") === "off";
  } catch {
    return false;
  }
}

export interface TourStep {
  /** Matches a `data-tour="<key>"` attribute on the target element. */
  key: string;
  title: string;
  body: string;
  /** Route to show this step on. "first-investigation" means the detail page of the first investigation in the list. */
  to: string | "first-investigation";
}

export const TOUR_STEPS: TourStep[] = [
  { key: "stop", to: "/", title: "STOP ALL",
    body: "You can stop everything at any time. It cancels running work and blocks new actions until a person resets it." },
  { key: "llm", to: "/", title: "LLM status",
    body: "This shows whether the language model is reachable. If it is down, runs wait, retry, then hand over to a person." },
  { key: "overview-stats", to: "/", title: "Overview",
    body: "Open shipments, holds and items needing review at a glance. Only a human can release a hold." },
  { key: "monitor-feed", to: "/monitor", title: "Live monitor",
    body: "Watch the agent work, step by step. Every line is a hash-chained audit event." },
  { key: "investigations", to: "/investigations", title: "Investigations",
    body: "One per supplier email. A failed or cancelled run never counts as a pass." },
  { key: "findings", to: "first-investigation", title: "Findings and evidence",
    body: "Every finding links to the exact quote in the supplier's document. A compliant result stays pending human sign-off." },
  { key: "tasks", to: "/tasks", title: "Broker tasks",
    body: "Evidence packs for a broker or reviewer to decide on. The agent prepares them but cannot release goods." },
  { key: "regulations", to: "/regulations", title: "Regulations",
    body: "Real Gazette orders decide whether a QCO is in force. A newly verified order re-checks open shipments with no new LLM call." },
  { key: "audit-verify", to: "/audit", title: "Audit trail",
    body: "Verify the chain to check that no event was edited or removed." },
];
