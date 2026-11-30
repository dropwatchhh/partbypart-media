// Four original towns for the fan-made story series (stills first). Same look as the explainers: low-poly rounded shapes,
// soft PBR, warm key light, one continuous camera. Everything here is original: no Rockstar names, logos, maps or footage.
import React, { useMemo } from "react";
import * as THREE from "three";
import { AbsoluteFill } from "remotion";
import { ThreeCanvas } from "@remotion/three";
import { RoundedBox } from "@react-three/drei";
import { Env } from "../../lib3d/Kitchen";
import { useMat } from "../../lib3d/kit";
import { rnd } from "../../lib3d/scene";

type V = [number, number, number];
const W = 1080, H = 1920;

const useTex = (draw: (c: CanvasRenderingContext2D, w: number, h: number) => void, w = 256, h = 256) =>
  useMemo(() => { const c = document.createElement("canvas"); c.width = w; c.height = h; draw(c.getContext("2d")!, w, h); const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace; t.anisotropy = 4; return t; }, []);

const Sky: React.FC<{ top: string; mid: string; bottom: string; z?: number }> = ({ top, mid, bottom, z = -90 }) => {
  const t = useTex((c, w, h) => { const g = c.createLinearGradient(0, 0, 0, h); g.addColorStop(0, top); g.addColorStop(0.55, mid); g.addColorStop(1, bottom); c.fillStyle = g; c.fillRect(0, 0, w, h); }, 8, 256);
  return <mesh position={[0, 30, z]}><planeGeometry args={[260, 140]} /><meshBasicMaterial map={t} fog={false} /></mesh>;
};

const Box: React.FC<{ p: V; s: V; m: THREE.Material; r?: number; cast?: boolean; rot?: number }> = ({ p, s, m, r = 0.08, cast = true, rot = 0 }) =>
  <RoundedBox args={s} radius={r} smoothness={3} position={p} rotation={[0, rot, 0]} material={m} castShadow={cast} receiveShadow />;

/** window grid texture; lit fraction + glow color */
const useWindows = (lit: number, on: string, off: string, cols = 4, rows = 8, seed = 1) =>
  useTex((c, w, h) => { c.fillStyle = off; c.fillRect(0, 0, w, h); const cw = w / cols, rh = h / rows;
    for (let i = 0; i < cols; i++) for (let j = 0; j < rows; j++) { c.fillStyle = rnd(i * 7 + j * 13, seed) < lit ? on : off; c.fillRect(i * cw + cw * 0.18, j * rh + rh * 0.2, cw * 0.64, rh * 0.6); } }, 256, 512);

const Palm: React.FC<{ p: V; h?: number; lean?: number; trunk: THREE.Material; leaf: THREE.Material }> = ({ p, h = 3.2, lean = 0.15, trunk, leaf }) => (
  <group position={p} rotation={[0, 0, lean]}>
    <mesh material={trunk} position={[0, h / 2, 0]} castShadow><cylinderGeometry args={[0.1, 0.2, h, 8]} /></mesh>
    {Array.from({ length: 8 }, (_, i) => <group key={i} position={[0, h, 0]} rotation={[0, (i / 8) * Math.PI * 2, 0]}><mesh material={leaf} position={[0.75, -0.12, 0]} rotation={[0, 0, -1.2]} castShadow><coneGeometry args={[0.2, 1.7, 4]} /></mesh></group>)}
    <mesh material={leaf} position={[0, h + 0.05, 0]}><sphereGeometry args={[0.22, 8, 6]} /></mesh>
  </group>
);

