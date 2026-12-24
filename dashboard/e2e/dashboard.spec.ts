import { spawn } from "node:child_process";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { expect, test, type Page } from "@playwright/test";
import { FAKE_PORT, LIVE_PORT, RESTARTED } from "./ports";

const FAKE = `http://127.0.0.1:${FAKE_PORT}`, LIVE = `http://127.0.0.1:${LIVE_PORT}`; // the second is changed by one test only
/** Any console error or request to another host fails the test. */
test.beforeEach(({ page, baseURL }) => {
  page.on("pageerror", (e) => { throw e; });
  page.on("request", (r) => { const u = new URL(r.url()); if (!["data:", "blob:"].includes(u.protocol) && ![new URL(baseURL!).host, `127.0.0.1:${FAKE_PORT}`, `127.0.0.1:${LIVE_PORT}`].includes(u.host)) throw new Error(`request to ${u.host}`); });
});
const moment = (page: Page, seconds: number, length = 74) => page.getByLabel("Moment shown").evaluate((el, v) => {
  Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(el, v); el.dispatchEvent(new Event("input", { bubbles: true })); }, String((seconds / length) * 1000));
const agents = (page: Page) => page.getByTestId("agent-network");
const startSample = async (page: Page, name: RegExp) => { await page.goto("/app/?mode=live"); await page.locator(".starters").getByRole("button", { name }).click(); };

