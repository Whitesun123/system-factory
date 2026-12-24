import type { Action, Attachment, ConfigEdit, Configuration, Conversation, ConversationHead, EvaluationComparison, EvaluationHead, EvaluationSummary, ModelFacts, ProviderState, Reading, Run, RunHead, Session } from "../types";

export class ApiError extends Error {
  constructor(readonly status: number, message: string) { super(message); }
}

async function call<T>(method: string, path: string, body?: unknown): Promise<T> {
  const response = await request(method, path, body);
  return (response.status === 204 ? undefined : await response.json()) as T;
}

async function request(method: string, path: string, body?: unknown, signal?: AbortSignal): Promise<Response> {
  let response: Response;
  try {
    response = await fetch(path, { method, signal: signal ?? null, headers: body === undefined ? {} : { "Content-Type": "application/json" },
      body: body === undefined ? null : JSON.stringify(body) });
  } catch {
    throw new ApiError(0, "The local server did not answer.");
  }
  if (!response.ok) throw new ApiError(response.status, await problem(response));
  return response;
}

async function problem(response: Response): Promise<string> {
  try {
    const detail = ((await response.json()) as { detail?: unknown }).detail;
    if (typeof detail === "string") return detail;
    if (Array.isArray(detail)) return detail.map((d) => `${(d.loc ?? []).slice(1).join(".")}: ${d.msg}`).join("; ");
  } catch { /* not JSON: the status is all there is */ }
  return `The server answered with status ${response.status}.`;
}

const V2 = "/api/v2";
export const api = {
  session: () => call<Session>("GET", `${V2}/session`),
  demo: () => call<Run>("GET", `${V2}/demo`),
  runs: () => call<RunHead[]>("GET", `${V2}/runs`),
  run: (id: number) => call<Run>("GET", `${V2}/runs/${id}`),
  start: (body: StartRun) => call<{ id: number }>("POST", `${V2}/runs`, body),
  act: (id: number, action: Action, body?: { actor: string; comment: string; artifact_sha256: string | null }) =>
    call<{ state: string }>("POST", `/api/workflows/${id}/${action}`, body),
  history: () => call<{ readings: Reading[] }>("GET", `${V2}/telemetry`),
  providers: (check = false) => (check ? call<ProviderState>("POST", `${V2}/providers/check`) : call<ProviderState>("GET", `${V2}/providers`)),
  facts: () => call<{ models: ModelFacts; refused: string[] }>("GET", `${V2}/models/facts`),
  benchmarks: () => call<{ report: string | null }>("GET", `${V2}/benchmarks`),
  evaluations: () => call<EvaluationHead[]>("GET", `${V2}/evaluations`),
  evaluation: (id: string) => call<EvaluationSummary>("GET", `${V2}/evaluations/${encodeURIComponent(id)}`),
  compareEvaluations: (before: string, after: string) => call<EvaluationComparison>("GET", `${V2}/evaluations/compare?${new URLSearchParams({ before, after })}`),
  configuration: () => call<Configuration>("GET", `${V2}/configuration`),
  checkConfiguration: (edit: ConfigEdit) => call<{ changes: { field: string; before: string; after: string }[] }>("POST", `${V2}/configuration/check`, edit),
  saveConfiguration: (edit: ConfigEdit) => call<Configuration>("PUT", `${V2}/configuration`, edit),
  saveKey: (vendor: string, key: string) => call<void>("PUT", `${V2}/configuration/keys/${vendor}`, { key }),
  removeKey: (vendor: string) => call<void>("DELETE", `${V2}/configuration/keys/${vendor}`),
  testKey: (vendor: string) => call<{ ok: boolean; detail: string | null; missing: string[] }>("POST", `${V2}/configuration/keys/${vendor}/test`),
  conversations: () => call<ConversationHead[]>("GET", `${V2}/conversations`),
  conversation: (id: string) => call<Conversation>("GET", `${V2}/conversations/${id}`),
  createConversation: (title: string) => call<Conversation>("POST", `${V2}/conversations`, { title }),
  renameConversation: (id: string, title: string) => call<Conversation>("PATCH", `${V2}/conversations/${id}`, { title }),
  deleteConversation: (id: string) => call<void>("DELETE", `${V2}/conversations/${id}`),
  attach: (id: string, name: string, content: string) => call<Attachment>("POST", `${V2}/conversations/${id}/attachments`, { name, content }),
  detach: (id: string, file: string) => call<void>("DELETE", `${V2}/conversations/${id}/attachments/${file}`),
  stop: (id: string) => call<{ stopping: boolean }>("POST", `${V2}/conversations/${id}/stop`),
  send: async (id: string, body: { text: string; role: string; attachments: string[] }, onItem: (item: ChatItem) => void) => {
    const response = await request("POST", `${V2}/conversations/${id}/messages`, body);
    for await (const item of events(response.body!)) onItem(item);
  },
};

export interface StartRun {
  mode: "simulated" | "configured"; sample?: string; project?: string; title?: string; body?: string; profile?: string | null;
  conversation?: string | null; throttle_ms?: number;
  /** Makes it a feature: checks that no agent is shown. */
  held_back?: string;
}
export type ChatItem =
  | { type: "started"; question: number; answer: number }
  | { type: "status"; status: string; omitted?: number; model?: string; context_limit?: number }
  | { type: "text"; text: string }
  | { type: "discard" }
  | { type: "done"; answer: number; status: string; error: string | null };

async function* events(body: ReadableStream<Uint8Array>): AsyncGenerator<ChatItem> {
  const reader = body.pipeThrough(new TextDecoderStream() as unknown as ReadableWritablePair<string, Uint8Array>).getReader();
  let held = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) return;
    held += value;
    const blocks = held.split("\n\n");
    held = blocks.pop()!;
    for (const block of blocks) {
      const data = block.split("\n").find((line) => line.startsWith("data: "));
      if (data) yield JSON.parse(data.slice(6)) as ChatItem;
    }
  }
}