const Scene: React.FC<{ children: React.ReactNode; fogColor: string; fog: number; cam: { pos: V; look: V; fov?: number }; shadow?: boolean }> = ({ children, fogColor, fog, cam, shadow = true }) => {
  const camera = useMemo(() => { const c = new THREE.PerspectiveCamera(cam.fov ?? 34, W / H, 0.05, 400); c.position.set(...cam.pos); c.lookAt(...cam.look); return c; }, []);
  return (
    <AbsoluteFill style={{ background: fogColor }}>
      <ThreeCanvas width={W} height={H} shadows={shadow} gl={{ antialias: true, preserveDrawingBuffer: true }} camera={camera}>
        <Env intensity={0.3} />
        <fogExp2 attach="fog" args={[fogColor, fog]} />
        {children}
      </ThreeCanvas>
    </AbsoluteFill>
  );
};

const Road: React.FC<{ m: THREE.Material; line: THREE.Material; len?: number; w?: number; y?: number; z0?: number }> = ({ m, line, len = 120, w = 5, y = 0, z0 = -50 }) => (
  <group>
    <mesh material={m} position={[0, y, z0 + len / 2 - 10]} receiveShadow><boxGeometry args={[w, 0.08, len]} /></mesh>
    {Array.from({ length: 24 }, (_, i) => <mesh key={i} material={line} position={[0, y + 0.05, 8 - i * 3.2]}><boxGeometry args={[0.14, 0.02, 1.4]} /></mesh>)}
  </group>
);

