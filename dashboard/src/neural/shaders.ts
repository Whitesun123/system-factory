/** All light comes from uniforms that the scene fills from a `Moment`. There is no clock in these programs: with the
 *  same uniforms they draw the same picture. */
export const SIGNALS = 16;
/** Scene units a second along the branches, and when a hand-over reaches its region. */
const SPEED = "2.3", ARRIVES = "0.95", PIECE_SPEED = "3.2";
const HEAD = `
uniform vec4 uSignal[${SIGNALS}];      // kind (0 none, 1 burst, 2 travel, 3 sweep), age in seconds, from, to
uniform vec4 uTone[${SIGNALS}];        // colour, strength
uniform vec4 uHold[10];                // colour, level
uniform vec3 uHubA[10]; uniform vec3 uHubB[10];
uniform float uFlash[64]; uniform float uPulse[64]; // strength, and age in seconds or -1, of streamed pieces
uniform vec4 uFlashTone; uniform float uFlashRegion;
uniform sampler2D uCells; uniform float uMeasured; // figures from inside an engine; 0 while no provider sends any
uniform vec3 uRest; uniform vec3 uRest2; uniform float uGlow; uniform float uFar;
float hub(int r, vec3 p) { return min(distance(p, uHubA[r]), distance(p, uHubB[r])); }
float ring(float age, float d) { float t = age - d * 0.42; return t < 0.0 ? 0.0 : smoothstep(0.0, 0.07, t) * exp(-t * 2.4); }
vec4 lit(vec3 p, int region, float group) { // rgb light, a strongest part
  vec3 sum = vec3(0.0); float top = 0.0;
  vec4 h = uHold[region]; float near = exp(-hub(region, p) * 0.75); float steady = h.a * (0.1 + 0.34 * near);
  sum += h.rgb * steady; top = steady;
  for (int i = 0; i < ${SIGNALS}; i++) {
    float kind = uSignal[i].x; if (kind < 0.5 || (kind > 1.5 && kind < 2.5)) continue;
    float e;
    if (kind < 1.5) { int to = int(uSignal[i].w + 0.5); float d = hub(to, p); e = 0.62 * ring(uSignal[i].y, d) * (region == to ? 1.0 : 0.45 * exp(-d * 0.9)); }
    else { float t = uSignal[i].y - (3.3 - p.z) * 0.2; e = t < 0.0 ? 0.0 : 0.75 * smoothstep(0.0, 0.1, t) * exp(-t * 3.0); }
    e *= uTone[i].a; sum += uTone[i].rgb * e; top = max(top, e);
  }
  float f = uFlash[int(group + 0.5)] * (abs(uFlashRegion - float(region)) < 0.5 ? 1.0 : 0.34) * uFlashTone.a;
  sum += uFlashTone.rgb * f; top = max(top, f);
  return vec4(sum, top);
}
// how far an impulse has come on a run of kind 1 (pathway), 2 (bridge) or 3 (branches of a region); below 0 when it is not there
float headOf(int i, float kind, vec2 ends, float seed, out float way) {
  float k = uSignal[i].x, age = uSignal[i].y, to = uSignal[i].w; way = 1.0;
  if (k < 0.5) return -1.0;
  bool burst = k < 1.5, travel = k > 1.5 && k < 2.5; float after = travel ? ${ARRIVES} : 0.0;
  if (kind > 2.5) return (burst || travel) && abs(to - ends.x) < 0.5 ? (age - after) * ${SPEED} : -1.0;
  if (kind > 1.5) {
    if (!burst && !travel) return (age - 0.6 - 0.5 * seed) / 0.95;
    bool a = abs(to - ends.x) < 0.5, b = abs(to - ends.y) < 0.5; if (!a && b) way = -1.0;
    return a || b ? (age - after - 0.22 - 0.35 * seed) / 0.95 : -1.0;
  }
  if (!travel) return -1.0;
  bool there = abs(uSignal[i].z - ends.x) < 0.5 && abs(to - ends.y) < 0.5, back = abs(uSignal[i].z - ends.y) < 0.5 && abs(to - ends.x) < 0.5;
  if (!there && back) way = -1.0;
  return there || back ? (age - 0.15 * seed) / ${ARRIVES} : -1.0;
}
float fading(float kind, float head) { return kind > 2.5 ? 1.0 - smoothstep(2.6, 5.1, head) : 1.0; }
float depthOf(vec4 mv) { return clamp((-mv.z - uFar + 3.4) / 6.8, 0.0, 1.0); }
`;
const MOVED = `uniform float uMove;
vec3 moved(vec3 a, vec3 b, float order, out float m) { m = smoothstep(order * 0.35, 0.65 + order * 0.35, uMove); if (m >= 1.0) return b; // exactly there, wherever it came from
  vec3 p = mix(a, b, m);
  return p + normalize(p + vec3(0.001)) * sin(m * 3.14159) * (0.12 + 0.3 * order); } // neurons pass around each other`;