test("the demonstration tells the whole story and is always labelled", async ({ page }) => {
  await page.goto("/app/?mode=demo");
  await expect(page.locator(".origin.demo")).toHaveCount(2);
  await expect(page.locator(".bubble")).toContainText("Bulk discount");
  await page.getByRole("button", { name: "Pause" }).click();
  await moment(page, 18);
  await expect(agents(page).getByRole("button", { name: /Coder Generating/ })).toBeVisible();
  await expect(agents(page).getByRole("button", { name: /Session 2/ })).toHaveCount(0);
  await moment(page, 33);
  await expect(agents(page).getByRole("button", { name: /Reviewer A Reviewing/ })).toBeVisible();
  await expect(agents(page).getByRole("button", { name: /Reviewer B Waiting for the GPU/ })).toBeVisible();
  await moment(page, 43.5);
  await expect(page.getByText("0 passed, 1 failed")).toBeVisible();
  await expect(page.getByText("The 50-unit tier still excludes exactly 50 units").first()).toBeVisible();
  await moment(page, 50);
  await expect(agents(page).getByRole("button", { name: /Session 2/ })).toBeVisible();
  await expect(page.getByText("Your decision is needed", { exact: true })).toHaveCount(0);
  await moment(page, 73);
  await expect(page.getByText("Your decision is needed", { exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Approve", exact: true })).toBeDisabled();
  for (const view of ["Activity", "Hardware", "Timeline"]) {
    await page.getByRole("tab", { name: view }).click();
    await expect(page.locator(".origin.demo")).toHaveCount(2);
  }
  await expect(page.getByLabel("Status").getByText("Synthetic readings")).toBeVisible();
});

test("the 3D view rotates, selects an agent and fills the screen", async ({ page }) => {
  await page.goto("/app/?mode=demo");
  await page.getByRole("button", { name: "Pause" }).click();
  await moment(page, 60);
  await page.waitForTimeout(800);
  const label = agents(page).getByRole("button", { name: /^Triage/ }), before = (await label.boundingBox())!;
  const box = (await agents(page).boundingBox())!;
  await page.mouse.move(box.x + box.width / 2, box.y + box.height - 160);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width / 2 + 220, box.y + box.height - 190, { steps: 8 });
  await page.mouse.up();
  await page.waitForTimeout(500);
  expect(Math.abs((await label.boundingBox())!.x - before.x)).toBeGreaterThan(25);
  await agents(page).getByRole("button", { name: /^Coder/ }).click();
  await expect(page.getByRole("complementary", { name: "Coder details" })).toContainText("demo-coder");
  await page.getByRole("button", { name: "Full screen" }).click();
  await expect(page.locator(".live-panel.full")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.locator(".live-panel.full")).toHaveCount(0);
});

test("a live sample runs, is approved by a person and can be replayed", async ({ page }) => {
  await startSample(page, /bulk|discount/i);
  await expect(page.getByText("Your decision is needed", { exact: true })).toBeVisible({ timeout: 45_000 });
  await expect(page.locator(".origin.demo")).toHaveCount(0);
  await expect(page.locator(".iteration")).toHaveCount(2);
  await expect(page.getByLabel("Status")).not.toContainText("Synthetic");
  await page.getByPlaceholder(/Your name/).fill("Test person");
  await page.getByRole("button", { name: "Approve", exact: true }).click();
  await page.getByRole("button", { name: "Confirm approval" }).click();
  await expect(page.locator(".card", { hasText: "Approved" }).last()).toContainText("by Test person");
  await page.getByRole("button", { name: "Replay this workflow" }).click();
  await expect(page.locator(".origin.replay").first()).toBeVisible();
  await page.getByRole("tab", { name: "Hardware" }).click();
  await expect(page.getByText(/not recorded with workflows/)).toBeVisible();
  await page.getByRole("button", { name: "Return to live" }).click();
  await expect(page.locator(".origin.replay")).toHaveCount(0);
  await page.reload();
  await page.locator(".sidebar").getByRole("button", { name: /Approved$/ }).first().click();
  await expect(page.getByText("by Test person")).toBeVisible();
});

test("a running workflow can be cancelled", async ({ page }) => {
  await startSample(page, /^Free shipping/);
  await page.getByRole("button", { name: "Cancel", exact: true }).click();
  await page.getByRole("button", { name: "Cancel the workflow" }).click();
  await expect(page.locator(".card", { hasText: "Cancelled" }).last()).toBeVisible({ timeout: 20_000 });
});

test("chat without a model says so and runs nothing", async ({ page, request }) => {
  await page.goto("/app/?mode=live");
  const before = (await (await request.get("/api/v2/runs")).json()).length;
  await page.locator(".composer").getByRole("button", { name: "Chat" }).click();
  await page.getByRole("textbox", { name: "Message" }).fill("Run the tests please");
  await page.getByRole("button", { name: "Send message" }).click();
  await expect(page.getByText(/Not answered\. .*no model is configured/)).toBeVisible();
  expect(before).toBeLessThanOrEqual((await (await request.get("/api/v2/runs")).json()).length);
  await expect(page.locator(".steps")).toHaveCount(0);
});

test("a stopped server is shown at once and the page recovers with it", async ({ page }) => {
  const url = `http://127.0.0.1:${RESTARTED}`, data = mkdtempSync(join(tmpdir(), "sf-e2e-"));
  const serve = () => spawn(process.env.SF_PYTHON ?? "python", ["-m", "systemfactory", "serve", "--port", String(RESTARTED)], { cwd: "..", env: { ...process.env, SF_DATA_DIR: data } });
  const ready = () => expect.poll(() => fetch(`${url}/api/health`).then((r) => r.ok, () => false), { timeout: 20_000 }).toBe(true);
  page.removeAllListeners("request");
  let server = serve();
  try {
    await ready();
    await page.goto(`${url}/app/?mode=live`);
    await expect(page.locator(".origin.live").first()).toBeVisible();
    server.kill();
    await expect(page.locator(".origin.off").first()).toBeVisible({ timeout: 10_000 });
    await expect(page.getByLabel("Status")).toContainText("Disconnected");
    server = serve();
    await ready();
    await expect(page.locator(".origin.live").first()).toBeVisible({ timeout: 20_000 });
  } finally {
    server.kill();
  }
});

test("a scripted model streams an answer with code, accepts a file and can be stopped", async ({ page }) => {
  await page.goto(`${FAKE}/app/?mode=live`);
  await page.locator(".composer").getByRole("button", { name: "Chat" }).click();
  await page.locator("input[type=file]").setInputFiles({ name: "notes.txt", mimeType: "text/plain", buffer: Buffer.from("one\ntwo") });
  await expect(page.locator(".files").getByText("notes.txt")).toBeVisible();
  await page.getByRole("textbox", { name: "Message" }).fill("How do I remove duplicates?");
  await page.keyboard.press("Enter");
  await expect(page.locator(".answer .code")).toContainText("seen = set()");
  await page.getByRole("button", { name: "Stop" }).click();
  await expect(page.locator(".answer .by")).toContainText("Stopped");
  await expect(page.locator(".bubble")).toContainText("notes.txt");
});

const report = async (page: Page, kind: string, item: object) => { const r = await page.request.post(`${LIVE}/test/models?kind=${kind}`, { data: item, headers: { origin: LIVE } }); expect(r.ok()).toBe(true); };
const activity = async (page: Page, url: string) => { await page.goto(url); await page.getByRole("tab", { name: "Activity" }).click(); const view = page.getByTestId("neural-activity"); await expect(view.locator("canvas")).toBeVisible(); return view; };
const drawn = (page: Page) => page.evaluate(() => (window as unknown as { sfActivityCost: { current: { frames: number } } }).sfActivityCost.current.frames);
/** The middle of the network, away from the texts over it. */
const pixels = async (page: Page) => { const b = (await page.getByTestId("neural-activity").boundingBox())!; return (await page.screenshot({ clip: { x: b.x + b.width * 0.25, y: b.y + b.height * 0.35, width: b.width * 0.5, height: b.height * 0.35 } })).toString("base64"); };

/** The largest difference in brightness at any place. The GPU may round one step differently from one drawing to the next. */
const largestStep = (page: Page, a: string, b: string) => page.evaluate(async (both) => {
  const [x, y] = await Promise.all(both.map(async (data) => { const image = new Image(); image.src = `data:image/png;base64,${data}`; await image.decode(); const c = new OffscreenCanvas(image.width, image.height).getContext("2d")!; c.drawImage(image, 0, 0); return c.getImageData(0, 0, image.width, image.height).data; }));
  const bright = (d: Uint8ClampedArray, i: number) => Math.max(d[i]!, d[i + 1]!, d[i + 2]!); // places, whatever their hue
  let most = 0;
  for (let i = 0; i < x!.length; i += 4) most = Math.max(most, Math.abs(bright(x!, i) - bright(y!, i)));
  return most;
}, [a, b]);

test("the network follows confirmed model states and draws nothing while idle", async ({ page }) => {
  const view = await activity(page, `${LIVE}/app/?mode=live`), card = page.getByRole("region", { name: "Model shown" });
  await expect(card).toContainText("No model loaded");
  await page.waitForTimeout(2500);
  const before = await drawn(page);
  await page.waitForTimeout(2000);
  expect(await drawn(page)).toBe(before); // idle: not one frame
  await report(page, "model", { model: "alpha", state: "loading", percent: 40 });
  await expect(view).toHaveAttribute("data-state", "loading");
  await expect(card).toContainText("Loading 40%");
  await report(page, "model", { model: "alpha", state: "loaded" });
  await expect(card).toContainText("Loaded");
  await page.waitForTimeout(4500);
  const alpha = await pixels(page);
  await report(page, "model", { model: "alpha", state: "unloaded" });
  await report(page, "model", { model: "beta", state: "loading" });
  await expect(view).toHaveAttribute("data-model", "beta");
  await expect(card).not.toContainText("Loaded");
  await report(page, "model", { model: "beta", state: "failed", detail: "not enough memory" });
  await expect(card).toContainText("Load failed");
  await expect(card).toContainText("not enough memory");
  await report(page, "model", { model: "beta", state: "loading" });
  await report(page, "model", { model: "beta", state: "cancelled" });
  await expect(card).toContainText("Load cancelled");
  await report(page, "model", { model: "beta", state: "loaded" });
  await expect(card).toContainText("Loaded");
  await page.waitForTimeout(4500);
  expect(await largestStep(page, alpha, await pixels(page))).toBeGreaterThan(120); // another model, another network
  await report(page, "model", { model: "beta", state: "unloaded" });
  await report(page, "model", { model: "alpha", state: "loaded" });
  await expect(card).toContainText("alpha");
  await page.waitForTimeout(6500);
  expect(await largestStep(page, alpha, await pixels(page))).toBeLessThanOrEqual(2); // the same model has the same network
  await report(page, "progress", { model: "alpha", stage: "generating", generated: 5, tokens_per_second: 30.5 });
  await report(page, "progress", { model: "alpha", stage: "generating", generated: 21, tokens_per_second: 30.5 });
  await expect(card).toContainText("30.5 per second");
  await report(page, "cells", { model: "alpha", activity: [0, 1, 5, 2] });
  await expect(view).toContainText("expert use measured by the engine");
  await page.reload();
  await page.getByRole("tab", { name: "Activity" }).click();
  await expect(card).toContainText("alpha"); // the history survives a new page
});

test("a region says who works in it, on what, and which event says so", async ({ page }) => {
  const view = await activity(page, "/app/?mode=demo");
  await page.getByRole("button", { name: "Pause" }).click();
  await moment(page, 21);
  await page.waitForTimeout(1500);
  const box = (await view.locator(".node-label.active", { hasText: "Coding" }).boundingBox())!;
  await page.mouse.move(box.x + box.width / 2, box.y + box.height + 6);
  await page.mouse.move(box.x + box.width / 2 + 3, box.y + box.height + 9);
  const seen = page.getByRole("complementary", { name: "Coding details" });
  await expect(seen).toContainText("demo-coder: loaded");
  await expect(seen).toContainText("61.0 now");
  await expect(seen).toContainText(/Source.*(demonstration|Workflow record)/);
  await page.getByRole("button", { name: "Regions", exact: true }).click(); // the same without a pointer
  await page.getByRole("list", { name: "Regions" }).getByRole("button", { name: /Reviewer A/ }).press("Enter");
  await expect(page.getByRole("complementary", { name: "Reviewer A details" })).toContainText("Not running");
  await page.getByRole("button", { name: /invented-moe/ }).click();
  await expect(view).toContainText("invented, not measured");
});

test("models and providers show the configuration and what is unknown", async ({ page }) => {
  await page.goto(`${FAKE}/app/?mode=live`);
  await page.getByRole("button", { name: "Models" }).click();
  await expect(page.getByText(/does not load or unload models with this configuration/)).toBeVisible();
  await page.getByRole("button", { name: "Check now" }).click();
  await expect(page.locator("tbody tr").first()).toContainText("Loaded");
  await page.getByRole("button", { name: "Providers" }).click();
  await expect(page.getByText("Not checked").or(page.getByText("Ready")).first()).toBeVisible();
  await page.getByRole("button", { name: "Evaluations" }).click();
  await expect(page.getByText(/recorded evaluation of version 1/)).toBeVisible();
  await page.getByRole("button", { name: /^Show run/ }).last().click();
  await expect(page.getByRole("region", { name: "Selected run" })).toContainText("say nothing about a model");
  await page.getByLabel(/Compare with a later run/).selectOption({ index: 1 });
  await expect(page.getByRole("region", { name: "Comparison" })).toContainText("a simulated run says nothing about a model");
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBe(0);
});

for (const [width, height] of [[1920, 1080], [2560, 1440], [3440, 1440], [5120, 1440]] as const) {
  test(`nothing overflows at ${width}x${height}`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    await page.goto("/app/?mode=demo");
    await page.getByRole("button", { name: "Pause" }).click();
    await moment(page, 73);
    await expect(page.getByText("Your decision is needed", { exact: true })).toBeVisible();
    expect(await page.evaluate(() => [document.documentElement.scrollWidth - innerWidth, document.documentElement.scrollHeight - innerHeight])).toEqual([0, 0]);
    await expect(page.locator(".companion .view")).toHaveCount(width >= 2560 ? 2 : 0);
    for (const button of await page.locator(".topbar button, .live-head button, .dock button").all()) {
      const b = (await button.boundingBox())!;
      expect(b.x).toBeGreaterThanOrEqual(0);
      expect(b.x + b.width).toBeLessThanOrEqual(width);
    }
  });
}

test("a sample of the second project runs in that project", async ({ page, request }) => {
  await page.goto("/app/?mode=live");
  await expect(page.locator(".starters button")).toHaveCount(8); // the start page offers the first project's samples
  await expect(page.getByLabel("Project")).toHaveValue("shopcart");
  await page.getByLabel("Sample task").selectOption({ label: "Back-to-back shifts are reported as overlapping" });
  await expect(page.getByLabel("Project")).toHaveValue("timesheet");
  await page.getByLabel("Task title").fill("Touching shifts overlap"); // an edited sample stays in its project
  await expect(page.getByLabel("Project")).toHaveValue("timesheet");
  await page.getByLabel("Sample task").selectOption({ label: "Back-to-back shifts are reported as overlapping" });
  await page.getByRole("button", { name: "Start workflow" }).click();
  await expect(page.getByText("Your decision is needed", { exact: true })).toBeVisible({ timeout: 45_000 });
  const newest = (await (await request.get("/api/v2/runs")).json()).find((r: { project: string }) => r.project === "timesheet"); // other tests start runs too
  expect((await (await request.get(`/api/workflows/${newest.id}`)).json()).workflow.data.project.id).toBe("timesheet");
});
