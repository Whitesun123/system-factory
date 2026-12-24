import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { defineConfig } from "@playwright/test";
import { FAKE_PORT, LIVE_PORT, MAIN } from "./e2e/ports";

/** Uses the installed Chrome and starts its own servers with empty data folders. No model is contacted.
 *  SF_E2E_PORT is the first of four neighbouring ports. SF_PYTHON names the Python that has the application installed. */
const python = process.env.SF_PYTHON ?? "python";
const data = () => mkdtempSync(join(tmpdir(), "sf-e2e-"));
// GPU slot notes of the scripted server must not mix with this machine's real slot
const isolated = data();
export default defineConfig({
  testDir: "e2e", timeout: 60_000, fullyParallel: true, workers: 3, reporter: "list", outputDir: "test-results",
  use: { baseURL: `http://127.0.0.1:${MAIN}`, channel: "chrome", viewport: { width: 1920, height: 1080 },
    launchOptions: { args: ["--use-angle=d3d11", "--enable-gpu", "--ignore-gpu-blocklist"] } },
  webServer: [
    { command: `"${python}" -m systemfactory serve --port ${MAIN}`, cwd: "..", url: `http://127.0.0.1:${MAIN}/api/health`, env: { SF_DATA_DIR: data() } },
    { command: `"${python}" dashboard/e2e/serve_fake.py ${FAKE_PORT} "${data()}"`, cwd: "..", url: `http://127.0.0.1:${FAKE_PORT}/api/health`, env: { LOCALAPPDATA: isolated, XDG_STATE_HOME: isolated } },
    { command: `"${python}" dashboard/e2e/serve_fake.py ${LIVE_PORT} "${data()}"`, cwd: "..", url: `http://127.0.0.1:${LIVE_PORT}/api/health`, env: { LOCALAPPDATA: isolated, XDG_STATE_HOME: isolated } }],
});
