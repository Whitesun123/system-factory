import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { OriginBadge } from "../components";
import { modeLabel } from "../lib/format";
import { aRun } from "../lib/fixtures";
import { renderBudget } from "../live/quality";
import { Hardware, paths } from "../live/Hardware";
import { buildNetwork } from "../neural/topology";
import { shapeOf } from "../neural/shape";
import MarkdownBody from "../markdown";
import { useStore } from "../store";
import { RunThread } from "./RunThread";

vi.stubGlobal("ResizeObserver", class { observe() {} disconnect() {} });
const initial = useStore.getState();
beforeEach(() => useStore.setState({ ...initial, mode: "live", connection: "live", synced: true, playback: null }));

describe("origin", () => {
  it("always says where data comes from", () => {
    const run = aRun(), view = render(<OriginBadge run={run} />);
    expect(view.container.textContent).toBe("LIVE · SIMULATED MODELS");
    view.rerender(<OriginBadge run={{ ...run, mode: "real" }} />);
    expect(view.container.textContent).toBe("LIVE");
    useStore.setState({ playback: { runId: 1, at: 1, playing: false, speed: 1 } });
    view.rerender(<OriginBadge run={{ ...run }} />);
    expect(view.container.textContent).toContain("REPLAY");
    useStore.setState({ playback: null, connection: "disconnected" });
    view.rerender(<OriginBadge run={run} />);
    expect(view.container.textContent).toContain("DISCONNECTED");
    useStore.setState({ mode: "demo" });
    view.rerender(<OriginBadge run={{ ...run }} />);
    expect(view.container.textContent).toContain("SYNTHETIC");
  });
  it("does not guess an unknown mode", () => expect([modeLabel(null), modeLabel("mixed")]).toEqual(["Mode not recorded", "Simulated and real models"]));
});

it("shows missing readings as unavailable, never as zero", () => {
  const empty = { index: 0, name: null, utilization_percent: null, vram_total_mib: null, vram_used_mib: null, vram_free_mib: null, temperature_c: null, power_watts: null, power_limit_watts: null };
  useStore.setState({ lastSeen: Date.now() / 1000, readings: [{ at: Date.now() / 1000, source: "none", gpus: [empty], cpu_percent: null, ram_total_mib: null, ram_available_mib: null }] });
  render(<Hardware run={null} />);
  expect(screen.getAllByText("Unavailable")).toHaveLength(7);
});

it("leaves a gap where readings are missing", () => {
  const p = (at: number, y: number | null) => ({ at, x: at, y });
  expect(paths([p(1, 5), p(2, 5), p(3, null), p(4, 6), p(5, 6), p(50, 7)], 10)).toHaveLength(3);
});

it("never renders markup, scripts or remote images from a model", () => {
  const { container } = render(<MarkdownBody text={'<img src=x onerror=alert(1)><script>1</script>\n\n![a](http://x/y.png) [l](javascript:alert(1))\n\n```python\nx = 1\n```'} />);
  expect(container.querySelector("img, script")).toBeNull();
  expect(container.querySelector("a")!.getAttribute("href") ?? "").not.toContain("javascript");
  expect(screen.getByRole("button", { name: "Copy" })).toBeTruthy();
});

describe("approval", () => {
  const waiting = (problems: string[], origin: "live" | "demo" = "live") => aRun({ origin, state: "awaiting_approval", updated_at: 1, created_at: 1, started_at: 1, finished_at: 1, actions: ["approve", "reject", "cancel"],
    decision: { artifact_sha256: "a".repeat(64), commit: null, gate_status: "SUCCESS", kind: "bug", content: "--- a\n+++ b\n+x", gate: "g", problems } });
  const button = (name: string) => screen.getByRole("button", { name }) as HTMLButtonElement;
  it("needs a name, a second step and an intact result", () => {
    useStore.setState({ settings: { ...initial.settings, actor: "" } });
    const view = render(<RunThread run={waiting([])} />);
    expect(button("Approve").disabled).toBe(true);
    view.unmount();
    useStore.setState({ settings: { ...initial.settings, actor: "someone" } });
    const named = render(<RunThread run={waiting([])} />);
    expect(button("Approve").disabled).toBe(false);
    named.unmount();
    render(<RunThread run={waiting(["the preserved content does not match"])} />);
    expect([button("Approve").disabled, button("Reject").disabled]).toEqual([true, false]);
  });
  it("waits until everything was read again after a lost connection", () => {
    useStore.setState({ settings: { ...initial.settings, actor: "someone" }, synced: false });
    render(<RunThread run={waiting([])} />);
    expect([button("Approve").disabled, button("Reject").disabled]).toEqual([true, true]);
    screen.getByText("Reading the current state.");
  });
  it("says when a comment was written for another result, and when lines are withheld", () => {
    useStore.setState({ comments: { 1: { text: "looks right", sha: "b".repeat(64) } } });
    const run = waiting([]), view = render(<RunThread run={{ ...run, decision: { ...run.decision!, withheld_lines: 3 } }} />);
    screen.getByText(/written for an earlier result/);
    screen.getByText(/3 lines are missing from the change above/);
    view.unmount();
    useStore.setState({ comments: { 1: { text: "looks right", sha: "a".repeat(64) } } });
    render(<RunThread run={run} />);
    expect(screen.queryByText(/written for an earlier result|missing from the change/)).toBeNull();
  });
  it("never decides on a double click, for either decision", () => {
    const fetched = vi.fn(() => Promise.reject(new Error("no server")));
    vi.stubGlobal("fetch", fetched);
    useStore.setState({ settings: { ...initial.settings, actor: "someone" } });
    render(<RunThread run={waiting([])} />);
    for (const [first, second] of [["Approve", "Confirm approval"], ["Reject", "Confirm rejection"]] as const) {
      fireEvent.click(button(first), { detail: 1 });
      fireEvent.click(button(second), { detail: 2 });
      expect(fetched).not.toHaveBeenCalled();
      fireEvent.click(button("Go back"));
    }
    fireEvent.click(button("Reject"), { detail: 1 });
    fireEvent.click(button("Confirm rejection"), { detail: 1 });
    expect(fetched).toHaveBeenCalledOnce();
    vi.unstubAllGlobals();
    vi.stubGlobal("ResizeObserver", class { observe() {} disconnect() {} });
  });
  it("is locked in the demonstration", () => {
    useStore.setState({ mode: "demo", settings: { ...initial.settings, actor: "someone" }, playback: { runId: 1, at: 50, playing: false, speed: 1 } });
    render(<RunThread run={waiting([], "demo")} />);
    expect([button("Approve").disabled, button("Reject").disabled]).toEqual([true, true]);
  });
});

it("steps back while a model uses the GPU", () => {
  expect([renderBudget("auto", "generating", false, 2).fps, renderBudget("auto", "free", false, 2).fps, renderBudget("low", "free", false, 2).dpr, renderBudget("high", "free", true, 1).still]).toEqual([20, 60, 1, true]);
});

it("builds the same network each time", () => {
  const a = buildNetwork(shapeOf("m"), 2000), b = buildNetwork(shapeOf("m"), 2000);
  expect(a.position).toEqual(b.position);
  expect(a.links).toEqual(b.links);
});