/* ---------------------------------------------------------------- 1. MARLIN POINT: sunny coastal */
export const TownCoastal: React.FC = () => {
  const sand = useMat("#F2D9A8"), road = useMat("#7C7F8A"), line = useMat("#FFF6E0"), sea = useMat("#3FB6C8", { roughness: 0.25, metalness: 0.1 });
  const wood = useMat("#B88455"), woodD = useMat("#8A5E3A"), red = useMat("#E8503A"), white = useMat("#FFF8EE"), trunk = useMat("#8B6B4A"), leaf = useMat("#3FA36B");
  const pastel = ["#F6A5B5", "#9FDCCB", "#FFD98A", "#A9C8F4", "#F7B98B"].map((c) => useMat(c)); const roofs = ["#C9503F", "#2F6F7A", "#C9503F"].map((c) => useMat(c));
  const sun = useMemo(() => new THREE.MeshBasicMaterial({ color: "#FFE9A8", fog: false }), []); const glass = useMat("#9ADCEB", { roughness: 0.15 });
  const houses: [number, number, number, number][] = [[-2.5, -2, 2.2, 2.4], [-2.6, -8, 2.4, 3.0], [-2.7, -15, 2.6, 2.6], [-2.8, -24, 3, 3.4], [-3, -36, 3.4, 3.0]];
  return (
    <Scene fogColor="#BFE6F2" fog={0.005} cam={{ pos: [1.0, 3.0, 11.5], look: [-0.2, 2.3, -6], fov: 52 }}>
      <Sky top="#4DB2EC" mid="#9ED9F0" bottom="#FFE9B8" />
      <hemisphereLight args={["#F2FAFF", "#B89C74", 0.9]} />
      <directionalLight position={[-5, 9, 6]} intensity={2.4} color="#FFF0D2" castShadow shadow-mapSize={[1024, 1024]} shadow-camera-left={-14} shadow-camera-right={14} shadow-camera-top={14} shadow-camera-bottom={-40} shadow-camera-far={90} />
      <mesh material={sun} position={[8, 15, -80]}><circleGeometry args={[6, 24]} /></mesh>
      {/* ground: sand left, road, boardwalk, beach, sea right: no empty gaps */}
      <mesh material={sand} position={[-14, -0.05, -40]} receiveShadow><boxGeometry args={[24, 0.1, 130]} /></mesh>
      <Road m={road} line={line} w={4.2} />
      <mesh material={wood} position={[3.6, 0.02, -40]} receiveShadow><boxGeometry args={[3, 0.12, 130]} /></mesh>
      {Array.from({ length: 30 }, (_, i) => <mesh key={i} material={woodD} position={[3.6, 0.09, 8 - i * 1.7]}><boxGeometry args={[3, 0.02, 0.05]} /></mesh>)}
      <mesh material={sand} position={[9, -0.12, -40]} receiveShadow><boxGeometry args={[9, 0.1, 130]} /></mesh>
      <mesh material={sea} position={[40, -0.2, -40]}><boxGeometry args={[60, 0.1, 140]} /></mesh>
      {houses.map(([x, z, w, h], i) => (
        <group key={i}>
          <Box p={[x, h / 2, z]} s={[w, h, 2.6]} m={pastel[i % 5]} />
          <Box p={[x, h + 0.25, z]} s={[w + 0.3, 0.5, 2.9]} m={roofs[i % 3]} r={0.12} />
          <Box p={[x + w / 2 + 0.02, h * 0.55, z + 0.3]} s={[0.06, 0.9, 0.9]} m={glass} r={0.02} cast={false} />
          <Box p={[x + w / 2 + 0.3, 0.9, z]} s={[0.7, 0.1, 1.6]} m={wood} r={0.03} />
        </group>
      ))}
      {[[-0.9, 1.5], [-1.2, -5], [-1.1, -13], [-1.2, -21], [-1.3, -31]].map(([x, z], i) => <Palm key={i} p={[x, 0, z]} h={3.2 + (i % 3) * 0.6} lean={0.12 - (i % 2) * 0.2} trunk={trunk} leaf={leaf} />)}
      {/* lifeguard tower, right foreground, with a red flag */}
      <group position={[4.6, 0, -5]} scale={1.25}>
        <Box p={[0, 1.3, 0]} s={[1.5, 0.12, 1.5]} m={white} />{[[-0.6, -0.6], [0.6, -0.6], [-0.6, 0.6], [0.6, 0.6]].map(([a, b], i) => <mesh key={i} material={wood} position={[a, 0.65, b]}><cylinderGeometry args={[0.07, 0.09, 1.3, 6]} /></mesh>)}
        <Box p={[0, 2.0, 0]} s={[1.3, 1.2, 1.3]} m={white} /><Box p={[0, 2.75, 0]} s={[1.6, 0.18, 1.6]} m={red} /><Box p={[0, 2.1, 0.66]} s={[0.9, 0.5, 0.04]} m={glass} r={0.02} cast={false} />
        <mesh material={wood} position={[0.8, 3.1, 0]}><cylinderGeometry args={[0.03, 0.03, 1.2, 5]} /></mesh><Box p={[1.15, 3.55, 0]} s={[0.7, 0.4, 0.03]} m={red} r={0.01} />
      </group>
      {/* soft low-poly clouds so the sky is never an empty flat */}
      {[[-6, 17, -60, 1.3], [9, 21, -70, 1.6], [-14, 25, -75, 1.1], [2, 13, -55, 0.9]].map(([x, y, z, k], i) => <group key={i} position={[x, y, z]} scale={k}>{[[0, 0, 0, 3], [2.6, -0.3, 0.2, 2.3], [-2.6, -0.4, 0, 2.1], [0.4, 0.9, 0, 2.2]].map(([a, b, c, r], j) => <mesh key={j} position={[a, b, c]}><sphereGeometry args={[r, 10, 8]} /><meshBasicMaterial color="#FFFFFF" transparent opacity={0.92} fog={false} /></mesh>)}</group>)}
      {/* pier far right */}
      <Box p={[13, 0.25, -14]} s={[2.2, 0.2, 24]} m={wood} r={0.03} />{Array.from({ length: 9 }, (_, i) => <mesh key={i} material={woodD} position={[12.2, -0.2, -3 - i * 2.6]}><cylinderGeometry args={[0.1, 0.1, 1.2, 6]} /></mesh>)}
      {/* distant skyline of low beach condos so the horizon is never empty */}
      {Array.from({ length: 9 }, (_, i) => <Box key={i} p={[-9 + i * 2.4, 2 + (i % 3), -62]} s={[2, 4 + (i % 3) * 2, 2]} m={pastel[i % 5]} cast={false} />)}
    </Scene>
  );
};

