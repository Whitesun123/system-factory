import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { connect, RETRY_MS, SILENT_MS, type StreamHandlers } from "./stream";

class FakeSource extends EventTarget {
  static all: FakeSource[] = [];
  readyState = 1;
  onerror: (() => void) | null = null;
  constructor(readonly url: string) { super(); FakeSource.all.push(this); }
  send(type: string, data: unknown) { this.dispatchEvent(new MessageEvent(type, { data: JSON.stringify(data) })); }
  fail(closed: boolean) { this.readyState = closed ? 2 : 0; this.onerror?.(); }
  close() { this.readyState = 2; }
}
const handlers = () => ({ connection: vi.fn(), hello: vi.fn(), event: vi.fn(), run: vi.fn(), telemetry: vi.fn(), models: vi.fn(), model: vi.fn(), progress: vi.fn(), cells: vi.fn() }) satisfies StreamHandlers;
beforeEach(() => { FakeSource.all = []; vi.useFakeTimers(); vi.stubGlobal("EventSource", { CLOSED: 2 }); });
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); });
const open = (on: StreamHandlers) => connect("/s", on, (u) => new FakeSource(u) as unknown as EventSource);

it("drops repeated and older events", () => {
  const on = handlers();
  open(on);
  const s = FakeSource.all[0]!;
  s.send("hello", { cursor: 4, reset: false, at: 1 });
  for (const id of [4, 5, 5, 6, 3]) s.send("workflow", { id });
  expect(on.event.mock.calls.map(([e]) => e.id)).toEqual([5, 6]);
});

it("resumes after the last event when the browser gives up", () => {
  const on = handlers(), close = open(on);
  FakeSource.all[0]!.send("hello", { cursor: 7, reset: false, at: 1 });
  FakeSource.all[0]!.fail(false);
  expect(on.connection).toHaveBeenLastCalledWith("disconnected");
  vi.advanceTimersByTime(RETRY_MS);
  expect(FakeSource.all).toHaveLength(1); // the browser is retrying by itself
  FakeSource.all[0]!.fail(true);
  vi.advanceTimersByTime(RETRY_MS);
  expect(FakeSource.all[1]!.url).toBe("/s?after=7");
  close();
});

it("treats a silent connection as lost and opens another", () => {
  const on = handlers();
  open(on);
  FakeSource.all[0]!.send("hello", { cursor: 7, reset: false, at: 1 });
  vi.advanceTimersByTime(SILENT_MS);
  expect(on.connection).toHaveBeenLastCalledWith("disconnected");
  vi.advanceTimersByTime(RETRY_MS);
  expect(FakeSource.all[1]!.url).toBe("/s?after=7");
});

it("accepts lower ids after the server reports another database", () => {
  const on = handlers();
  open(on);
  const s = FakeSource.all[0]!;
  s.send("hello", { cursor: 90, reset: false, at: 1 });
  s.send("hello", { cursor: 2, reset: true, at: 2 });
  s.send("workflow", { id: 3 });
  expect(on.event).toHaveBeenCalledOnce();
});
