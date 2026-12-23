// Take screenshots: node e2e/shot.mjs OUT_DIR WIDTHxHEIGHT VIEW:SECONDS...   (the demonstration, paused at a moment)
import { chromium } from "@playwright/test";
const [out, size, ...shots] = process.argv.slice(2);
const [width, height] = size.split("x").map(Number);
const browser = await chromium.launch({ channel: "chrome", args: ["--use-angle=d3d11", "--enable-gpu", "--ignore-gpu-blocklist"] });
const page = await browser.newPage({ viewport: { width, height } });
page.on("console", (m) => { if (["error", "warning"].includes(m.type())) console.log(m.type(), m.text().slice(0, 300)); });
page.on("pageerror", (e) => console.log("pageerror", e.message.slice(0, 500)));
await page.goto(`${process.env.SF_URL ?? "http://127.0.0.1:8765"}/app/?mode=demo`);
await page.getByRole("button", { name: "Pause" }).click();
for (const shot of shots) {
  const [view, at] = shot.split(":");
  await page.getByRole("tab", { name: view }).click();
  await page.getByLabel("Moment shown").evaluate((el, v) => { Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set.call(el, v); el.dispatchEvent(new Event("input", { bubbles: true })); }, String((Number(at) / 74) * 1000));
  await page.waitForTimeout(1600);
  await page.screenshot({ path: `${out}/${size}-${view}-${at}.png` });
}
await browser.close();
