/** Where each kind of work appears in the network. The map is ours: real models have no such places, and the names
 *  belong to the workflow, not to anatomy. */
import type { Activity, RunState } from "../lib/run";
import type { Agent } from "../types";

export type Vec = readonly [number, number, number];
export interface Region { id: string; name: string; covers: string; hubs: readonly Vec[] }
/** Unit space: x to the right, y up, z to the front. The two independent reviewers sit in opposite hemispheres. */
export const REGIONS = [
  { id: "control", name: "Control", covers: "Controller, hand-overs and the GPU slot", hubs: [[0, 0.02, 0]] },
  { id: "plan", name: "Preparation", covers: "Triage, requirements and plan", hubs: [[-0.3, 0.26, 0.82], [0.3, 0.26, 0.82]] },
  { id: "code", name: "Coding", covers: "The coder and its sessions", hubs: [[-0.62, 0.32, 0.28]] },
  { id: "work", name: "Workspace and tools", covers: "Workspace setup and tool calls", hubs: [[0.62, 0.32, 0.28]] },
  { id: "test", name: "Testing", covers: "Reproduction and test runs", hubs: [[-0.32, 0.1, -0.86], [0.32, 0.1, -0.86]] },
  { id: "review-a", name: "First reviewer", covers: "One of the two independent reviews", hubs: [[-0.6, -0.27, 0.2]] },
  { id: "review-b", name: "Second reviewer", covers: "One of the two independent reviews", hubs: [[0.6, -0.27, 0.2]] },
  { id: "judge", name: "Decision rules", covers: "Aggregator and quality gate", hubs: [[-0.22, 0.64, -0.28], [0.22, 0.64, -0.28]] },
  { id: "human", name: "Human approval", covers: "The person who decides", hubs: [[-0.24, -0.52, -0.62], [0.24, -0.52, -0.62]] },
  { id: "talk", name: "Chat", covers: "Answers to chat messages", hubs: [[-0.58, 0.18, -0.42], [0.58, 0.18, -0.42]] },
] as const satisfies readonly Region[];
export type RegionId = (typeof REGIONS)[number]["id"];
export const indexOf = (id: RegionId): number => REGIONS.findIndex((r) => r.id === id);

const AGENTS: Record<string, RegionId> = {
  controller: "control", triage: "plan", requirements: "plan", planner: "plan", workspace: "work", reproduce: "test",
  coder: "code", support: "code", tests: "test", panel: "control", aggregator: "judge", gate: "judge", human: "human", "answer-review": "judge" };

/** Reviewers keep the order in which the run lists them. A further reviewer shares the second place. */
export function regionOf(agent: string, agents: readonly Agent[]): RegionId {
  const known = AGENTS[agent.split("#")[0]!];
  if (known) return known;
  const place = agents.filter((a) => a.kind === "reviewer").findIndex((a) => a.id === agent);
  return place < 0 ? "control" : place === 0 ? "review-a" : "review-b";
}

export interface Hold { activity: Activity; agent: string | null }
/** What is under way in each region now, from the recorded state of its agents. A state, so it glows steadily. */
export function holdsOf(state: RunState | null): Map<RegionId, Hold> {
  const out = new Map<RegionId, Hold>();
  const agents = state?.agents.map((a) => a.agent) ?? [];
  for (const a of state?.agents ?? []) {
    if (a.activity === "idle" || a.agent.iteration !== null || a.agent.id === "controller") continue;
    const region = regionOf(a.agent.id, agents);
    if (region !== "control" && !out.has(region)) out.set(region, { activity: a.activity, agent: a.agent.name });
  }
  return out;
}
/** The hand-overs the workflow makes. Every one has a pathway, whatever the model. */
export const PATHWAYS: readonly (readonly [RegionId, RegionId])[] = [
  ...(["plan", "code", "work", "test", "review-a", "review-b", "judge", "human", "talk"] as const).map((r) => ["control", r] as const),
  ["code", "test"], ["test", "review-a"], ["test", "review-b"], ["review-a", "judge"], ["review-b", "judge"], ["judge", "code"], ["judge", "human"]];
