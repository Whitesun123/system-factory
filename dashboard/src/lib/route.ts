/** What a link points at. The ids come from the server's records, so a link keeps its meaning after a restart. */
export type Page = { kind: "conversation"; id: string | null } | { kind: "run"; id: number }
  | { kind: "models" } | { kind: "providers" } | { kind: "configuration" } | { kind: "evaluations" } | { kind: "settings" };
/** One place inside a workflow. With a finding, `change` is the hunk the finding is about. */
export interface Spot { iteration: number; view: "finding" | "change" | "tests"; finding: string | null }

const PAGES = ["models", "providers", "configuration", "evaluations", "settings"] as const;

export function toHash(page: Page, spot: Spot | null = null): string {
  if (page.kind === "conversation") return page.id ? `#/conversation/${encodeURIComponent(page.id)}` : "#/";
  if (page.kind !== "run") return `#/${page.kind}`;
  const at = `#/workflow/${page.id}`;
  if (!spot) return at;
  const finding = spot.finding ? `/finding/${encodeURIComponent(spot.finding)}` : "";
  return `${at}/iteration/${spot.iteration}${finding}${spot.view === "finding" ? "" : `/${spot.view}`}`;
}

/** Null for an address this page does not know. */
export function fromHash(hash: string): { page: Page; spot: Spot | null } | null {
  const path = hash.replace(/^#?\/?/, "");
  if (path === "") return { page: { kind: "conversation", id: null }, spot: null };
  const simple = PAGES.find((p) => p === path);
  if (simple) return { page: { kind: simple }, spot: null };
  const talk = /^conversation\/([^/]+)$/.exec(path);
  if (talk) return { page: { kind: "conversation", id: decode(talk[1]!) }, spot: null };
  const run = /^workflow\/(\d{1,15})(?:\/iteration\/(\d{1,6})(?:\/finding\/([^/]+))?(?:\/(change|tests))?)?$/.exec(path);
  if (!run) return null;
  const page: Page = { kind: "run", id: Number(run[1]) }, finding = run[3] ? decode(run[3]) : null;
  if (!run[2]) return { page, spot: null };
  const view = (run[4] as "change" | "tests" | undefined) ?? (finding ? "finding" : "tests");
  return { page, spot: { iteration: Number(run[2]), view, finding } };
}

const decode = (text: string) => { try { return decodeURIComponent(text); } catch { return text; } };