/** Neurons facing away are dimmer: the folds stay readable although everything is light. */
const FACING = `float facing(vec3 n, vec4 mv) { if (dot(n, n) < 0.1) return 0.62; float f = dot(normalize(normalMatrix * n), normalize(-mv.xyz)); return 0.2 + 0.8 * smoothstep(-0.25, 0.55, f); }`;

export const NEURON_V = `${HEAD}${FACING}${MOVED}
attribute vec3 from; attribute vec3 fromNormal; attribute vec3 facingOut; attribute vec4 traits; attribute float fromSize;
uniform float uScale; varying vec3 vColor; varying float vCore;
void main() {
  float m; vec3 p = moved(from, position, fract(traits.y * 0.137 + traits.w * 3.1), m), n = m >= 1.0 ? facingOut : mix(fromNormal, facingOut, m);
  int region = int(traits.x + 0.5); vec4 mv = modelViewMatrix * vec4(p, 1.0); vec4 l = lit(p, region, traits.y);
  float size = m >= 1.0 ? traits.z : mix(fromSize, traits.z, m), far = depthOf(mv), f = facing(n, mv);
  vec3 rest = mix(uRest, uRest2, clamp(p.y * 0.22 + 0.5 + 0.25 * (traits.w - 0.5), 0.0, 1.0));
  float measured = uMeasured * texture2D(uCells, vec2(traits.w, 0.5)).r;
  vColor = rest * (0.3 + 0.75 * size) * uGlow * f * mix(1.6, 0.2, far) + l.rgb * mix(1.3, 0.5, far) * (0.35 + 0.65 * f) + vec3(1.0, 0.86, 0.55) * measured;
  vCore = clamp(l.a + measured, 0.0, 1.0);
  gl_Position = projectionMatrix * mv;
  gl_PointSize = size < 0.01 ? 0.0 : clamp(uScale * (0.02 + 0.026 * size + 0.06 * vCore) / -mv.z, 1.2, 64.0);
  if (size < 0.01) gl_Position = vec4(2.0, 2.0, 2.0, 1.0);
}`;
export const NEURON_F = `varying vec3 vColor; varying float vCore;
void main() { float d = length(gl_PointCoord - 0.5) * 2.0; if (d > 1.0) discard; float body = smoothstep(0.5, 0.18, d), halo = exp(-d * d * 4.0) - 0.018;
  gl_FragColor = vec4(mix(vColor, vec3(1.0), body * vCore * 0.5) * (body * 0.95 + halo * (0.32 + 0.5 * vCore)), 1.0); }`;

