/** From the known facts of a model to the parameters of its picture. A missing fact takes a neutral value and is
 *  reported as missing; it is never estimated. */
import type { ModelFacts } from "../types";

export interface Fact { value: string | number; source: string }
export type Facts = Record<string, Fact>;

export interface Shape {
  key: string; seed: number; family: number; layers: number; heads: number; kvHeads: number; experts: number; share: number; fill: number; grain: number;
  /** Neighbours that each neuron is joined to, the size of the folds, the proportions, and two hues in degrees. */
  weave: number; fold: number; wide: number; tall: number; hue: number; hue2: number;
}
export interface FactRow { key: string; name: string; value: string | null; source: string | null; shapes: string }

const NEUTRAL = { layers: 32, heads: 16, share: 0.5, fill: 0.86, grain: 1, weave: 3 };
/** Teal to magenta. Gold, orange, red and green are kept for measured figures, loading, failure and tests. The number
 *  only decides which identity gets which hue; this one sets the models in use at the time well apart. */
const HUES = [165, 335] as const, SPREAD = 1494;
export const hash = (text: string): number => { let h = 2166136261; for (let i = 0; i < text.length; i++) h = Math.imul(h ^ text.charCodeAt(i), 16777619); return h >>> 0; };
const clamp = (v: number, lo: number, hi: number) => Math.min(Math.max(v, lo), hi);
const whole = (f: Fact | undefined): number | null => (typeof f?.value === "number" && f.value > 0 ? f.value : null);
const words = (f: Fact | undefined): string | null => (f === undefined ? null : String(f.value));

/** The facts of one model of one provider. The same name at another provider is another model. */
export const factsOf = (all: ModelFacts, provider: string, model: string | null): Facts =>
  (all.find((f) => f.model === model && f.provider === provider) ?? (provider ? undefined : all.find((f, _, list) => f.model === model && list.filter((x) => x.model === model).length === 1)))?.facts ?? {};

/** Bits for each weight when the format name states them; otherwise null. */
export function bitsOf(format: string | null): number | null {
  if (!format) return null;
  const f = format.toUpperCase(), stated = /(\d+(?:\.\d+)?)[ -]?(?:BIT|BPW)/.exec(f) ?? /(?:NVFP|MXFP|BF|FP|IQ|Q|F)(\d+)/.exec(f);
  const bits = stated ? Number(stated[1]) : NaN;
  return bits >= 1 && bits <= 32 ? bits : null;
}

/** The same model name and facts give the same shape. Without a model the shape is the neutral network. */
export function shapeOf(model: string | null, facts: Facts = {}, provider = ""): Shape {
  if (model === null) return { key: "none", seed: 7, family: 0, layers: NEUTRAL.layers, heads: 0, kvHeads: 0, experts: 0, share: 0, fill: NEUTRAL.fill, grain: 1, weave: NEUTRAL.weave, fold: 2.8, wide: 1, tall: 1, hue: 219, hue2: 226 };
  const identity = words(facts.identity) ?? (provider ? `${provider}/${model}` : model), layers = whole(facts.layers) ?? NEUTRAL.layers, heads = whole(facts.heads) ?? NEUTRAL.heads;
  const experts = whole(facts.experts) ?? 0, embedding = whole(facts.embedding), bits = bitsOf(words(facts.quantization));
  const seed = hash(identity), family = hash(words(facts.architecture) ?? identity) % 997, shared = whole(facts.kv_heads);
  const hue = HUES[0] + (((hash(`${SPREAD}:${identity}`) >>> 8) % 1000) / 1000) * (HUES[1] - HUES[0]), turn = (38 + (seed % 48)) * (seed & 64 ? 1 : -1);
  const shape = {
    seed, family, layers: clamp(layers, 4, 160), heads: clamp(heads, 1, 96),
    kvHeads: clamp(whole(facts.kv_heads) ?? heads, 1, 96), experts: clamp(experts, 0, 256),
    share: experts ? clamp((whole(facts.experts_used) ?? experts / 2) / experts, 0.02, 1) : 0,
    fill: embedding === null ? NEUTRAL.fill : clamp(0.55 + 0.16 * Math.log2(embedding / 1024), 0.5, 1),
    grain: bits === null ? NEUTRAL.grain : clamp(0.72 + bits * 0.04, 0.76, 1.36),
    weave: shared === null ? NEUTRAL.weave : heads / shared >= 6 ? 2 : heads / shared >= 2 ? 3 : 4,
    fold: 2.2 + (family % 11) * 0.16, wide: 0.92 + (family % 5) * 0.035, tall: 0.93 + ((family >> 3) % 5) * 0.035,
    hue: Math.round(hue), hue2: Math.round(hue + turn > HUES[1] || hue + turn < HUES[0] ? hue - turn : hue + turn) };
  return { key: Object.values(shape).join("-"), ...shape };
}

/** Every fact, reported or not, with what it does to the picture. */
export function factRows(facts: Facts): FactRow[] {
  const row = (key: string, name: string, shapes: string): FactRow => ({ key, name, shapes, value: facts[key] === undefined ? null : typeof facts[key]!.value === "number" ? (facts[key]!.value as number).toLocaleString("en-US") : String(facts[key]!.value), source: facts[key]?.source ?? null });
  const identity = row("identity", "Content identity", "Exact folds, placement and colours");
  return [
    row("architecture", "Architecture", "Folds and proportions"), row("parameters", "Parameters", "Shown only"),
    row("layers", "Layers", "Number of slices from front to back"), row("heads", "Attention heads", "Long-range bundles"),
    row("kv_heads", "Key-value heads", "Where the bundles meet, and links for each neuron"), row("embedding", "Embedding width", "Share of neurons shown"),
    row("experts", "Experts per layer", "Clusters on the surface"), row("experts_used", "Experts used per token", "Bright clusters"),
    row("quantization", "Quantization", "Neuron size"), { ...identity, value: identity.value && identity.value.slice(0, 12) }];
}
