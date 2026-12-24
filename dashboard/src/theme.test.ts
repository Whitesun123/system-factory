import { readFileSync } from "node:fs";
import { expect, it } from "vitest";

/** Text must reach 4.5:1 and marks 3:1 on every surface they stand on, in both themes (WCAG AA). */
const css = readFileSync("src/styles.css", "utf8");
type Colour = [number, number, number];
const hex = (h: string): Colour => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16)) as Colour;
const light = (c: Colour) => { const [r, g, b] = c.map((v) => { const x = v / 255; return x <= 0.03928 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4; }) as Colour; return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
const ratio = (a: Colour, b: Colour) => { const [hi, lo] = [light(a), light(b)].sort((x, y) => y - x) as [number, number]; return (hi + 0.05) / (lo + 0.05); };
const over = (veil: string, ground: Colour): Colour => { const [r, g, b, p] = veil.match(/\d+/g)!.map(Number) as [number, number, number, number]; return [r, g, b].map((v, i) => v * (p / 100) + ground[i]! * (1 - p / 100)) as Colour; };

it.each([["dark", ":root, .stage {"], ["light", ':root[data-theme="light"] {']])("the %s theme is readable", (_, selector) => {
  const block = css.slice(css.indexOf(selector)).split("}\n")[0]!, tokens = Object.fromEntries([...block.matchAll(/--([\w-]+): ([^;]+);/g)].map((m) => [m[1]!, m[2]!]));
  const c = (name: string) => hex(tokens[name]!), low: string[] = [], check = (name: string, a: Colour, b: Colour, least: number) => { if (!(ratio(a, b) >= least)) low.push(`${name} ${ratio(a, b).toFixed(2)}`); };
  for (const text of ["text", "muted", "faint", "accent-text", "violet-text", "good", "warn", "bad", "demo"]) for (const on of ["bg", "surface", "raised", "hover", "code"]) check(`${text} on ${on}`, c(text), c(on), 4.5);
  for (const change of ["add", "del"]) for (const veil of [change, "marked"]) check(`${change} on ${veil}`, c(`${change}-text`), over(tokens[veil]!, c("code")), 4.5);
  for (const code of ["key", "string", "number", "title", "comment"]) check(code, c(`hl-${code}`), c("code"), 4.5);
  for (const mark of ["accent", "inference", "reviewing", "testing", "loading", "waiting"]) check(mark, c(mark), c("surface"), 3);
  check("button", [255, 255, 255], c("accent-fill"), 4.5);
  check("bubble", c("text"), c("bubble"), 4.5);
  expect(low).toEqual([]);
});
