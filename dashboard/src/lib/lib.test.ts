import { describe, expect, it } from "vitest";
import { locate, parseDiff, rows } from "./diff";
import { matches, needsAttention, NO_FILTER } from "./filter";
import { fromHash, toHash, type Page, type Spot } from "./route";
import { aRun } from "./fixtures";

const TWO = `diff --git a/a.py b/a.py
index 1..2 100644
--- a/a.py
+++ b/a.py
@@ -10,4 +10,5 @@ def f():
 keep
-old one
--- looks like a header
+new one
+new two
+new three
 end
\\ No newline at end of file
diff --git a/tests/t.py b/tests/t.py
new file mode 100644
--- /dev/null
+++ b/tests/t.py
@@ -0,0 +1 @@
+x = 1
`;

describe("diffs", () => {
  const files = parseDiff(TWO);
  it("numbers the lines of each file and is not misled by content that looks like a header", () => {
    expect(files.map((f) => [f.path, f.added, f.removed])).toEqual([["a.py", 3, 2], ["tests/t.py", 1, 0]]);
    expect(files[0]!.lines.filter((l) => l.kind === "add").map((l) => l.after)).toEqual([11, 12, 13]);
    expect(files[0]!.lines.filter((l) => l.kind === "del").map((l) => [l.before, l.text])).toEqual([[11, "old one"], [12, "-- looks like a header"]]);
    expect(files[0]!.lines.at(-1)!.kind).toBe("note");
  });
  it("puts removed and added lines side by side", () => {
    const pairs = rows(files[0]!.lines).flatMap((r) => ("full" in r ? [] : [[r.left?.text ?? null, r.right?.text ?? null]]));
    expect(pairs).toEqual([["keep", "keep"], ["old one", "new one"], ["-- looks like a header", "new two"], [null, "new three"], ["end", "end"]]);
  });
  it("reads a diff without a git header", () => {
    expect(parseDiff("--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-a\n+b\n--- a/y.py\n+++ b/y.py\n@@ -1 +1 @@\n-a\n+b\n").map((f) => f.path)).toEqual(["x.py", "y.py"]);
  });
  it("hides nothing that changes without changing a line", () => {
    const [mode, renamed, binary, empty, gone] = parseDiff(["diff --git a/run me.sh b/run me.sh", "old mode 100644", "new mode 100755", "diff --git a/old.py b/new.py", "similarity index 100%",
      "rename from old.py", "rename to new.py", "diff --git a/x.bin b/x.bin", "index 1a..2b 100644", "Binary files a/x.bin and b/x.bin differ", "diff --git a/e.py b/e.py", "new file mode 100644", "index 0000000..e69de29",
      "diff --git a/my file.py b/my file.py", "deleted file mode 100644", "index 1a..00", "--- a/my file.py\t", "+++ /dev/null", "@@ -1 +0,0 @@", "-x"].join("\n"));
    const notes = (f: typeof mode) => f!.lines.filter((l) => l.kind === "note").map((l) => l.text);
    expect([mode, renamed, binary, empty, gone].map((f) => f!.path)).toEqual(["run me.sh", "new.py", "x.bin", "e.py", "my file.py"]);
    expect([mode, renamed, binary, empty, gone].map(notes)).toEqual([["old mode 100644", "new mode 100755"], ["similarity index 100%", "rename from old.py", "rename to new.py"],
      ["Binary files a/x.bin and b/x.bin differ"], ["new file mode 100644"], ["deleted file mode 100644"]]);
    expect(locate([gone!], "my file.py", 1)).toBeNull();
  });
  it("reads the quoted names of git", () => {
    const [f] = parseDiff('diff --git "a/caf\\303\\251 \\"x\\".py" "b/caf\\303\\251 \\"x\\".py"\n--- "a/caf\\303\\251 \\"x\\".py"\n+++ "b/caf\\303\\251 \\"x\\".py"\n@@ -1 +1 @@\n-a\n+b\n');
    expect(f!.path).toBe('café "x".py');
    expect(parseDiff('diff --git "a/\\303\\251" "b/\\303\\251"\nold mode 100644')[0]!.path).toBe("é");
  });
  it("keeps a changed last line beside its old text when a newline is missing", () => {
    const [f] = parseDiff("--- a/x\n+++ b/x\n@@ -1 +1 @@\n-x\n\\ No newline at end of file\n+y\n");
    expect(rows(f!.lines.filter((l) => l.kind !== "file" && l.kind !== "hunk"))).toMatchObject([{ left: { text: "x" }, right: { text: "y" } }, { left: { kind: "note" }, right: null }]);
  });
  it("keeps every line of a text that is not a diff", () => expect(parseDiff("hello\nworld").flatMap((f) => f.lines.map((l) => l.text))).toEqual(["hello", "world"]));
  it("finds the line a finding names, or says that it is only the nearest", () => {
    expect(locate(files, "a.py", 12)).toMatchObject({ exact: true, line: { text: "new two" } });
    expect(locate(files, "a.py", 90)).toMatchObject({ exact: false, line: { text: "end" } });
    expect(locate(files, "other.py", 1)).toBeNull();
  });
});

describe("links", () => {
  const run: Page = { kind: "run", id: 12 };
  const spots: (Spot | null)[] = [null, { iteration: 2, view: "tests", finding: null }, { iteration: 1, view: "change", finding: null },
    { iteration: 1, view: "finding", finding: "5.0" }, { iteration: 1, view: "change", finding: "F1/ä" }];
  it("come back as what they were made from", () => {
    for (const spot of spots) expect(fromHash(toHash(run, spot))).toEqual({ page: run, spot });
    for (const page of [{ kind: "conversation", id: null }, { kind: "conversation", id: "c1" }, { kind: "configuration" }, { kind: "evaluations" }] as Page[]) expect(fromHash(toHash(page))).toEqual({ page, spot: null });
  });
  it("are refused when they are not ours", () => { for (const bad of ["#/workflow/x", "#/workflow/1/iteration/1/finding/a/b/c", "#/nothing", "#/workflow/1/change"]) expect(fromHash(bad)).toBeNull(); });
  it("survive a damaged escape", () => expect(fromHash("#/conversation/%zz")!.page).toEqual({ kind: "conversation", id: "%zz" }));
});

describe("workflow filter", () => {
  const list = [aRun({ id: 1, title: "Free shipping", state: "awaiting_approval", project: "shop" }), aRun({ id: 2, title: "Shift overlap", state: "blocked", project: "time", mode: "real" }),
    aRun({ id: 3, title: "Free samples", state: "approved", project: "shop", mode: null }), aRun({ id: 4, title: "x", state: "queued", project: "shop" })];
  const ids = (f: object) => list.filter((r) => matches(r, { ...NO_FILTER, ...f })).map((r) => r.id);
  it("combines text, state, project and mode", () => {
    expect([ids({}), ids({ text: "free" }), ids({ text: "#2" }), ids({ state: "attention" }), ids({ state: "active" }), ids({ state: "finished" }), ids({ project: "shop", state: "finished" }), ids({ mode: "real" }), ids({ mode: "unknown" })])
      .toEqual([[1, 2, 3, 4], [1, 3], [2], [1, 2], [1, 4], [2, 3], [3], [2], [3]]);
  });
  it("does not count waiting for the computer as waiting for a person", () => expect(needsAttention("queued")).toBe(false));
});
