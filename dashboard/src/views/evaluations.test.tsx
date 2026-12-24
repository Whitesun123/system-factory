import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { api } from "../lib/api";
import type { EvaluationHead, EvaluationSummary } from "../types";
import { Evaluations } from "./Evaluations";

const rate = (count: number, of: number) => ({ count, of, rate: of ? count / of : null });
const head = (run_id: string, kind = "reviews"): EvaluationHead => ({ run_id, readable: true, problems: [], kind, label: "", execution: "simulated", created_at: 0, repetitions: 1, suite: "held-out", cases: 20, subjects: ["panel"] });
const summary = (run_id: string): EvaluationSummary => ({
  run_id, kind: "reviews", execution: "simulated", source: null, problems: [], repetitions: 1, suite: { name: "held-out", version: "v", size: 20, cases: 20, held_out: true },
  subjects: [{ subject: "panel", simulated: true, counts: { planned: 20, attempted: 18, completed: 17, failed: 1, skipped: 2, not_attempted: 0, escalated: 3 },
    raw: { false_approvals: rate(4, 9), escalations: rate(0, 17) }, verified: { false_approvals: rate(1, 9), escalations: rate(3, 17) }, latency: { total: null, queue: null, load: null }, decode_tokens_per_second: null }],
  memory: { peak_vram_mib: null }, false_approvals: [{ case: "leap-defect", category: "boundary condition", subject: "panel", repetition: 1 }] });

const side = (run_id: string) => ({ run_id, subject: "panel", execution: "simulated", simulated: true, planned: 2, completed: 1, failed: 0 });

beforeEach(() => {
  vi.restoreAllMocks();
  vi.spyOn(api, "benchmarks").mockResolvedValue({ report: null });
});

it("shows figures with their denominators, and unknown ones as not recorded", async () => {
  vi.spyOn(api, "evaluations").mockResolvedValue([head("a"), { run_id: "broken", readable: false, problems: ["cannot be read"] }]);
  vi.spyOn(api, "evaluation").mockResolvedValue(summary("a"));
  render(<Evaluations />);
  expect(await screen.findByText("Simulated, no model was asked")).toBeTruthy();
  expect(screen.getByText("cannot be read")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Show run a" }));
  expect(await screen.findByText("1 of 9")).toBeTruthy();
  expect(screen.getByRole("row", { name: "False approvals, before the checks were run 4 of 9" })).toBeTruthy();
  expect(screen.getByText(/say nothing about a model/)).toBeTruthy();
  expect(screen.getByText(/Peak GPU memory: not recorded/)).toBeTruthy();
  expect(screen.getByText(/leap-defect \(boundary condition\)/)).toBeTruthy();
  expect(screen.queryByLabelText(/Compare with/)).toBeNull();
});

it("compares two runs and names the reasons against relying on it", async () => {
  vi.spyOn(api, "evaluations").mockResolvedValue([head("c"), head("b"), head("t", "tasks"), head("a")]);
  vi.spyOn(api, "evaluation").mockImplementation((id) => Promise.resolve(summary(id)));
  const compare = vi.spyOn(api, "compareEvaluations").mockResolvedValue({ before: side("a"), after: side("b"), lost: [{ case: "leap-defect", repetition: 1, reason: "not attempted" }], shared: 0, shared_cases: 0, varied: [], against: ["the two runs share no completed trial"], results: null, changes: [] });
  render(<Evaluations />);
  fireEvent.click(await screen.findByRole("button", { name: "Show run a" }));
  const choices = await screen.findByLabelText(/Compare with/);
  expect([...choices.querySelectorAll("option")].map((o) => o.value)).toEqual(["", "c", "b"]);  // later, and of the same kind
  fireEvent.change(choices, { target: { value: "b" } });
  expect(await screen.findByText("the two runs share no completed trial")).toBeTruthy();
  expect(compare).toHaveBeenCalledWith("a", "b");
  expect(screen.getByText("leap-defect, repetition 1: not attempted")).toBeTruthy();
  expect(screen.getByRole("columnheader", { name: /^b.*panel, 1 of 2 completed/ })).toBeTruthy();
});

it("drops an answer that arrives after another run was chosen", async () => {
  vi.spyOn(api, "evaluations").mockResolvedValue([head("a"), head("b")]);
  let late: (s: EvaluationSummary) => void = () => {};
  vi.spyOn(api, "evaluation").mockImplementation((id) => (id === "a" ? new Promise((r) => { late = r; }) : Promise.resolve({ ...summary("b"), problems: ["second"] })));
  render(<Evaluations />);
  fireEvent.click(await screen.findByRole("button", { name: "Show run a" }));
  fireEvent.click(screen.getByRole("button", { name: "Show run b" }));
  await screen.findByText("second");
  late({ ...summary("a"), problems: ["first"] });
  await waitFor(() => expect(screen.queryByText("first")).toBeNull());
  expect(screen.getByText("second")).toBeTruthy();
});

it("says that a request failed, and asks again on request", async () => {
  const list = vi.spyOn(api, "evaluations").mockRejectedValueOnce(new Error("The local server did not answer.")).mockResolvedValue([]);
  render(<Evaluations />);
  expect(await screen.findByText("The local server did not answer.")).toBeTruthy();
  expect(screen.queryByText(/There is no evaluation/)).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Try again" }));
  expect(await screen.findByText(/There is no evaluation/)).toBeTruthy();
  expect(list).toHaveBeenCalledTimes(2);
});
