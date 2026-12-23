import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { aRun } from "./lib/fixtures";
import { focusedId, loadRun, momentOf, seek, tick, useStore } from "./store";

const initial = useStore.getState();
beforeEach(() => useStore.setState({ ...initial, mode: "live" }));
afterEach(() => vi.unstubAllGlobals());

it("replays any run, not only the latest one of a conversation", () => {
  const first = aRun({ id: 1, state: "approved", finished_at: 200, updated_at: 200 }), second = aRun({ id: 2, state: "approved", finished_at: 200, updated_at: 200 });
  useStore.setState({ loaded: { 1: first, 2: second }, runs: [second, first] });
  seek(first, 100, true);
  for (let t = 1000; t <= 3000; t += 16) tick(t);
  expect(momentOf(first)).toBeGreaterThan(101.8);
  expect(focusedId(useStore.getState())).toBe(1);
});

it("does not let an older answer replace a newer one", async () => {
  const answers: ((r: unknown) => void)[] = [];
  vi.stubGlobal("fetch", () => new Promise((resolve) => answers.push((run) => resolve({ ok: true, status: 200, json: async () => run }))));
  const early = loadRun(5), late = loadRun(5);
  answers[1]!(aRun({ id: 5, state: "approved" }));
  await late;
  answers[0]!(aRun({ id: 5, state: "awaiting_approval" }));
  await early;
  expect(useStore.getState().loaded[5]!.state).toBe("approved");
});
