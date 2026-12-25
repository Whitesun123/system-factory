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
export interface Feedback {
  id: string; title: string; severity: string; file: string | null; line: number | null; sources: string[] | null; probe: string | null;
  states: string[]; check_ids: string[];
}
export interface Iteration {
  n: number; status: string; commit: string | null; decision: string | null; reason: string | null; blocking: number | null;
  started_at: number | null; finished_at: number | null; summary: string | null;
  checks: { name: string; ok: boolean | null; note: string | null }[]; feedback: Feedback[];
}
export interface Finding {
  id: string; severity: string; title: string; detail?: string | null; file?: string | null; line?: number | null;
  evidence?: string | null; suggestion?: string | null; check_id?: string | null;
}
/** One check and its recorded result. `output` comes from the execution, never from a model; null if it never ran. */
export interface Receipt {
  at: number; check_id: string; step: string; iteration: number; source: string; review_id: number | null; state: string;
  call: string | null; expected: string | null; requirement_ref: string | null; reason: string | null; backend: string | null;
  image: string | null; exit_code: number | null; timed_out: boolean; commit: string | null; ran: boolean; output: string | null;
}
export interface Review {
  id: number; at: number; iteration: number; agent: string; verdict: string; summary: string; model: string | null;
  simulated: boolean | number; findings: Finding[];
}
export interface Diff { iteration: number | null; at: number; title: string; content: string; truncated: boolean }
export interface Decision {
  artifact_sha256: string | null; commit: string | null; gate_status: string | null; kind: string | null;
  content: string | null; gate: string | null; problems: string[];
  /** Lines missing from `content` because they look like a private key. */ withheld_lines?: number;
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
  cursor: number; diffs: Diff[]; receipts: Receipt[]; decision: Decision | null; cost?: { microusd: number; limit_microusd: number | null } | null; length?: number; telemetry?: Reading[];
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
/** One model with its limits, as the operator's file names it. */
export interface ConfigTarget { id: string; provider: string; model: string; variant: string | null; quantization: string | null; context_limit: number; max_output_tokens: number; price: Price | null }
/** Millionths of a US dollar for a million tokens. Null for a local model, which costs nothing. */
export interface Price { input_microusd: number; output_microusd: number; source: string; checked_on: string }
export interface CloudVendor {
  id: string; name: string; endpoint: string; keys_at: string; key: "saved" | "environment" | null; variable: string | null; problem: string | null; enabled: boolean;
  price_source: string; checked_on: string; models: ConfigTarget[];
}
export interface CloudState { keys_unavailable: string | null; spent_month_microusd: number; max_cost_microusd: number; max_month_cost_microusd: number; vendors: CloudVendor[] }
export interface CloudEdit { vendors: string[]; share_source: boolean; max_cost_microusd: number; max_month_cost_microusd: number }
interface RoleChoice { role: string; primary: string; fallbacks: { target: string; reasons: string[] }[] }
export interface Configuration {
  editable: boolean; reason: string | null;
  config: { sha256: string; profile: string; limits: Record<string, number>; targets: ConfigTarget[]; roles: (RoleChoice & { shortlist: string[] })[]; cloud: CloudState } | null;
}
export interface ConfigEdit { base_sha256: string; profile: string; limits: Record<string, number>; roles: RoleChoice[]; cloud: CloudEdit | null }
export interface ConfigSummary { sha256: string; mode: string; profile: string; problem: string | null; inactive: string[] }
export interface Session {
  version: string; demo: boolean; configured: boolean; at: number; project: string; config: ConfigSummary | null;
  projects: { id: string; summary: string; own: boolean }[];
  samples: { key: string; project: string; label: string; title: string; body: string }[];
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
export interface Rate { count: number; of: number; rate: number | null }
export interface Spread { median: number; p95: number; of: number }
export type EvaluationHead = { run_id: string; readable: false; problems: string[] } | {
  run_id: string; readable: true; problems: string[]; kind: string; label: string; execution: string; created_at: number;
  repetitions: number; suite: string; cases: number; subjects: string[] };
export interface EvaluationSubject {
  subject: string; simulated: boolean; counts: Record<"planned" | "attempted" | "completed" | "failed" | "skipped" | "not_attempted" | "escalated", number>;
  raw: Record<string, Rate> | null; verified: Record<string, Rate>; latency: { total: Spread | null; queue: Spread | null; load: Spread | null };
  decode_tokens_per_second: { value: number; of: number } | null;
}
export interface EvaluationSummary {
  run_id: string; kind: string; execution: string; source: string | null; problems: string[]; repetitions: number;
  suite: { name: string; version: string; size: number; cases: number; held_out: boolean };
  subjects: EvaluationSubject[]; memory: { peak_vram_mib: number | null };
  false_approvals: { case: string; category: string; subject: string; repetition: number }[];
}
export interface EvaluationComparison {
  before: ComparisonSide; after: ComparisonSide; shared: number; shared_cases: number; varied: string[]; against: string[];
  results: { before: Record<string, Rate>; after: Record<string, Rate> } | null;
  changes: { case: string; repetition: number; before: string; after: string; kind: string }[];
  lost: { case: string; repetition: number; reason: string | null }[];
}
export interface ComparisonSide { run_id: string; subject: string; execution: string; simulated: boolean; planned: number; completed: number; failed: number }
