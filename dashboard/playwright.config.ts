import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { defineConfig } from "@playwright/test";

/** Uses the installed Chrome and starts its own servers with empty data folders. No model is contacted.
 *  SF_PYTHON names the Python that has the application installed. */
const python = process.env.SF_PYTHON ?? "python";
const data = () => mkdtempSync(join(tmpdir(), "sf-e2e-"));
// GPU slot notes of the scripted server must not mix with this machine's real slot
const isolated = data();
export default defineConfig({
  testDir: "e2e", timeout: 60_000, fullyParallel: true, workers: 3, reporter: "list", outputDir: "test-results",
  use: { baseURL: "http://127.0.0.1:8797", channel: "chrome", viewport: { width: 1920, height: 1080 },
    launchOptions: { args: ["--use-angle=d3d11", "--enable-gpu", "--ignore-gpu-blocklist"] } },
  webServer: [
    { command: `"${python}" -m systemfactory serve --port 8797`, cwd: "..", url: "http://127.0.0.1:8797/api/health", env: { SF_DATA_DIR: data() } },
    { command: `"${python}" dashboard/e2e/serve_fake.py 8798 "${data()}"`, cwd: "..", url: "http://127.0.0.1:8798/api/health", env: { LOCALAPPDATA: isolated, XDG_STATE_HOME: isolated } },
    { command: `"${python}" dashboard/e2e/serve_fake.py 8799 "${data()}"`, cwd: "..", url: "http://127.0.0.1:8799/api/health", env: { LOCALAPPDATA: isolated, XDG_STATE_HOME: isolated } }],
});
