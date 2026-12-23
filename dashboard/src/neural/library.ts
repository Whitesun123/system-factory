/** Builds networks away from the page's own thread, so a model change never stops the interface. */
import type { Shape } from "./shape";
import { buildNetwork, type Network } from "./topology";

const KEEP = 5;
const ready = new Map<string, Network>(), waiting = new Map<string, Set<() => void>>();
let worker: Worker | null | undefined;
const keyOf = (shape: Shape, count: number) => `${shape.key}:${count}`;

function store(n: Network): void {
  ready.set(n.key, n);
  if (ready.size > KEEP) ready.delete(ready.keys().next().value!);
  const told = waiting.get(n.key);
  waiting.delete(n.key);
  told?.forEach((fn) => fn());
}
function open(): Worker | null {
  if (worker !== undefined) return worker;
  try {
    worker = new Worker(new URL("./worker.ts", import.meta.url), { type: "module" });
    worker.onmessage = (e: MessageEvent<Network>) => store(e.data);
    worker.onerror = () => { worker?.terminate(); worker = null; for (const key of waiting.keys()) wanted.get(key)?.(); };
  } catch { worker = null; }
  return worker;
}
const wanted = new Map<string, () => void>();

/** The network when it is ready. Otherwise null; it is then being built and `done` is called once. */
export function request(shape: Shape, count: number, done: () => void): Network | null {
  const key = keyOf(shape, count), known = ready.get(key);
  if (known) { ready.delete(key); ready.set(key, known); return known; }
  const already = waiting.get(key);
  if (already) { already.add(done); return null; }
  waiting.set(key, new Set([done]));
  const here = () => { wanted.delete(key); store(buildNetwork(shape, count)); };
  wanted.set(key, here);
  const w = open();
  if (w) w.postMessage({ shape, count }); else setTimeout(here);
  return null;
}
