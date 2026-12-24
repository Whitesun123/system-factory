import { mkdirSync } from "node:fs";
import { expect, test, type Page } from "@playwright/test";
import { FAKE_PORT, LIVE_PORT } from "./ports";

/** M6: finding links, side-by-side changes, narrow windows, both themes, filters, stale decisions and configuration. */
const LIVE = `http://127.0.0.1:${LIVE_PORT}`, FAKE = `http://127.0.0.1:${FAKE_PORT}`;
test.beforeEach(({ page }) => { page.on("pageerror", (e) => { throw e; }); });

const waitingRun = async (page: Page): Promise<number> => {
  const made = await page.request.post("/api/v2/runs", { data: { mode: "simulated", sample: "bulk" } }), { id } = await made.json();
  await expect.poll(async () => (await (await page.request.get(`/api/v2/runs/${id}`)).json()).state, { timeout: 45_000 }).toBe("awaiting_approval");
  return id;
};
/** One run for every test that only looks at it. */
let shared: Promise<number> | undefined;
const someRun = (page: Page) => (shared ??= waitingRun(page));
const theme = (page: Page, value: "light" | "dark", more: object = {}) => page.addInitScript((s) => localStorage.setItem("sf-settings", s), JSON.stringify({ theme: value, actor: "Test person", ...more }));
const focused = (page: Page) => page.evaluate(() => document.activeElement?.textContent ?? "");
const overflow = (page: Page) => page.evaluate(() => [document.documentElement.scrollWidth - innerWidth, document.documentElement.scrollHeight - innerHeight]);

test("a finding links to its line in the change and back, with the keyboard alone", async ({ page }) => {
  const id = await someRun(page), run = await (await page.request.get(`/api/v2/runs/${id}`)).json();
  const finding = run.reviews.flatMap((r: { findings: { id: string }[] }) => r.findings)[0];
  await page.goto(`/app/?mode=live#/workflow/${id}/iteration/1/finding/${finding.id}`);
  const shown = page.locator(".finding.here");
  await expect(shown).toBeInViewport();
  await expect(shown).toContainText("Confirmed by running the check");
  await expect(shown.getByText("What the check printed")).toBeVisible();
  await page.keyboard.press("Tab"); // from the finding to its first control: copy the output
  await shown.getByRole("button", { name: "Show in the change" }).press("Enter");
  await expect(page).toHaveURL(new RegExp(`/finding/${finding.id}/change$`));
  await expect(page.locator(".line.marked").first()).toBeInViewport();
  expect(await focused(page)).toContain("Back to the finding");
  await page.keyboard.press("Enter");
  await expect(shown).toBeInViewport();
  await expect(page).toHaveURL(new RegExp(`/finding/${finding.id}$`));
  await page.goBack();
  await expect(page.locator(".pin")).toBeVisible();
  await page.reload();
  await expect(page.locator(".line.marked").first()).toBeInViewport();
});

test("the tests of an iteration lead to its change and back, side by side if wanted", async ({ page }) => {
  const id = await someRun(page);
  await page.goto(`/app/?mode=live#/workflow/${id}/iteration/2/tests`);
  await expect(page.getByText("Checks from feedback")).toBeVisible();
  await expect(page.getByRole("button", { name: "Show the change" }).last()).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("button", { name: "Back to the tests" })).toBeFocused();
  await page.getByRole("button", { name: "Side by side" }).first().click();
  const split = page.locator(".split").first();
  const [left, right] = await split.locator("pre").all();
  expect((await left!.boundingBox())!.height).toBe((await right!.boundingBox())!.height);
  const heights = await split.locator(".line").evaluateAll((all) => [...new Set(all.map((l) => Math.round(l.getBoundingClientRect().height)))]);
  expect(heights).toHaveLength(1); // the two columns stay level
  await expect(left!.locator(".line.del").first()).toContainText(">");
  await expect(right!.locator(".line.add").first()).toContainText(">=");
  await page.reload(); // the choice is remembered
  await expect(page.locator(".split").first()).toBeVisible();
});

