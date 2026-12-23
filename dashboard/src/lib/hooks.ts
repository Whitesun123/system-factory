import { useEffect, useState, useSyncExternalStore } from "react";
import { currentState, focusedId, focusedRun, loadRun, attempt, momentOf, useStore } from "../store";
import type { RunState } from "./run";
import type { Run } from "../types";

/** Re-render at a fixed pace for values that change with time; the 3D views read time per frame instead. */
export function useTick(ms: number): number {
  const [n, setN] = useState(0);
  useEffect(() => { const t = setInterval(() => setN((x) => x + 1), ms); return () => clearInterval(t); }, [ms]);
  return n;
}
export function useFocus(): Run | null {
  const id = useStore((s) => (s.mode === "live" ? focusedId(s) : null)), run = useStore(focusedRun);
  useEffect(() => { if (id !== null && !(id in useStore.getState().loaded)) void attempt(() => loadRun(id)); }, [id]);
  return run;
}
export function useRunState(run: Run | null): RunState | null {
  useTick(200);
  if (!run) return null;
  momentOf(run);
  return currentState(run);
}
const reduce = typeof matchMedia === "function" ? matchMedia("(prefers-reduced-motion: reduce)") : null;
export function useReducedMotion(): boolean {
  const system = useSyncExternalStore((fn) => { reduce?.addEventListener("change", fn); return () => reduce?.removeEventListener("change", fn); }, () => reduce?.matches ?? false);
  const chosen = useStore((s) => s.settings.motion);
  return chosen === "reduced" || (chosen === "system" && system);
}
