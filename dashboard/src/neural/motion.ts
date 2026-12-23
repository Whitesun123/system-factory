/** Where the neurons are in the middle of a change. The same formula as the vertex shader in `shaders.ts`, so that a
 *  change which interrupts another starts from the picture on the screen. */
type Numbers = ArrayLike<number>;
type Target = { [index: number]: number };
export const smooth = (t: number): number => { const x = Math.min(Math.max(t, 0), 1); return x * x * (3 - 2 * x); };

/** When in a change a neuron moves: they do not all start together. */
export const orderOf = (group: number, cell: number): number => { const seed = group * 0.137 + cell * 3.1; return seed - Math.floor(seed); };

export function drawn(a: { from: Numbers; position: Numbers; fromNormal: Numbers; normal: Numbers; fromSize: Numbers; traits: Numbers }, move: number, out: { position: Target; normal: Target; size: Target }): void {
  for (let i = 0; i < a.fromSize.length; i++) {
    const order = orderOf(a.traits[i * 4 + 1]!, a.traits[i * 4 + 3]!), m = smooth((move - order * 0.35) / 0.65);
    const p = [0, 1, 2].map((k) => a.from[i * 3 + k]! + (a.position[i * 3 + k]! - a.from[i * 3 + k]!) * m) as [number, number, number];
    const wide = (Math.sin(m * 3.14159) * (0.12 + 0.3 * order)) / Math.hypot(p[0] + 0.001, p[1] + 0.001, p[2] + 0.001);
    for (let k = 0; k < 3; k++) {
      out.position[i * 3 + k] = p[k]! + (p[k]! + 0.001) * wide;
      out.normal[i * 3 + k] = a.fromNormal[i * 3 + k]! + (a.normal[i * 3 + k]! - a.fromNormal[i * 3 + k]!) * m;
    }
    out.size[i] = a.fromSize[i]! + (a.traits[i * 4 + 2]! - a.fromSize[i]!) * m;
  }
}