export const LINK_V = `${HEAD}${FACING}${MOVED}
attribute vec3 from; attribute float order; attribute vec4 path; attribute float group; attribute vec3 facingOut; uniform float uTract; uniform float uDim;
varying vec3 vColor; varying float vAlong; varying float vSeed;
void main() {
  float m; vec3 p = uTract < 0.5 ? moved(from, position, order, m) : position; // a connection follows its two neurons
  vec4 mv = modelViewMatrix * vec4(p, 1.0); bool branch = uTract > 2.5; vAlong = branch ? 0.0 : path.z; vSeed = branch ? 0.0 : path.w;
  if (branch) { // unlit until an impulse runs along it
    vec3 sum = vec3(0.0); bool any = false; float way, f = 0.45 + 0.55 * facing(facingOut, mv);
    for (int i = 0; i < ${SIGNALS}; i++) { float head = headOf(i, 3.0, path.xy, 0.0, way); if (head < 0.0) continue; any = true; float d = head - path.z;
      if (d > -0.12) sum += uTone[i].rgb * uTone[i].a * (d < 0.0 ? 1.0 + d / 0.12 : exp(-d * 1.5)) * fading(3.0, head); }
    float age = uPulse[int(group + 0.5)];
    if (age >= 0.0 && abs(uFlashRegion - path.x) < 0.5) { any = true; float d = age * ${PIECE_SPEED} - path.z; if (d > -0.12) sum += uFlashTone.rgb * (d < 0.0 ? 1.0 + d / 0.12 : exp(-d * 2.4)) * 0.8; }
    vColor = sum * f * mix(1.0, 0.4, depthOf(mv)); gl_Position = any ? projectionMatrix * mv : vec4(2.0, 2.0, 2.0, 1.0); return;
  }
  int region = int((path.z < 0.5 ? path.x : path.y) + 0.5); float far = depthOf(mv), f = facing(facingOut, mv);
  vec3 rest = mix(uRest, uRest2, clamp(p.y * 0.22 + 0.5, 0.0, 1.0));
  vec4 l = lit(p, region, group);
  vColor = rest * uGlow * (uTract > 1.5 ? 0.12 : uTract > 0.5 ? 0.07 : 0.36 * f) * mix(1.4, 0.2, far) + l.rgb * (uTract > 0.5 ? 0.1 : 0.4 * (0.3 + 0.7 * f)) * mix(1.15, 0.4, far);
  if (uTract > 0.5) for (int i = 0; i < ${SIGNALS}; i++) { // a hand-over runs along its pathway; work crosses to the other hemisphere
    float way, head = headOf(i, uTract, path.xy, path.w, way); if (head < 0.0) continue;
    float d = head - (way > 0.0 ? path.z : 1.0 - path.z), e = d < 0.0 ? smoothstep(-0.05, 0.0, d) : exp(-d * 4.5);
    vColor += uTone[i].rgb * e * uTone[i].a * (uTract > 1.5 ? 0.6 : 0.95);
  }
  vColor *= uDim; gl_Position = projectionMatrix * mv;
}`;
export const LINK_F = `uniform float uForm; varying vec3 vColor; varying float vAlong; varying float vSeed;
void main() { float grown = clamp(uForm * 1.7 - vSeed * 0.7, 0.0, 1.0); if (vAlong > grown || grown <= 0.0) discard;
  float tip = uForm < 0.999 ? smoothstep(0.1, 0.0, grown - vAlong) * step(grown, 0.999) : 0.0; gl_FragColor = vec4(vColor * (1.0 + tip * 1.6), 1.0); }`;

/** The impulses themselves: one point for each piece of a run, drawn only while an impulse is on that piece. */
export const SPARK_V = `${HEAD}
attribute vec3 other; attribute vec4 route; attribute vec4 traits; uniform float uScale; uniform float uForm; varying vec3 vColor;
void main() { // route: regions, along from, along to. traits: kind, group, random
  vec4 mv = vec4(0.0); vec3 tone = vec3(0.0); float level = 0.0, way;
  for (int i = 0; i < ${SIGNALS}; i++) {
    float head = headOf(i, traits.x, route.xy, traits.z, way); if (head < 0.0) continue;
    float at = way > 0.0 ? head : 1.0 - head; if (at < route.z || at >= route.w) continue;
    level = uTone[i].a * fading(traits.x, head); tone = uTone[i].rgb; mv = modelViewMatrix * vec4(mix(position, other, (at - route.z) / (route.w - route.z)), 1.0);
  }
  float age = traits.x > 2.5 ? uPulse[int(traits.y + 0.5)] : -1.0, head = age * ${PIECE_SPEED};
  if (age >= 0.0 && abs(uFlashRegion - route.x) < 0.5 && head >= route.z && head < route.w) { level = 0.9 * (1.0 - smoothstep(2.0, 3.5, head)); tone = uFlashTone.rgb; mv = modelViewMatrix * vec4(mix(position, other, (head - route.z) / (route.w - route.z)), 1.0); }
  level *= smoothstep(0.55, 1.0, uForm);
  if (level < 0.02) { gl_Position = vec4(2.0, 2.0, 2.0, 1.0); gl_PointSize = 0.0; vColor = vec3(0.0); return; }
  vColor = tone * level * mix(1.7, 0.6, depthOf(mv)); gl_Position = projectionMatrix * mv;
  gl_PointSize = clamp(uScale * (traits.x > 2.5 ? 0.12 : 0.13) / -mv.z, 3.0, 40.0);
}`;
export const SPARK_F = `varying vec3 vColor;
void main() { float d = length(gl_PointCoord - 0.5) * 2.0; if (d > 1.0) discard; float body = smoothstep(0.34, 0.08, d), halo = exp(-d * d * 5.0) - 0.0067;
  gl_FragColor = vec4(mix(vColor, vec3(max(vColor.r, max(vColor.g, vColor.b))), body * 0.6) * (body + halo * 0.55), 1.0); }`;