/* ---------------------------------------------------------------- 2. VELVET STRIP: neon city at night */
export const TownNeon: React.FC = () => {
  const wet = useMat("#1B1B2E", { roughness: 0.18, metalness: 0.65 }), line = useMat("#EDE6FF"), walk = useMat("#2A2840");
  const bl = ["#2D2A4A", "#3A2E55", "#232846", "#31294F"].map((c) => useMat(c)); const win = useWindows(0.45, "#FFD27A", "#14122A", 4, 9, 3), win2 = useWindows(0.3, "#7AF0FF", "#14122A", 4, 9, 8);
  const wm = useMemo(() => new THREE.MeshBasicMaterial({ map: win, fog: true }), [win]), wm2 = useMemo(() => new THREE.MeshBasicMaterial({ map: win2, fog: true }), [win2]);
  const mag = useMemo(() => new THREE.MeshBasicMaterial({ color: "#FF3DA8", fog: false }), []), cyan = useMemo(() => new THREE.MeshBasicMaterial({ color: "#35E6FF", fog: false }), []), amber = useMemo(() => new THREE.MeshBasicMaterial({ color: "#FFB23A", fog: false }), []);
  const store = useMat("#4B3F7A"), awn = useMat("#FF5C8A"), machine = useMat("#D9DDE8", { metalness: 0.4, roughness: 0.35 }), dark = useMat("#0E0C1E");
  const sign = useTex((c, w, h) => { c.fillStyle = "#12102A"; c.fillRect(0, 0, w, h); c.strokeStyle = "#35E6FF"; c.lineWidth = 10; c.strokeRect(10, 10, w - 20, h - 20); c.fillStyle = "#35E6FF"; c.font = "bold 150px Rubik, sans-serif"; c.textAlign = "center"; c.fillText("OPEN", w / 2, h / 2 + 52); }, 512, 256);
  const signM = useMemo(() => new THREE.MeshBasicMaterial({ map: sign, fog: false }), [sign]);
  const rows: [number, number, number][] = [[-3.3, -2, 7], [-3.4, -8, 10], [-3.5, -15, 8], [-3.6, -23, 13], [-3.7, -33, 9]];
  return (
    <Scene fogColor="#1A1233" fog={0.016} cam={{ pos: [2.4, 2.3, 8.5], look: [-2.2, 2.4, -2], fov: 52 }} shadow={false}>
      <Sky top="#0A0A24" mid="#2A1550" bottom="#5B1F6B" />
      <hemisphereLight args={["#6E5CC8", "#1A1030", 0.9]} />
      <directionalLight position={[-4, 8, 6]} intensity={0.9} color="#B7A3FF" />
      <pointLight position={[-2, 3, 4]} color="#FF3DA8" intensity={60} distance={18} /><pointLight position={[2.6, 3, 1]} color="#35E6FF" intensity={50} distance={16} />
      <mesh material={wet} position={[0, -0.02, -40]}><boxGeometry args={[6, 0.08, 140]} /></mesh>
      <mesh material={walk} position={[-4.4, 0.0, -40]}><boxGeometry args={[2.8, 0.14, 140]} /></mesh><mesh material={walk} position={[4.4, 0.0, -40]}><boxGeometry args={[2.8, 0.14, 140]} /></mesh>
      <mesh material={dark} position={[-20, -0.05, -40]}><boxGeometry args={[30, 0.1, 140]} /></mesh><mesh material={dark} position={[20, -0.05, -40]}><boxGeometry args={[30, 0.1, 140]} /></mesh>
      {Array.from({ length: 22 }, (_, i) => <mesh key={i} material={line} position={[0, 0.05, 6 - i * 3.2]}><boxGeometry args={[0.14, 0.02, 1.4]} /></mesh>)}
      {rows.map(([x, z, h], i) => (<group key={"l" + i}><Box p={[x - 0.9, h / 2, z]} s={[3.2, h, 4]} m={bl[i % 4]} r={0.1} /><mesh material={i % 2 ? wm : wm2} position={[x + 0.72, h / 2, z]} rotation={[0, Math.PI / 2, 0]}><planeGeometry args={[3.6, h * 0.92]} /></mesh>{i % 2 === 0 && <Box p={[x + 0.8, h * 0.62, z + 0.6]} s={[0.12, 1.6, 0.5]} m={i % 4 === 0 ? mag : cyan} r={0.03} cast={false} />}</group>))}
      {rows.map(([x, z, h], i) => (<group key={"r" + i}><Box p={[-x + 0.9, h / 2 + 0.5, z - 3]} s={[3.2, h + 1, 4]} m={bl[(i + 2) % 4]} r={0.1} /><mesh material={i % 2 ? wm2 : wm} position={[-x - 0.72, h / 2 + 0.5, z - 3]} rotation={[0, -Math.PI / 2, 0]}><planeGeometry args={[3.6, (h + 1) * 0.92]} /></mesh>{i % 2 === 1 && <Box p={[-x - 0.8, h * 0.55, z - 2.4]} s={[0.12, 1.4, 0.5]} m={amber} r={0.03} cast={false} />}</group>))}
      {/* the 24-hour laundromat, left foreground: storefront, big neon OPEN, washers in the window */}
      <group position={[-2.8, 0, -1.6]}>
        <Box p={[0, 1.4, 0]} s={[3.0, 2.8, 3.2]} m={store} /><Box p={[0.5, 0.75, 1.62]} s={[2.0, 1.2, 0.08]} m={dark} r={0.03} />
        <Box p={[0.5, 2.0, 1.9]} s={[2.4, 0.18, 0.9]} m={awn} r={0.05} />
        {[0, 1, 2].map((i) => <group key={i}><Box p={[-0.1 + i * 0.62, 0.6, 1.5]} s={[0.5, 0.7, 0.5]} m={machine} /><mesh position={[-0.1 + i * 0.62, 0.62, 1.76]}><circleGeometry args={[0.17, 14]} /><meshBasicMaterial color={i === 1 ? "#FF3DA8" : "#7AF0FF"} /></mesh></group>)}
        <mesh material={signM} position={[0.4, 3.35, 1.65]}><planeGeometry args={[2.2, 1.1]} /></mesh>
      </group>
      {/* street lamps with colored halos */}
      {[1.2, -5, -12, -20].map((z, i) => <group key={i} position={[2.6, 0, z]}><mesh material={dark}><cylinderGeometry args={[0.05, 0.06, 3.4, 6]} /></mesh><mesh position={[0, 3.5, 0]} material={i % 2 ? cyan : mag}><sphereGeometry args={[0.18, 10, 8]} /></mesh></group>)}
      {Array.from({ length: 8 }, (_, i) => <Box key={i} p={[-26 + i * 7, 6 + (i % 4) * 3, -70]} s={[5, 12 + (i % 4) * 6, 4]} m={bl[i % 4]} cast={false} />)}
    </Scene>
  );
};

