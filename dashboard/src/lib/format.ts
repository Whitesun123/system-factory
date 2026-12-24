export const NONE = "—"; // not reported or not measured; never replaced by zero

export function duration(seconds: number | null | undefined): string {
  if (seconds == null) return NONE;
  if (seconds < 10) return `${seconds.toFixed(1)}s`;
  if (seconds < 60) return `${Math.round(seconds)}s`;
  const m = Math.floor(seconds / 60);
  return m < 60 ? `${m}m ${String(Math.floor(seconds % 60)).padStart(2, "0")}s` : `${Math.floor(m / 60)}h ${String(m % 60).padStart(2, "0")}m`;
}
export const count = (n: number | null | undefined) => (n == null ? NONE : n >= 100_000 ? `${Math.round(n / 1000)}k` : n.toLocaleString("en-US"));
export const gib = (mib: number | null | undefined) => (mib == null ? NONE : `${(mib / 1024).toFixed(1)}`);
export const fixed = (n: number | null | undefined, digits = 0) => (n == null ? NONE : n.toFixed(digits));
/** Millionths of a US dollar. Small amounts keep four digits, so that a cheap request does not look free. */
export const usd = (micro: number | null | undefined) => (micro == null ? NONE : micro > 0 && micro < 100 ? "under $0.0001" : `$${(micro / 1e6).toFixed(micro % 10_000 ? 4 : 2)}`);
export const clock = (at: number) => new Date(at * 1000).toLocaleTimeString([], { hour12: false });
export function ago(at: number, now: number): string {
  const s = Math.max(0, now - at);
  return s < 60 ? "now" : s < 3600 ? `${Math.floor(s / 60)}m` : s < 86_400 ? `${Math.floor(s / 3600)}h` : `${Math.floor(s / 86_400)}d`;
}
const STATES: Record<string, string> = { awaiting_approval: "Awaiting approval", provider_failure: "Provider failure", request_changes: "Requests changes", approve: "Approves",
  reviewer_a: "Reviewer A", reviewer_b: "Reviewer B", qa: "Tester" };
export const words = (value: string | null | undefined) =>
  !value ? NONE : STATES[value] ?? value.charAt(0).toUpperCase() + value.slice(1).replaceAll("_", " ");

/** What produced a run's answers. An unknown mode is said to be unknown. */
export function modeLabel(mode: string | null): string {
  return { demonstration: "Synthetic demonstration", simulated: "Simulated models", real: "Real models", mixed: "Simulated and real models" }[mode ?? ""] ?? "Mode not recorded";
}
