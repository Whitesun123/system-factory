import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { App } from "../App";
import { onProject } from "../lib/host";
import { setSettings, useStore } from "../store";
import type { Session } from "../types";
import { Composer } from "./Composer";

vi.mock("../live/LivePanel", () => ({ LivePanel: () => null }));
vi.mock("../store", async (original) => ({ ...(await original<object>()), start: () => undefined })); // no server here
const initial = useStore.getState();
const session = { version: "2", project: "shopcart", config: null, configured: false, samples: [{ key: "a", project: "shopcart", label: "", title: "A sample", body: "b" }],
  projects: [{ id: "mine", summary: "Your project: 4 files", own: true }, { id: "shopcart", summary: "Included", own: false }] } as unknown as Session;
const kept = new Map<string, string>(), sent: string[] = [], heard = new Set<(e: { data: unknown }) => void>();
const say = (data: unknown) => act(() => heard.forEach((h) => h({ data })));
const inWindow = () => vi.stubGlobal("chrome", { webview: { postMessage: (t: string) => sent.push(t),
  addEventListener: (_: string, h: (e: { data: unknown }) => void) => heard.add(h), removeEventListener: (_: string, h: (e: { data: unknown }) => void) => heard.delete(h) } });
const button = (name: string) => screen.queryByRole<HTMLButtonElement>("button", { name });
const project = () => screen.getByLabelText<HTMLSelectElement>("Project");

beforeEach(() => {
  vi.stubGlobal("matchMedia", () => ({ matches: false, addEventListener: () => undefined, removeEventListener: () => undefined }));
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  sent.length = 0; heard.clear(); kept.clear(); vi.stubGlobal("localStorage", { getItem: (k: string) => kept.get(k) ?? null, setItem: (k: string, v: string) => kept.set(k, v) }); useStore.setState({ ...initial, mode: "live", session, settings: { ...initial.settings, project: "" } }); });
afterEach(() => vi.unstubAllGlobals());

it("asks the window for a dialog and names no folder", () => {
  inWindow();
  render(<Composer talk={null} streaming={false} />);
  expect(button("Update")).toBeNull(); // an included project has no folder
  fireEvent.click(button("Add project")!);
  fireEvent.change(project(), { target: { value: "mine" } });
  fireEvent.click(button("Update")!);
  expect(sent).toEqual(["add-project", "update-project:mine"]);
});

it("is disabled in a browser and says what to do", () => {
  render(<Composer talk={null} streaming={false} />);
  expect(button("Add project")!.disabled).toBe(true);
  expect(button("Add project")!.title).toContain("add-project <folder>");
});

it("selects what the window added, remembers it, and drops a chosen sample", async () => {
  inWindow();
  const asked: string[] = [];
  vi.stubGlobal("fetch", (url: string) => { asked.push(url); return Promise.resolve(new Response(JSON.stringify(session), { headers: { "Content-Type": "application/json" } })); });
  useStore.setState({ session: { ...session, projects: session.projects.slice(1) } });
  render(<App />);
  fireEvent.change(screen.getByLabelText("Sample task"), { target: { value: "a" } });
  expect(project().value).toBe("shopcart");
  say("project:mine");
  await vi.waitFor(() => expect(project().value).toBe("mine"));
  expect(kept.get("sf-settings")).toContain('"project":"mine"');
  expect(screen.getByLabelText<HTMLInputElement>("Task title").value).toBe(""); // the sample's text does not go to the new project
  expect(asked.some((u) => u.includes("session"))).toBe(true);
});

it("falls back when the remembered project is gone, and ignores other messages", () => {
  inWindow();
  const changed = vi.fn(), stop = onProject(changed);
  say({ data: 1 });
  say("something");
  expect(changed).not.toHaveBeenCalled();
  stop();
  setSettings({ project: "gone" });
  render(<Composer talk={null} streaming={false} />);
  expect(project().value).toBe("shopcart");
});

it("says that a project of one's own needs an example that can be run", () => {
  setSettings({ project: "mine" });
  render(<Composer talk={null} streaming={false} />);
  const text = screen.getByLabelText("Task description");
  fireEvent.change(text, { target: { value: "It is wrong." } });
  expect(screen.queryByText(/Without one the workflow stops/)).not.toBeNull();
  fireEvent.change(text, { target: { value: "It is wrong.\n>>> f(1)\n2" } });
  expect(screen.queryByText(/Without one the workflow stops/)).toBeNull();
});