for (const look of ["light", "dark"] as const) for (const [width, height] of [[1440, 900], [1024, 768], [768, 1024], [390, 844]] as const) {
  test(`everything can be reached at ${width}x${height} in the ${look} theme`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    await theme(page, look, { diff: "split" });
    const id = await someRun(page), shots = "test-results/looks";
    mkdirSync(shots, { recursive: true });
    await page.goto(`/app/?mode=live#/workflow/${id}`);
    await expect(page.getByText("Your decision is needed", { exact: true })).toBeVisible();
    expect(await overflow(page)).toEqual([0, 0]);
    if (width < 900) await expect(page.locator(".split")).toHaveCount(0);
    else expect(await page.locator(".split").count()).toBeGreaterThan(0);
    expect(await page.evaluate(() => getComputedStyle(document.body).backgroundColor)).toBe(look === "light" ? "rgb(246, 247, 249)" : "rgb(11, 13, 17)");
    await page.screenshot({ path: `${shots}/${look}-${width}-decision.png` });
    if (width < 900) {
      await expect(page.locator(".sidebar")).toHaveCount(0);
      await page.getByRole("button", { name: "Back to the list" }).click();
      await page.screenshot({ path: `${shots}/${look}-${width}-list.png` });
      await page.locator(".sidebar").getByRole("button", { name: "Settings" }).click();
      await expect(page.getByRole("heading", { name: "Settings" })).toBeVisible();
      await expect(page.locator(".sidebar")).toHaveCount(0);
    }
    if (width < 1100) {
      await expect(page.locator(".live-panel")).toHaveCount(0);
      const toggle = page.getByRole("button", { name: "Live panel" });
      await toggle.click();
      await expect(page.getByRole("dialog", { name: "Live panel" })).toBeVisible();
      await page.waitForTimeout(600);
      await page.screenshot({ path: `${shots}/${look}-${width}-live.png` });
      await page.keyboard.press("Escape");
      await expect(page.locator(".live-panel")).toHaveCount(0);
      await expect(toggle).toBeFocused();
    } else {
      const full = (await page.getByRole("button", { name: "Full screen" }).boundingBox())!;
      expect(full.x + full.width).toBeLessThanOrEqual(width);
    }
    await page.goto(`/app/?mode=live#/workflow/${id}/iteration/1/change`);
    await page.locator(".pin").scrollIntoViewIfNeeded();
    await page.screenshot({ path: `${shots}/${look}-${width}-change.png` });
    for (const [name, kind] of [["Configuration", "configuration"], ["Evaluations", "evaluations"]] as const) {
      await page.goto(`/app/?mode=live#/${kind}`);
      await expect(page.getByRole("heading", { name, exact: true })).toBeVisible();
      expect(await overflow(page)).toEqual([0, 0]);
    }
  });
}

test("the list is filtered by text, state and project, and says how much it hides", async ({ page }) => {
  const id = await someRun(page);
  await page.goto("/app/?mode=live");
  const side = page.locator(".sidebar");
  await side.getByRole("button", { name: "Filter workflows" }).click();
  await side.getByLabel("Title or number").fill(`#${id}`);
  await expect(side.getByRole("status")).toHaveText(/^1 of \d+ shown$/);
  await expect(side.getByRole("heading", { name: "Waiting for you" })).toBeVisible();
  await side.getByLabel("State").selectOption("finished");
  await expect(side.getByRole("status")).toHaveText(/^0 of \d+ shown$/);
  await side.getByRole("button", { name: "Filter workflows" }).click();
  await expect(side.getByRole("search")).toHaveCount(0);
});

