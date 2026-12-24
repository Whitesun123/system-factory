import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { api } from "../lib/api";
import { usd } from "../lib/format";
import { useStore } from "../store";
import type { ConfigEdit, Configuration as Loaded, ConfigTarget } from "../types";
import { cloudEdit } from "./CloudModels";
import { Configuration } from "./Configuration";

const target = (id: string, provider: string, paid = false): ConfigTarget => ({ id, provider, model: `${id}-model`, variant: null, quantization: null, context_limit: 1000, max_output_tokens: 100,
  price: paid ? { input_microusd: 4_000_000, output_microusd: 20_000_000, source: "list", checked_on: "2026-12-24" } : null });
const loaded = (key: "saved" | null, enabled = false): Loaded => ({ editable: true, reason: null, config: { sha256: "a".repeat(64), profile: "balanced", limits: { max_iterations: 4 }, targets: [target("local", "basalt"), target("spare", "basalt")],
  roles: ["coder", "reviewer_a", "reviewer_b"].map((role) => ({ role, primary: "local", fallbacks: role === "coder" ? [{ target: "spare", reasons: ["unavailable"] }] : [], shortlist: [] })),
  cloud: { keys_unavailable: null, spent_month_microusd: 1_234_500, max_cost_microusd: enabled ? 3_000_000 : 0, max_month_cost_microusd: enabled ? 9_000_000 : 0, vendors: [
    { id: "anthropic", name: "Anthropic", endpoint: "https://example.invalid", keys_at: "example.invalid", key, variable: null, problem: null, enabled, price_source: "list", checked_on: "2026-12-24", models: [target("paid", "anthropic", true)] }] } } });
const page = (c: Loaded) => { vi.spyOn(api, "configuration").mockResolvedValue(c); render(<Configuration />); return screen.findByRole("region", { name: "Cloud models" }); };

beforeEach(() => useStore.setState({ mode: "live" }));
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

test("a key is sent once, cleared from the page, and never shown", async () => {
  const save = vi.spyOn(api, "saveKey").mockResolvedValue(undefined), cloud = await page(loaded(null));
  expect(within(cloud).queryByRole("checkbox")).toBeNull();
  const field = within(cloud).getByLabelText<HTMLInputElement>("Anthropic: API key");
  expect(field.type).toBe("password");
  fireEvent.change(field, { target: { value: "sk-secret-1234" } });
  fireEvent.click(within(cloud).getByRole("button", { name: "Save key for Anthropic" }));
  expect(await within(cloud).findByText("Key saved.")).toBeTruthy();
  expect(save).toHaveBeenCalledExactlyOnceWith("anthropic", "sk-secret-1234");
  expect(field.value).toBe("");
});

test("switching a provider on offers its models and sends the consent and the limits", async () => {
  const check = vi.spyOn(api, "checkConfiguration").mockResolvedValue({ changes: [] }), cloud = await page(loaded("saved")), coder = screen.getByLabelText<HTMLSelectElement>("Coder: model");
  expect(within(coder).queryByText(/paid-model/)).toBeNull();
  fireEvent.click(within(cloud).getByLabelText("Use Anthropic"));
  expect(within(coder).getByText("paid-model · anthropic · $4.00 in, $20.00 out")).toBeTruthy();
  fireEvent.change(coder, { target: { value: "paid" } });
  fireEvent.click(within(cloud).getByLabelText(/Send issue texts, source code/));
  fireEvent.change(within(cloud).getByLabelText(/Limit for one workflow/), { target: { value: "1,50" } });
  fireEvent.click(screen.getByRole("button", { name: "Check the changes" }));
  await waitFor(() => expect(check).toHaveBeenCalled());
  const sent: ConfigEdit = check.mock.calls[0]![0];
  expect(sent.cloud).toEqual({ vendors: ["anthropic"], share_source: true, max_cost_microusd: 1_500_000, max_month_cost_microusd: 20_000_000 });
  fireEvent.click(within(cloud).getByLabelText("Use Anthropic"));
  expect(coder.selectedOptions[0]!.textContent).toMatch(/provider of this one is switched off/);
  fireEvent.click(within(cloud).getByLabelText("Use Anthropic"));
  expect(within(cloud).getByLabelText<HTMLInputElement>(/Send issue texts, source code/).checked).toBe(false); // consent is for named recipients
  expect(sent.roles[0]).toEqual({ role: "coder", primary: "paid", fallbacks: [] }); // a role never falls back from the cloud to this computer
});

test("an amount that is no number is explained and nothing is sent", async () => {
  const check = vi.spyOn(api, "checkConfiguration"), cloud = await page(loaded("saved", true));
  fireEvent.change(within(cloud).getByLabelText(/Limit for a month/), { target: { value: "lots" } });
  fireEvent.click(screen.getByRole("button", { name: "Check the changes" }));
  expect((await screen.findByRole("alert")).textContent).toContain("Limit for a month: enter an amount in US dollars");
  expect(check).not.toHaveBeenCalled();
  expect(within(cloud).getByText(/Spent this month: \$1.2345/)).toBeTruthy();
  expect(within(cloud).getByRole<HTMLButtonElement>("button", { name: "Remove key for Anthropic" }).disabled).toBe(true);
});

test("a key test reports what the provider said", async () => {
  const ask = vi.spyOn(api, "testKey").mockResolvedValueOnce({ ok: false, detail: "HTTP 401", missing: [] }).mockResolvedValueOnce({ ok: true, detail: null, missing: ["paid-model"] }), cloud = await page(loaded("saved"));
  fireEvent.click(within(cloud).getByRole("button", { name: "Test key for Anthropic" }));
  expect(await within(cloud).findByText("HTTP 401")).toBeTruthy();
  fireEvent.click(within(cloud).getByRole("button", { name: "Test key for Anthropic" }));
  expect(await within(cloud).findByText(/The key works. Not offered to it: paid-model/)).toBeTruthy();
  expect(ask).toHaveBeenCalledTimes(2);
});

test("terms are only sent when a cloud provider is or was in use", () => {
  const none = { vendors: [], share: false, workflow: "2", month: "20" }, one = { ...none, vendors: ["openai"], share: true };
  expect(cloudEdit(none, none)).toBeNull();
  expect(cloudEdit(none, one)).toEqual({ vendors: [], share_source: false, max_cost_microusd: 0, max_month_cost_microusd: 0 });
  for (const bad of ["0", "", "1,000", "0x5", "1e2", "2000"]) expect(() => cloudEdit({ ...one, workflow: bad }, none)).toThrow("above 0");
  expect(cloudEdit({ ...one, workflow: "4.1", month: "1.005" }, none)).toMatchObject({ max_cost_microusd: 4_100_000, max_month_cost_microusd: 1_005_000 });
});

test("small amounts of money do not look free", () => {
  expect([usd(null), usd(0), usd(12), usd(6000), usd(2_000_000)]).toEqual(["—", "$0.00", "under $0.0001", "$0.0060", "$2.00"]);
});
