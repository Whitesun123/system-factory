import type { Activity } from "../lib/run";

export const COLORS: Record<Activity, string> = {
  idle: "#566074", waiting: "#6d7788", loading: "#c98500", inference: "#4a8cff", reviewing: "#9b6bff", testing: "#199e70",
  working: "#8a97ab", person: "#f0b429" };
export const ACTIVITY_NAMES: Record<Activity, string> = {
  idle: "Idle", waiting: "Waiting for the GPU", loading: "Loading a model", inference: "Generating", reviewing: "Reviewing",
  testing: "Testing", working: "Working", person: "Waiting for you" };
export type Tone = Activity | "bad";
export const TONES: Record<Tone, string> = { ...COLORS, idle: "#64789c", working: "#8fb0dc", waiting: "#8492a8", bad: "#ff5d5d" };
