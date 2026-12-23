import { useFrame, useThree } from "@react-three/fiber";
import { useEffect, useMemo, useRef, type RefObject } from "react";
import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";

export type Labels = RefObject<Map<string, HTMLElement>>;

/** Draws at most `fps` times a second, and not at all while the page is hidden or `busy` says that nothing changes. */
export function FrameDriver({ fps, busy }: { fps: number; busy?: () => boolean }) {
  const invalidate = useThree((s) => s.invalidate);
  useEffect(() => {
    let frame = 0, last = 0;
    const loop = (t: number) => {
      frame = requestAnimationFrame(loop);
      if (t - last < 1000 / fps - 2) return;
      last = t;
      if (!busy || busy()) invalidate();
    };
    frame = requestAnimationFrame(loop);
    return () => cancelAnimationFrame(frame);
  }, [fps, busy, invalidate]);
  return null;
}

const AHEAD = [0.05, 0.05, 1] as const; // one array: a new one would put the camera back at every render
/** Rotation, zoom and pan. `reset` changes when the person asks for the starting view. */
export function Orbit({ extent, reset, from = AHEAD, onMove }: { extent: number; reset: number; from?: readonly [number, number, number]; onMove?: () => void }) {
  const camera = useThree((s) => s.camera) as THREE.PerspectiveCamera, dom = useThree((s) => s.gl.domElement), size = useThree((s) => s.size);
  const controls = useRef<OrbitControls | null>(null), aspect = size.width / Math.max(size.height, 1);
  useEffect(() => {
    const c = new OrbitControls(camera, dom);
    c.enableDamping = true; c.dampingFactor = 0.12; c.rotateSpeed = 0.7; c.minDistance = 4; c.maxDistance = 48;
    controls.current = c;
    if (onMove) c.addEventListener("change", onMove);
    return () => { c.dispose(); controls.current = null; };
  }, [camera, dom, onMove]);
  useEffect(() => {
    const half = Math.tan(THREE.MathUtils.degToRad(camera.fov / 2)), distance = extent / Math.min(half, half * aspect) + 1;
    camera.position.set(distance * from[0], distance * from[1], distance * from[2]);
    controls.current?.target.set(0, 0, 0);
    controls.current?.update();
  }, [camera, extent, aspect, reset, from]);
  useFrame(() => { controls.current?.update(); });
  return null;
}

/** Adds light without touching the canvas alpha, so the page behind stays visible under a glow. */
export const LIGHT = { blending: THREE.CustomBlending, blendEquation: THREE.AddEquation, blendSrc: THREE.SrcAlphaFactor, blendDst: THREE.OneFactor, blendSrcAlpha: THREE.ZeroFactor, blendDstAlpha: THREE.OneFactor, transparent: true, depthWrite: false } as const;

/** Distant specks: they carry no data and only make rotation and depth readable. */
export function Dust({ count = 260 }: { count?: number }) {
  const geometry = useMemo(() => {
    const g = new THREE.BufferGeometry(), at = new Float32Array(count * 3);
    for (let i = 0; i < count; i++) { const turn = i * 2.39996, y = 1 - (2 * (i + 0.5)) / count, r = 9 + ((i * 7) % 11), flat = Math.sqrt(1 - y * y); at.set([Math.cos(turn) * flat * r, y * r, Math.sin(turn) * flat * r], i * 3); }
    return g.setAttribute("position", new THREE.BufferAttribute(at, 3));
  }, [count]);
  useEffect(() => () => geometry.dispose(), [geometry]);
  return <points geometry={geometry}><pointsMaterial {...LIGHT} color="#6f86b5" size={1.6} sizeAttenuation={false} opacity={0.35} /></points>;
}

const v = new THREE.Vector3();
/** Move an HTML label to a 3D position, `drop` pixels below it, inside the stage. */
export function place(el: HTMLElement | undefined, at: THREE.Vector3, camera: THREE.Camera, size: { width: number; height: number }, drop: number): void {
  if (!el) return;
  v.copy(at).project(camera);
  const half = el.offsetWidth / 2, x = THREE.MathUtils.clamp((v.x * 0.5 + 0.5) * size.width, half + 4, size.width - half - 4);
  el.style.visibility = v.z > 1 ? "hidden" : "visible";
  el.style.transform = `translate(${x.toFixed(1)}px, ${((-v.y * 0.5 + 0.5) * size.height + drop).toFixed(1)}px) translateX(-50%)`;
}

export function useGlow(): THREE.Texture {
  const texture = useMemo(() => {
    const c = document.createElement("canvas");
    c.width = c.height = 128;
    const g = c.getContext("2d")!, r = g.createRadialGradient(64, 64, 0, 64, 64, 64);
    r.addColorStop(0, "rgba(255,255,255,1)"); r.addColorStop(0.18, "rgba(255,255,255,.55)"); r.addColorStop(0.45, "rgba(255,255,255,.14)"); r.addColorStop(1, "rgba(255,255,255,0)");
    g.fillStyle = r; g.fillRect(0, 0, 128, 128);
    return new THREE.CanvasTexture(c);
  }, []);
  useEffect(() => () => texture.dispose(), [texture]);
  return texture;
}
