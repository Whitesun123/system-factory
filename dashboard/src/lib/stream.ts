/** The live connection. The browser reconnects and resumes after the last durable event; duplicates are dropped here. */
import type { Cells, ModelEvent, Progress, Reading, RunEvent } from "../types";

export type Connection = "connecting" | "live" | "disconnected";
export interface StreamHandlers {
  connection: (state: Connection) => void;
  hello: (h: { cursor: number; reset: boolean; at: number }, first: boolean) => void;
  event: (e: RunEvent) => void;
  run: (id: number) => void;
  telemetry: (r: Reading) => void;
  models: (history: ModelEvent[]) => void;
  model: (e: ModelEvent) => void;
  progress: (p: Progress) => void;
  cells: (c: Cells) => void;
}
export const RETRY_MS = 3000;
/** Readings arrive every few seconds, so a longer silence means the connection is dead even if it looks open. */
export const SILENT_MS = 15_000;

/** Accepts each durable event once and in order. */
export class Cursor {
  constructor(public last: number | null = null) {}
  accept(id: number): boolean {
    if (this.last !== null && id <= this.last) return false;
    this.last = id;
    return true;
  }
}

export function connect(url: string, on: StreamHandlers, make: (url: string) => EventSource = (u) => new EventSource(u)): () => void {
  const cursor = new Cursor();
  let source: EventSource | null = null;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let silence: ReturnType<typeof setTimeout> | undefined;
  let closed = false, first = true;

  const retry = () => { clearTimeout(timer); timer = setTimeout(open, RETRY_MS); };
  const heard = () => {
    clearTimeout(silence);
    silence = setTimeout(() => { source?.close(); on.connection("disconnected"); retry(); }, SILENT_MS);
  };

  const open = () => {
    on.connection("connecting");
    heard();
    source = make(cursor.last === null ? url : `${url}?after=${cursor.last}`);
    const listen = <T,>(name: string, fn: (data: T) => void) =>
      source!.addEventListener(name, (e) => { heard(); fn(JSON.parse((e as MessageEvent<string>).data) as T); });
    listen<{ cursor: number; reset: boolean; at: number }>("hello", (h) => {
      if (h.reset || cursor.last === null) cursor.last = h.cursor;
      on.connection("live");
      on.hello(h, first);
      first = false;
    });
    listen<RunEvent>("workflow", (e) => { if (cursor.accept(e.id)) on.event(e); });
    listen<{ id: number }>("run", (r) => on.run(r.id));
    listen<Reading>("telemetry", on.telemetry);
    listen<{ history: ModelEvent[] }>("models", (m) => on.models(m.history));
    listen<ModelEvent>("model", on.model);
    listen<Progress>("progress", on.progress);
    listen<Cells>("cells", on.cells);
    source.onerror = () => {
      on.connection("disconnected");
      if (source!.readyState !== EventSource.CLOSED || closed) return; // the browser is already retrying
      retry();
    };
  };
  open();
  return () => { closed = true; clearTimeout(timer); clearTimeout(silence); source?.close(); };
}
