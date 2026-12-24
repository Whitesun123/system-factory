/** Which workflows the sidebar lists. */
import type { RunHead } from "../types";

export type StateFilter = "all" | "attention" | "active" | "finished";
export interface RunFilter { text: string; state: StateFilter; project: string; mode: string }
export const NO_FILTER: RunFilter = { text: "", state: "all", project: "", mode: "" };

/** A person can do something about it now: decide, or look at why it stopped. */
export const needsAttention = (state: string) => ["awaiting_approval", "blocked", "failed"].includes(state);
export const isActive = (r: { state: string }) => ["queued", "running", "awaiting_approval"].includes(r.state);
export const isFiltered = (f: RunFilter) => f.text.trim() !== "" || f.state !== "all" || f.project !== "" || f.mode !== "";

export function matches(r: RunHead, f: RunFilter): boolean {
  const wanted = f.text.trim().toLowerCase();
  if (wanted && !`#${r.id} ${r.title}`.toLowerCase().includes(wanted)) return false;
  if (f.project && r.project !== f.project) return false;
  if (f.mode && (r.mode ?? "unknown") !== f.mode) return false;
  return f.state === "all" || (f.state === "attention" ? needsAttention(r.state) : f.state === "active" ? isActive(r) : !isActive(r));
}