test("in a narrow window nothing typed is lost and an agent opens the live panel", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/app/?mode=live");
  await page.getByLabel("Task title").fill("Half a task");
  await page.getByRole("button", { name: "Back to the list" }).click();
  await expect(page.getByLabel("Task title")).toBeHidden();
  await page.getByRole("button", { name: "Back to the page" }).click();
  await expect(page.getByLabel("Task title")).toHaveValue("Half a task");
  const id = await someRun(page);
  await page.goto(`/app/?mode=live#/workflow/${id}`);
  await expect(page.getByRole("button", { name: "Approve", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Back to the list" }).click();
  await page.locator(".sidebar").getByRole("button", { name: /^Planner/ }).click();
  await expect(page.getByRole("dialog", { name: "Live panel" })).toBeVisible();
  for (let i = 0; i < 25; i++) { // the keyboard never reaches a decision behind the panel
    await page.keyboard.press("Tab");
    expect(await page.evaluate(() => !!document.activeElement?.closest(".body"))).toBe(false);
  }
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog", { name: "Live panel" })).toHaveCount(0);
});

test("back leads out of the demonstration, and the demonstration cannot change the configuration", async ({ page }) => {
  await page.goto(`${FAKE}/app/?mode=live#/configuration`);
  await page.getByRole("button", { name: "Settings" }).click();
  await page.getByRole("button", { name: "Demonstration" }).click();
  await page.getByRole("button", { name: "Configuration" }).click();
  await expect(page.getByText(/your real configuration, not the demonstration/)).toBeVisible();
  await expect(page.getByRole("button", { name: "Check the changes" })).toBeDisabled();
  await page.goBack();
  await expect(page.getByRole("button", { name: "Live", exact: true })).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByRole("button", { name: "Check the changes" })).toBeEnabled();
});

test("a decision made elsewhere is refused here, and the comment is kept", async ({ page }) => {
  await theme(page, "dark");
  const id = await waitingRun(page), run = await (await page.request.get(`/api/v2/runs/${id}`)).json();
  await page.route("**/api/v2/stream*", (r) => r.continue());
  await page.goto(`/app/?mode=live#/workflow/${id}`);
  await page.getByPlaceholder("Comment (optional)").fill("half a thought");
  await page.getByRole("button", { name: "Settings" }).click();
  await page.goBack();
  await expect(page.getByPlaceholder("Comment (optional)")).toHaveValue("half a thought");
  await page.getByRole("button", { name: "Approve", exact: true }).click();
  await page.route(`**/api/workflows/${id}/approve`, async (r) => { // somebody else is faster by a moment
    await page.request.post(`/api/workflows/${id}/reject`, { data: { actor: "Somebody else", comment: "", artifact_sha256: run.decision.artifact_sha256 } });
    await r.continue();
  });
  await page.getByRole("button", { name: "Confirm approval" }).click();
  await expect(page.getByRole("alert")).toBeVisible();
  await expect(page.locator(".card", { hasText: "by Somebody else" })).toBeVisible();
  expect((await (await page.request.get(`/api/v2/runs/${id}`)).json()).state).toBe("rejected");
});

test("without a connection nothing can be decided", async ({ page, context }) => {
  await theme(page, "dark");
  const id = await waitingRun(page);
  await page.route("**/api/v2/stream*", (r) => r.abort());
  await page.goto(`/app/?mode=live#/workflow/${id}`);
  await page.getByPlaceholder("Comment (optional)").fill("kept");
  await expect(page.getByText(/Not connected\. This page may be out of date/)).toBeVisible();
  await expect(page.getByRole("button", { name: "Approve", exact: true })).toBeDisabled();
  await page.unroute("**/api/v2/stream*");
  await expect(page.getByRole("button", { name: "Approve", exact: true })).toBeEnabled({ timeout: 20_000 });
  await expect(page.getByPlaceholder("Comment (optional)")).toHaveValue("kept");
  await context.close();
});

test("the configuration is changed in two steps and only for later workflows", async ({ page }) => {
  await page.goto(`${LIVE}/app/?mode=live#/configuration`);
  await expect(page.getByRole("button", { name: "Save", exact: true })).toBeDisabled();
  await page.getByRole("button", { name: "Quality", exact: true }).click();
  await page.getByLabel("Coder: model").selectOption({ label: (await page.getByLabel("Coder: model").locator("option", { hasText: "small:1b" }).textContent())! });
  await page.getByLabel("Max iterations").fill("6");
  await page.getByRole("button", { name: "Check the changes" }).click();
  const will = page.getByRole("region", { name: "What will change" });
  await expect(will.locator("tbody tr")).toHaveCount(4); // profile, model, its fallback, limit
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(page.getByText("Saved. New workflows use it.")).toBeVisible();
  await page.reload();
  await expect(page.getByLabel("Max iterations")).toHaveValue("6");
  await page.getByLabel("Max tokens").fill("0");
  await page.getByRole("button", { name: "Check the changes" }).click();
  await expect(page.getByText(/use a whole number from 1/)).toBeVisible();
  await page.goto("/app/?mode=live#/configuration");
  await expect(page.getByText(/No model configuration is loaded/)).toBeVisible();
});

test("a cloud provider is chosen by its key, with consent and limits", async ({ page }) => {
  await page.goto(`${LIVE}/app/?mode=live#/configuration`);
  const cloud = page.getByRole("region", { name: "Cloud models" });
  await cloud.getByLabel("Mistral: API key").fill("test-key-of-the-browser-test");
  await cloud.getByRole("button", { name: "Save key for Mistral" }).click();
  await expect(cloud.getByText("Key saved", { exact: true })).toBeVisible();
  await cloud.getByLabel("Use Mistral").check();
  await page.getByLabel("Reviewer B: model").selectOption({ label: "mistral-large-4-0 · mistral · $0.70 in, $2.10 out" });
  await page.getByRole("button", { name: "Check the changes" }).click();
  await expect(page.getByText(/needs your consent/)).toBeVisible();
  await cloud.getByLabel(/Send issue texts, source code/).check();
  await page.getByRole("button", { name: "Check the changes" }).click();
  await expect(page.getByRole("region", { name: "What will change" }).getByText("Cloud providers that receive source code")).toBeVisible();
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(page.getByText("Saved. New workflows use it.")).toBeVisible();
  await page.reload();
  await expect(cloud.getByLabel("Use Mistral")).toBeChecked();
  expect(await page.content()).not.toContain("test-key-of-the-browser-test");
  await page.getByLabel("Reviewer B: model").selectOption({ index: 0 });
  await cloud.getByLabel("Use Mistral").uncheck();
  await page.getByRole("button", { name: "Check the changes" }).click();
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(page.getByText("Saved. New workflows use it.")).toBeVisible();
});

test("a feature needs configured models and checks that no agent sees", async ({ page }) => {
  await page.goto(`${LIVE}/app/?mode=live#/`);
  const begin = page.getByRole("button", { name: "Start workflow" });
  await page.getByLabel("Task title").fill("Add a price label");
  await page.getByLabel("Task description").fill("```\n>>> from shopcart.cart import price_label\n>>> price_label(3)\n'$3.00'\n```");
  await expect(begin).toBeEnabled();
  await page.getByLabel("New feature").check();
  await expect(page.getByText(/A feature needs configured models/)).toBeVisible();
  await page.getByLabel("Checks that no agent sees").fill("not a check");
  await expect(begin).toBeDisabled();
  await page.getByLabel("Models", { exact: true }).selectOption("configured");
  await begin.click();
  await expect(page.getByText(/write at least one held-back check/)).toBeVisible();
  await expect(page.getByLabel("Checks that no agent sees")).toHaveValue("not a check");
});

test("opening every page asks no model server for anything", async ({ page }) => {
  const asked: string[] = [];
  page.on("request", (r) => { if (r.method() !== "GET") asked.push(r.url()); });
  for (const at of ["", "models", "providers", "configuration", "evaluations", "settings"]) { await page.goto(`${FAKE}/app/?mode=live#/${at}`); await expect(page.locator("main")).toBeVisible(); }
  expect(asked).toEqual([]);
});