/* ---------------------------------------------------------------- 3. CYPRESS HOLLOW: swamp at dusk */
export const TownSwamp: React.FC = () => {
  const water = useMat("#1F4A44", { roughness: 0.2, metalness: 0.25 }), mud = useMat("#3C3A28"), wood = useMat("#7A5A3A"), woodD = useMat("#4F3A26"), bark = useMat("#5B4A38");
  const moss = useMat("#6F9B5A", { transparent: true, opacity: 0.85, side: THREE.DoubleSide }), leaf = useMat("#3D6B45"), shack = useMat("#A58A68"), roof = useMat("#5A3F32");
  const stone = useMat("#B9B5A6"), glowM = useMemo(() => new THREE.MeshBasicMaterial({ color: "#FFC96A", fog: false }), []), pale = useMemo(() => new THREE.MeshBasicMaterial({ color: "#CFE9C9", transparent: true, opacity: 0.55, fog: true }), []);
  const cyp = (x: number, z: number, h: number, k: number) => (
    <group key={`${x}_${z}`} position={[x, 0, z]}>
      <mesh material={bark} position={[0, h / 2, 0]} castShadow><cylinderGeometry args={[0.28, 0.75, h, 7]} /></mesh>
      <mesh material={leaf} position={[0, h + 0.6, 0]} castShadow><coneGeometry args={[1.6 + k * 0.2, 2.4, 7]} /></mesh><mesh material={leaf} position={[0.2, h - 0.5, 0.2]} castShadow><coneGeometry args={[1.9, 2.2, 7]} /></mesh>
      {Array.from({ length: 5 }, (_, i) => <mesh key={i} material={moss} position={[Math.cos(i * 1.3) * 0.9, h - 1.0 - (i % 2) * 0.4, Math.sin(i * 1.3) * 0.9]} rotation={[0, i, 0]}><planeGeometry args={[0.4, 1.8 + (i % 3) * 0.5]} /></mesh>)}
    </group>);
  return (
    <Scene fogColor="#6E8F7A" fog={0.018} cam={{ pos: [0.2, 2.3, 9], look: [0, 2.8, -14], fov: 44 }}>
      <Sky top="#3A5A62" mid="#9DB89A" bottom="#F0C98A" />
      <hemisphereLight args={["#C8E0D0", "#2C3A2A", 0.95]} />
      <directionalLight position={[-6, 6, 4]} intensity={1.7} color="#FFD9A0" castShadow shadow-mapSize={[1024, 1024]} shadow-camera-left={-14} shadow-camera-right={14} shadow-camera-top={14} shadow-camera-bottom={-40} shadow-camera-far={90} />
      <pointLight position={[0.9, 2.4, 3.6]} color="#FFC96A" intensity={14} distance={9} />
      <mesh material={water} position={[0, -0.12, -40]}><boxGeometry args={[80, 0.1, 140]} /></mesh>
      <mesh material={mud} position={[-12, 0.0, -40]} receiveShadow><boxGeometry args={[14, 0.3, 140]} /></mesh><mesh material={mud} position={[12, 0.0, -40]} receiveShadow><boxGeometry args={[14, 0.3, 140]} /></mesh>
      {/* wooden dock running into the swamp, with a lantern at the end */}
      <Box p={[0.1, 0.25, -2]} s={[2.0, 0.14, 22]} m={wood} r={0.03} />{Array.from({ length: 12 }, (_, i) => <mesh key={i} material={woodD} position={[i % 2 ? -0.9 : 1.1, -0.3, 7 - i * 2]}><cylinderGeometry args={[0.09, 0.1, 1.3, 6]} /></mesh>)}
      <mesh material={woodD} position={[0.95, 1.2, 4.6]}><cylinderGeometry args={[0.05, 0.05, 1.8, 5]} /></mesh><mesh material={glowM} position={[0.95, 2.2, 4.6]}><sphereGeometry args={[0.2, 10, 8]} /></mesh>
      {/* cypress trees on both sides at several depths */}
      {[[-3.2, 3, 6, 0], [-4.4, -4, 7, 1], [-3.4, -10, 6.5, 2], [-4.8, -18, 7.5, 1], [-3.6, -28, 7, 0], [4.8, 1, 6.8, 2], [4.2, -6, 7.4, 1], [5.2, -13, 6.4, 0], [4.4, -22, 7.6, 2], [5, -32, 7, 1]].map(([x, z, h, k]) => cyp(x, z, h, k))}
      {/* tilted shack on stilts, right */}
      <group position={[3.2, 0, -2.5]} rotation={[0, -0.35, 0]}><Box p={[0, 1.6, 0]} s={[2.2, 1.5, 2.0]} m={shack} /><Box p={[0, 2.55, 0]} s={[2.6, 0.3, 2.4]} m={roof} r={0.08} /><mesh position={[-0.2, 1.5, 1.03]}><planeGeometry args={[0.5, 0.5]} /><meshBasicMaterial color="#FFC96A" /></mesh>{[[-0.9, -0.8], [0.9, -0.8], [-0.9, 0.8], [0.9, 0.8]].map(([a, b], i) => <mesh key={i} material={woodD} position={[a, 0.4, b]}><cylinderGeometry args={[0.07, 0.09, 1.6, 6]} /></mesh>)}</group>
      {/* the drowned church: steeple and roof rising out of the water far away, a faint light inside */}
      <group position={[-0.8, -1.0, -19]}><Box p={[0, 1.8, 0]} s={[4.4, 3.6, 5.6]} m={stone} r={0.1} /><mesh material={roof} position={[0, 4.4, 0]} rotation={[0, Math.PI / 4, 0]}><coneGeometry args={[3.7, 2.2, 4]} /></mesh>
        <Box p={[0, 5.6, 2]} s={[1.3, 3.2, 1.3]} m={stone} r={0.06} /><mesh material={roof} position={[0, 8.0, 2]} rotation={[0, Math.PI / 4, 0]}><coneGeometry args={[1.1, 1.8, 4]} /></mesh><mesh position={[0, 5.9, 2.7]}><circleGeometry args={[0.28, 10]} /><meshBasicMaterial color="#FFE9A8" /></mesh></group>
      {/* low mist cards so the water meets the sky softly */}
      {[-6, -14, -24, -36].map((z, i) => <mesh key={i} material={pale} position={[0, 0.6 + i * 0.1, z]} rotation={[-Math.PI / 2, 0, 0]}><planeGeometry args={[70, 14]} /></mesh>)}
    </Scene>
  );
};

