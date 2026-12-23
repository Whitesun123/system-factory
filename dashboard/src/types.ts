/** The shapes served by systemfactory/v2/api. A value that was not recorded is null; the interface shows it as such. */
export type Origin = "live" | "demo";
export type AgentKind = "control" | "planner" | "tool" | "test" | "coder" | "session" | "reviewer" | "human";
export type Action = "approve" | "reject" | "retry" | "cancel";

export interface RunHead {
  id: number; origin: Origin; title: string; source: string; project: string; kind: string | null; state: string;
  step: string | null; mode: string | null; execution: string | null; profile: string | null; labels: string[];
  actions: Action[]; created_at: number; started_at: number | null; finished_at: number | null; updated_at: number;
  error: string | null; budget: Record<string, number | null> | null; usage: Record<string, number | null> | null;
}
export interface Agent {
  id: string; name: string; kind: AgentKind; parent: string | null; execution: string | null; status: string | null;
  model: string | null; iteration: number | null; since: number | null;
}
export type SpanKind = "step" | "call" | "tool" | "test" | "review" | "wait";
export interface Span {
  id: string; agent: string; kind: SpanKind; label: string; start: number; end: number | null; status: string;
  iteration: number | null; detail: Record<string, unknown>;
}
export interface Message { id: string; from: string; to: string; at: number; kind: string; label: string }
export interface RunEvent {
  id: number; workflow_id: number; at: number; level: string; step: string | null; actor: string; message: string;
  route: Record<string, unknown> | null;
}
export interface Feedback { title: string; severity: string; file: string | null; sources: string[] | null; probe: string | null }
export interface Iteration {
  n: number; status: string; commit: string | null; decision: string | null; reason: string | null; blocking: number | null;
  started_at: number | null; finished_at: number | null; summary: string | null;
  checks: { name: string; ok: boolean | null; note: string | null }[]; feedback: Feedback[];
}
export interface Finding { severity: string; title: string; detail?: string | null; file?: string | null; line?: number | null }
export interface Review {
  id: number; at: number; iteration: number; agent: string; verdict: string; summary: string; model: string | null;
  simulated: boolean | number; findings: Finding[];
}
export interface Diff { iteration: number | null; at: number; title: string; content: string; truncated: boolean }
export interface Decision {
  artifact_sha256: string | null; commit: string | null; gate_status: string | null; kind: string | null;
  content: string | null; gate: string | null; problems: string[];
}
/** What a provider said about a model, and when. `percent` is null unless the provider reported one. */
export interface ModelEvent {
  /** When a workflow record first contained it, if that differs from `at`. */ known?: number;
  at: number; provider: string; model: string; source: string; percent: number | null; detail: string | null;
  state: "requested" | "loading" | "loaded" | "unloading" | "unloaded" | "failed" | "cancelled" | "unavailable" | "unknown";
}
/** Counters of a running request, as a provider reports them. */
export interface Progress {
  at: number; provider: string; model: string; agent?: string; stage: "queued" | "reading" | "generating" | "idle"; source: string;
  prompt_tokens: number | null; prompt_done: number | null; generated: number | null; tokens_per_second: number | null;
  context_used: number | null; context_limit: number | null;
}
/** Activity measured inside an engine: one value for each slice of the model, in layer order. No provider sends it yet. */
export interface Cells { at: number; provider: string; model: string; kind: "experts" | "weights"; source: string; activity: number[]; placement: number[]; total: number | null }
export type ModelFacts = { provider: string; model: string; facts: Record<string, { value: string | number; source: string }> }[];
export interface Run extends RunHead {
  body: string; agents: Agent[]; spans: Span[]; messages: Message[]; events: RunEvent[]; iterations: Iteration[];
  reviews: Review[]; approvals: { decision: string; actor: string; comment: string | null; ts: number }[];
  cursor: number; diffs: Diff[]; decision: Decision | null; length?: number; telemetry?: Reading[];
  models?: ModelEvent[]; progress?: Progress[]; facts?: ModelFacts;
}
export interface Gpu {
  index: number; name: string | null; utilization_percent: number | null; vram_total_mib: number | null;
  vram_used_mib: number | null; vram_free_mib: number | null; temperature_c: number | null; power_watts: number | null;
  power_limit_watts: number | null;
}
export interface Slot { state: string; model: string | null; since: number | null }
export interface Reading {
  at: number; source: string; gpus: Gpu[]; cpu_percent: number | null; ram_total_mib: number | null;
  ram_available_mib: number | null; slot?: Slot; waiting?: number;
}
export interface Attachment { id: string; message_id: number | null; name: string; characters: number }
export interface ChatMessage {
  id: number; role: "user" | "assistant" | "run"; content: string; status: string; target: string | null;
  model: string | null; input_tokens: number | null; output_tokens: number | null; first_token_seconds: number | null;
  seconds: number | null; error: string | null; workflow_id: number | null; created_at: number; attachments: Attachment[];
}
export interface ConversationHead { id: string; title: string; project: string | null; created_at: number; updated_at: number; messages: number }
export interface Conversation extends Omit<ConversationHead, "messages"> { attachments: Attachment[]; messages: ChatMessage[] }
export interface ConfigSummary { sha256: string; mode: string; profile: string; problem: string | null; inactive: string[] }
export interface Session {
  version: string; demo: boolean; configured: boolean; at: number; project: string; config: ConfigSummary | null;
  samples: { key: string; label: string; title: string; body: string }[];
}
export interface Provider {
  id: string; kind: string; locality: string; endpoint: string; credential: string | null; receives_source: boolean;
  observed: { at: number; status: string; detail: string | null } | null;
}
export interface Target {
  role: string; use: string; reasons: string[]; provider: string; model: string; context_limit: number;
  max_output_tokens: number; quantization: string | null; memory_mib: number | null; memory_source: string | null;
  observed: { residency: string; digest: string | null; quantization: string | null; context_tokens: number | null } | null;
}
export interface ProviderState { config: ConfigSummary | null; providers: Provider[]; targets: Target[]; management: string }
