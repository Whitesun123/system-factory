/** Reads a unified diff into files and numbered lines. A text it does not understand is kept as plain lines. */
export type Kind = "file" | "hunk" | "add" | "del" | "same" | "note";
export interface Line { kind: Kind; text: string; before: number | null; after: number | null }
export interface FileDiff { path: string; lines: Line[]; added: number; removed: number }

const ESCAPES: Record<string, number> = { a: 7, b: 8, t: 9, n: 10, v: 11, f: 12, r: 13, '"': 34, "\\": 92 };
/** Git writes a name with unusual characters in quotes, its bytes as octal numbers. */
function unquote(name: string): string {
  if (!/^".*"$/.test(name)) return name;
  const bytes: number[] = [], encode = new TextEncoder();
  for (const [, octal, short, plain] of name.slice(1, -1).matchAll(/\\([0-7]{3})|\\(.)|([^\\]+)/gu))
    bytes.push(...(octal ? [parseInt(octal, 8)] : short ? [ESCAPES[short] ?? short.charCodeAt(0)] : encode.encode(plain)));
  return new TextDecoder().decode(new Uint8Array(bytes));
}
const strip = (name: string) => unquote(name.replace(/\t.*$/, "")).replace(/^[ab]\//, "");
/** `diff --git a/x b/x`: both names are the same, except in a rename, which names both again below. */
function named(header: string): string {
  const same = /^diff --git (?:a\/(.+) b\/\1|"a\/(.+)" "b\/\2")$/.exec(header);
  if (same) return same[1] ?? unquote(`"${same[2]}"`);
  return strip(/ ("[^"]+"|\S+)$/.exec(header)?.[1] ?? header);
}
/** Headers that say nothing the page does not show already. Everything else outside a hunk is shown. */
const REDUNDANT = /^(diff --git |index [0-9a-f]+\.\.[0-9a-f]+|--- |\+\+\+ )/;

export function parseDiff(content: string): FileDiff[] {
  const files: FileDiff[] = [];
  let file: FileDiff | null = null, before = 0, after = 0, left = 0, right = 0;
  const open = (path: string) => { file = { path, lines: [], added: 0, removed: 0 }; files.push(file); };
  for (const text of content.replace(/\n$/, "").split("\n")) {
    const inHunk = left > 0 || right > 0;
    if (!inHunk && text.startsWith("diff ")) open(named(text));
    else if (!inHunk && text.startsWith("--- ") && (!file || (file as FileDiff).lines.some((l) => l.kind === "hunk"))) open(strip(text.slice(4)));
    const current: FileDiff = file ?? (open("Change"), file!);
    if (!inHunk && /^(---|\+\+\+) /.test(text) && !text.endsWith(" /dev/null")) current.path = strip(text.slice(4));
    if (!inHunk && text.startsWith("rename to ")) current.path = unquote(text.slice(10));
    const hunk = inHunk ? null : /^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@/.exec(text);
    if (hunk) {
      [before, left, after, right] = [Number(hunk[1]), Number(hunk[2] ?? 1), Number(hunk[3]), Number(hunk[4] ?? 1)];
      current.lines.push({ kind: "hunk", text, before: null, after: null });
    } else if (inHunk && text.startsWith("+")) {
      current.lines.push({ kind: "add", text: text.slice(1), before: null, after: after++ });
      right--; current.added++;
    } else if (inHunk && text.startsWith("-")) {
      current.lines.push({ kind: "del", text: text.slice(1), before: before++, after: null });
      left--; current.removed++;
    } else if (inHunk && !text.startsWith("\\")) {
      current.lines.push({ kind: "same", text: text.slice(1), before: before++, after: after++ });
      left--; right--;
    } else current.lines.push({ kind: REDUNDANT.test(text) ? "file" : "note", text, before: null, after: null });
  }
  return files;
}

export type Row = { full: Line } | { left: Line | null; right: Line | null };
/** Removed and added lines of one change stand beside each other. */
export function rows(lines: Line[]): Row[] {
  const out: Row[] = [];
  let dels: Line[] = [], adds: Line[] = [], notes: Row[] = [];
  const flush = () => {
    for (let i = 0; i < Math.max(dels.length, adds.length); i++) out.push({ left: dels[i] ?? null, right: adds[i] ?? null });
    out.push(...notes);
    dels = []; adds = []; notes = [];
  };
  for (const line of lines) {
    if (line.kind === "del") { if (adds.length) flush(); dels.push(line); }
    else if (line.kind === "add") adds.push(line);
    else if (line.kind === "note" && adds.length) notes.push({ left: null, right: line }); // about the line above it
    else if (line.kind === "note" && dels.length) notes.push({ left: line, right: null });
    else { flush(); out.push(line.kind === "same" ? { left: line, right: line } : { full: line }); }
  }
  flush();
  return out;
}

export interface Place { file: string; line: Line; exact: boolean }
/** The line of the changed file that a finding names, or the nearest one that the diff shows. */
export function locate(files: FileDiff[], path: string | null | undefined, line: number | null | undefined): Place | null {
  const file = files.find((f) => f.path === path) ?? (path ? undefined : files[0]);
  const shown = file?.lines.filter((l) => l.after !== null) ?? [];
  if (!file || shown.length === 0) return null;
  if (line == null) { const first = file.lines.find((l) => l.kind === "add") ?? shown[0]!; return { file: file.path, line: first, exact: false }; }
  const best = shown.reduce((a, b) => (Math.abs(b.after! - line) < Math.abs(a.after! - line) ? b : a));
  return { file: file.path, line: best, exact: best.after === line };
}
