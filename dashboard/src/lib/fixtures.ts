/** Records for unit tests only. */
import type { Agent, Run, Span } from "../types";

export const agent = (id: string, kind: Agent["kind"], parent: string | null = "controller", more: Partial<Agent> = {}): Agent =>
  ({ id, name: id, kind, parent, execution: null, status: null, model: null, iteration: null, since: null, ...more });
export const span = (id: string, who: string, kind: Span["kind"], start: number, end: number | null, status = "succeeded", more: Partial<Span> = {}): Span =>
  ({ id, agent: who, kind, label: id, start, end, status, iteration: null, detail: {}, ...more });
export const aRun = (more: Partial<Run> = {}): Run => ({
  id: 1, origin: "live", title: "t", source: "s", project: "p", kind: "bug", state: "running", step: null, mode: "simulated", execution: null,
  profile: null, labels: [], actions: [], created_at: 100, started_at: 101, finished_at: null, updated_at: 101, error: null, budget: null,
  usage: null, body: "", spans: [], messages: [], events: [], iterations: [], reviews: [], approvals: [], cursor: 0, diffs: [], receipts: [], decision: null,
  agents: [agent("controller", "control", null), agent("coder", "coder"), agent("panel", "control"), agent("reviewer:a", "reviewer", "panel"), agent("coder#1", "session", "coder", { iteration: 1, since: 110 })], ...more });
