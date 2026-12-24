import { useEffect, useLayoutEffect, useState, useSyncExternalStore } from "react";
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
/** Whether the window matches a media query, now and after every change. */
export function useMedia(query: string): boolean {
  return useSyncExternalStore((fn) => { const m = media(query); m?.addEventListener("change", fn); return () => m?.removeEventListener("change", fn); }, () => media(query)?.matches ?? false);
}
/** Puts the chosen theme on the document. The theme of the system is followed while it is chosen. */
export function useTheme(): void {
  const chosen = useStore((s) => s.settings.theme), light = useMedia("(prefers-color-scheme: light)");
  useLayoutEffect(() => { document.documentElement.dataset.theme = chosen === "system" ? (light ? "light" : "dark") : chosen; }, [chosen, light]);
}
const media = (query: string) => (typeof matchMedia === "function" ? matchMedia(query) : null);
/** Below the first width the live panel is a drawer; below the second the list and the page take turns. */
export const DRAWER = "(max-width: 1099px)", NARROW = "(max-width: 899px)";
const reduce = typeof matchMedia === "function" ? matchMedia("(prefers-reduced-motion: reduce)") : null;
export function useReducedMotion(): boolean {
  const system = useSyncExternalStore((fn) => { reduce?.addEventListener("change", fn); return () => reduce?.removeEventListener("change", fn); }, () => reduce?.matches ?? false);
  const chosen = useStore((s) => s.settings.motion);
  return chosen === "reduced" || (chosen === "system" && system);
}