/* ---------------------------------------------------------------- 4. PINE MILE: small desert-edge town at sunset */
export const TownSmall: React.FC = () => {
  const asphalt = useMat("#4B4A52"), line = useMat("#F3C94A"), dirt = useMat("#D9A66A"), diner = useMat("#C9CED6", { metalness: 0.5, roughness: 0.3 }), stripe = useMat("#D9423A"), glassM = useMat("#FFD98A", { roughness: 0.2 });
  const poleM = useMat("#5A4A3C"), wire = useMat("#2A2A30"), pine = useMat("#2F5D44"), bark = useMat("#5B4332"), shed = useMat("#8E7B6A"), roofs = useMat("#6E4A3A"), pump = useMat("#E8EBF0");
  const glow = useMemo(() => new THREE.MeshBasicMaterial({ color: "#FFE08A" }), []), sunM = useMemo(() => new THREE.MeshBasicMaterial({ color: "#FFB35A", fog: false }), []);
  const signT = useTex((c, w, h) => { c.fillStyle = "#D9423A"; c.fillRect(0, 0, w, h); c.fillStyle = "#FFF4DC"; c.font = "bold 110px Rubik, sans-serif"; c.textAlign = "center"; c.fillText("EAT", w / 2, h / 2 + 38); }, 256, 160);
  const signM = useMemo(() => new THREE.MeshBasicMaterial({ map: signT }), [signT]);
  return (
    <Scene fogColor="#E7B28A" fog={0.008} cam={{ pos: [3.2, 2.3, 9], look: [-2.6, 2.1, -3], fov: 46 }}>
      <Sky top="#4D5FA8" mid="#E8957A" bottom="#FFD39A" />
      <hemisphereLight args={["#FFD9B8", "#6A4A3A", 0.85]} />
      <directionalLight position={[8, 4, -4]} intensity={2.6} color="#FFB36A" castShadow shadow-mapSize={[1024, 1024]} shadow-camera-left={-14} shadow-camera-right={14} shadow-camera-top={14} shadow-camera-bottom={-40} shadow-camera-far={90} />
      <mesh material={sunM} position={[10, 5, -85]}><circleGeometry args={[7, 28]} /></mesh>
      <mesh material={dirt} position={[0, -0.06, -40]} receiveShadow><boxGeometry args={[120, 0.1, 140]} /></mesh>
      <mesh material={asphalt} position={[0, 0.0, -40]} receiveShadow><boxGeometry args={[4.4, 0.08, 140]} /></mesh>
      {Array.from({ length: 26 }, (_, i) => <mesh key={i} material={line} position={[0, 0.06, 8 - i * 3.2]}><boxGeometry args={[0.14, 0.02, 1.4]} /></mesh>)}
      {/* diner: a silver box with a red stripe, big windows, pole sign */}
      <group position={[-4.0, 0, -2]}>
        <Box p={[0, 1.1, 0]} s={[4.6, 2.2, 3.0]} m={diner} r={0.18} /><Box p={[0, 1.25, 1.52]} s={[4.62, 0.3, 0.06]} m={stripe} r={0.02} cast={false} />
        {[-1.4, -0.45, 0.5, 1.4].map((x, i) => <Box key={i} p={[x, 1.7, 1.54]} s={[0.7, 0.6, 0.05]} m={glassM} r={0.03} cast={false} />)}
        <Box p={[0, 2.35, 0]} s={[4.8, 0.2, 3.2]} m={stripe} r={0.08} /><mesh position={[-0.2, 0.7, 1.6]} material={glow}><planeGeometry args={[0.8, 0.9]} /></mesh>
        <mesh material={poleM} position={[3.0, 2.2, 1.6]}><cylinderGeometry args={[0.08, 0.1, 4.4, 6]} /></mesh><mesh material={signM} position={[3.0, 4.7, 1.6]}><planeGeometry args={[1.8, 1.1]} /></mesh>
      </group>
      {/* gas pumps and a pickup shape on the right */}
      {[0, 1].map((i) => <Box key={i} p={[3.6 + i * 1.0, 0.8, 1.2]} s={[0.4, 1.4, 0.4]} m={pump} r={0.06} />)}
      <Box p={[4.6, 0.7, -3.4]} s={[1.9, 0.8, 4.2]} m={stripe} r={0.2} /><Box p={[4.6, 1.3, -2.6]} s={[1.7, 0.6, 1.8]} m={glassM} r={0.15} />
      <Box p={[5.0, 1.0, -9]} s={[3.2, 2.0, 3.4]} m={shed} /><Box p={[5.0, 2.2, -9]} s={[3.6, 0.4, 3.8]} m={roofs} r={0.08} />
      {/* utility poles and sagging wires receding down the road */}
      {Array.from({ length: 8 }, (_, i) => <group key={i} position={[2.9, 0, 6 - i * 7]}><mesh material={poleM} position={[0, 2.5, 0]}><cylinderGeometry args={[0.09, 0.11, 5, 6]} /></mesh><Box p={[0, 4.8, 0]} s={[1.6, 0.1, 0.1]} m={poleM} r={0.02} cast={false} />{i < 7 && [-0.7, 0.7].map((dx, j) => <mesh key={j} material={wire} position={[dx, 4.6, -3.5]}><boxGeometry args={[0.02, 0.02, 7]} /></mesh>)}</group>)}
      {/* pine belt behind the town, both sides, so the edges are full */}
      {Array.from({ length: 16 }, (_, i) => { const x = (i % 2 ? 1 : -1) * (7 + rnd(i) * 4), z = -6 - i * 3.6; return <group key={i} position={[x, 0, z]}><mesh material={bark} position={[0, 0.9, 0]}><cylinderGeometry args={[0.18, 0.24, 1.8, 6]} /></mesh>{[0, 1, 2].map((k) => <mesh key={k} material={pine} position={[0, 2.0 + k * 0.9, 0]} castShadow><coneGeometry args={[1.5 - k * 0.35, 1.7, 7]} /></mesh>)}</group>; })}
      {Array.from({ length: 10 }, (_, i) => <Box key={i} p={[-38 + i * 8, 2 + (i % 3), -78]} s={[7, 5 + (i % 4) * 2, 3]} m={shed} cast={false} />)}
    </Scene>
  );
};
