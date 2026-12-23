import { useReducedMotion } from "../lib/hooks";
import { useStore, type Density, type Quality } from "../store";

export { ACTIVITY_NAMES, COLORS } from "../neural/tones";

/** `pixels` bounds the drawing buffer: on an ultrawide screen it is what costs GPU memory. */
export interface Render { fps: number; dpr: number; pixels: number; still: boolean; reason: string | null }

/** How much the 3D views may draw. While a model uses this machine's GPU slot, they step back. */
export function renderBudget(quality: Quality, slotState: string | undefined, reduced: boolean, ratio: number): Render {
  if (reduced) return { fps: 4, dpr: Math.min(ratio, 1.5), pixels: 4e6, still: true, reason: "Reduced motion" };
  if (quality === "low") return { fps: 15, dpr: 1, pixels: 1.5e6, still: false, reason: "Low-resource mode, 15 frames per second" };
  if (quality === "auto" && slotState === "generating") return { fps: 20, dpr: 1, pixels: 2.5e6, still: false, reason: "Limited to 20 frames per second while a model uses the GPU" };
  return { fps: 60, dpr: Math.min(ratio, 1.75), pixels: quality === "high" ? 14e6 : 8e6, still: false, reason: null };
}
export function useRenderBudget(): Render {
  const quality = useStore((s) => s.settings.quality), slot = useStore((s) => s.readings.at(-1)?.slot?.state);
  return renderBudget(quality, slot, useReducedMotion(), window.devicePixelRatio);
}

/** The share of the usual number of neurons. Fewer are drawn in low-resource mode whatever the setting. */
export const DENSITY: Record<Density, number> = { light: 8000, standard: 22_000, dense: 40_000 };
export const neuronCount = (density: Density, quality: Quality): number => (quality === "low" ? Math.min(DENSITY[density], DENSITY.light) : DENSITY[density]);

let supported: boolean | null = null;
export function hasWebgl(): boolean {
  if (supported === null) {
    const context = document.createElement("canvas").getContext("webgl2");
    supported = context !== null;
    context?.getExtension("WEBGL_lose_context")?.loseContext();
  }
  return supported;
}
