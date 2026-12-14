#!/usr/bin/env node
/**
 * Code-to-Print Pure 3D Model Showcase Renderer (Dual-Aspect 16:9 + 9:16)
 * Three.js WebGL2 + Headless Chrome Metal GPU + FFmpeg Cinema Master (-14 LUFS)
 *
 * Completely self-contained: loads Three.js from this skill's own node_modules/three.
 * Dynamically auto-frames ANY .glb bounding box for both 16:9 landscape and 9:16 portrait.
 *
 * Usage:
 *   node scripts/render_model_showcase.mjs \
 *     --figure outputs/video_figure.glb --base outputs/video_base.glb \
 *     --meta-json outputs/video_meta.json --title "ULTRAMAN BELIAL" \
 *     --audio video/audio/soundtrack.wav --out-dir video/out/ \
 *     --aspect both --preview
 *
 *   node scripts/render_model_showcase.mjs ... --aspect both --full
 */

import http from 'node:http';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { spawn } from 'node:child_process';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const SKILL_ROOT = path.resolve(__dirname, '..');
const THREE_ROOT = path.join(SKILL_ROOT, 'node_modules', 'three');
const DEFAULT_CHROME = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';

function parseArgs(argv) {
  const cfg = {
    figure: null,
    base: null,
    metaJson: null,
    title: null,
    meta: null,
    subtitle: 'MATTE PLA STUDIO PREVIEW',
    audio: null,
    audioTimeline: null,
    outDir: 'video/out',
    aspect: 'both',
    duration: 18.0,
    fps: 30,
    mode: 'preview',
    seatedY: null,
    idleTimeoutSec: 120,
    chrome: process.env.CHROME_PATH || DEFAULT_CHROME,
  };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === '--figure') cfg.figure = path.resolve(argv[++i]);
    else if (a === '--base') cfg.base = path.resolve(argv[++i]);
    else if (a === '--meta-json') cfg.metaJson = path.resolve(argv[++i]);
    else if (a === '--title') cfg.title = argv[++i];
    else if (a === '--meta') cfg.meta = argv[++i];
    else if (a === '--subtitle') cfg.subtitle = argv[++i];
    else if (a === '--audio') cfg.audio = path.resolve(argv[++i]);
    else if (a === '--audio-timeline') cfg.audioTimeline = path.resolve(argv[++i]);
    else if (a === '--out-dir') cfg.outDir = path.resolve(argv[++i]);
    else if (a === '--aspect') cfg.aspect = argv[++i];
    else if (a === '--duration') cfg.duration = parseFloat(argv[++i]);
    else if (a === '--fps') cfg.fps = parseInt(argv[++i], 10);
    else if (a === '--idle-timeout-sec') cfg.idleTimeoutSec = Number(argv[++i]);
    else if (a === '--seated-y') cfg.seatedY = parseFloat(argv[++i]);
    else if (a === '--preview') cfg.mode = 'preview';
    else if (a === '--full') cfg.mode = 'full';
    else if (a === '--chrome') cfg.chrome = argv[++i];
  }
  return cfg;
}

const cfg = parseArgs(process.argv.slice(2));
if (!(cfg.idleTimeoutSec > 0 && cfg.idleTimeoutSec <= 2147483) ||
    !(cfg.fps > 0 && cfg.duration > 0 && Number.isSafeInteger(Math.round(cfg.fps * cfg.duration)) &&
      Math.round(cfg.fps * cfg.duration) >= 1)) {
  console.error('ERROR: Check --idle-timeout-sec, --duration and --fps. At least one frame is required.');
  process.exit(1);
}
for (const file of [cfg.base, cfg.audio, cfg.metaJson, cfg.audioTimeline]) {
  if (file && !fs.existsSync(file)) {
    console.error('ERROR: Missing input file ' + file);
    process.exit(1);
  }
}
if (!cfg.figure || !fs.existsSync(cfg.figure)) {
  console.error('ERROR: --figure <path/to/video_figure.glb> is required and must exist.');
  process.exit(1);
}
if (!fs.existsSync(THREE_ROOT)) {
  console.error(`ERROR: Local Three.js not found at ${THREE_ROOT}. Run: cd ${SKILL_ROOT} && npm install --omit=dev`);
  process.exit(1);
}

// Load video_meta.json if provided or sitting right beside --figure
let metaData = null;
const autoMetaPath = cfg.metaJson || path.join(path.dirname(cfg.figure), 'video_meta.json');
if (fs.existsSync(autoMetaPath)) {
  metaData = JSON.parse(fs.readFileSync(autoMetaPath, 'utf8'));
}
if (!cfg.base) {
  const autoBase = path.join(path.dirname(cfg.figure), 'video_base.glb');
  if (fs.existsSync(autoBase)) cfg.base = autoBase;
}
if (!cfg.audioTimeline && cfg.audio) {
  const autoTl = path.join(path.dirname(cfg.audio), 'audio_timeline.json');
  if (fs.existsSync(autoTl)) cfg.audioTimeline = autoTl;
}

const displayTitle = (cfg.title || (metaData && metaData.name) || path.basename(cfg.figure, '.glb')).toUpperCase();
const displayMeta = cfg.meta || (
  metaData
    ? `${metaData.height_mm} mm  ·  ${Number(metaData.triangles).toLocaleString('en-US')} TRIANGLES`
    : 'STUDIO SCULPT PREVIEW'
);
const seatedY = cfg.seatedY !== null
  ? cfg.seatedY
  : (metaData && typeof metaData.seated_y === 'number' ? metaData.seated_y : (cfg.base ? 0.118 : 0.0));

const slug = displayTitle.toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_|_$/g, '') || 'model';

const aspects = cfg.aspect === 'both' ? ['16x9', '9x16'] : [cfg.aspect];
for (const asp of aspects) {
  if (asp !== '16x9' && asp !== '9x16') {
    console.error(`ERROR: Unsupported --aspect '${asp}'. Use 16x9, 9x16, or both.`);
    process.exit(1);
  }
}

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'application/javascript; charset=utf-8',
  '.mjs': 'application/javascript; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.glb': 'model/gltf-binary',
  '.png': 'image/png',
};

function buildPageHtml(aspectCfg) {
  const { width, height, aspectName, totalFrames, fps, duration, mode } = aspectCfg;
  const isPortrait = aspectName === '9x16';

  return /* html */ `<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<style>
  * { margin: 0; padding: 0; box-sizing: border-box; }
  html, body { width: ${width}px; height: ${height}px; overflow: hidden; background: #0b0d12; }
  canvas { display: block; width: ${width}px; height: ${height}px; }
</style>
<script type="importmap">
{
  "imports": {
    "three": "/three/build/three.module.js",
    "three/addons/": "/three/examples/jsm/"
  }
}
</script>
</head>
<body>
<canvas id="out" width="${width}" height="${height}"></canvas>
<script type="module">
import * as THREE from 'three';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';

const W = ${width};
const H = ${height};
const IS_PORTRAIT = ${isPortrait ? 'true' : 'false'};
const FPS = ${fps};
const DURATION = ${duration};
const TOTAL_FRAMES = ${totalFrames};
const MODE = ${JSON.stringify(mode)};
const TITLE = ${JSON.stringify(displayTitle)};
const META_LINE = ${JSON.stringify(displayMeta)};
const SUBTITLE = ${JSON.stringify(cfg.subtitle)};
const HAS_BASE = ${cfg.base ? 'true' : 'false'};
const SEATED_Y = ${seatedY};

const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
const smoothstep = (e0, e1, x) => {
  const t = clamp((x - e0) / (e1 - e0), 0, 1);
  return t * t * (3 - 2 * t);
};
const easeInOutCubic = (x) => (x < 0.5 ? 4 * x * x * x : 1 - Math.pow(-2 * x + 2, 3) / 2);
const easeOutCubic = (x) => 1 - Math.pow(1 - clamp(x, 0, 1), 3);

function createSculptMaterial({ baseColor, rimColor, accentColor, isBase }) {
  return new THREE.ShaderMaterial({
    side: THREE.DoubleSide,
    uniforms: {
      uBaseColor:   { value: new THREE.Color(baseColor) },
      uRimColor:    { value: new THREE.Color(rimColor) },
      uAccentColor: { value: new THREE.Color(accentColor) },
      uIsBase:      { value: isBase ? 1.0 : 0.0 },
      uKeyAngle:    { value: 0.0 },
      uRimBoost:    { value: 1.0 },
    },
    vertexShader: /* glsl */ \`
      varying vec3 vWorldNormal;
      varying vec3 vViewDir;
      varying vec3 vWorldPos;
      void main() {
        vec4 wp = modelMatrix * vec4(position, 1.0);
        vWorldPos = wp.xyz;
        vWorldNormal = normalize(mat3(modelMatrix) * normal);
        vViewDir = normalize(cameraPosition - wp.xyz);
        gl_Position = projectionMatrix * viewMatrix * wp;
      }
    \`,
    fragmentShader: /* glsl */ \`
      uniform vec3 uBaseColor;
      uniform vec3 uRimColor;
      uniform vec3 uAccentColor;
      uniform float uIsBase;
      uniform float uKeyAngle;
      uniform float uRimBoost;

      varying vec3 vWorldNormal;
      varying vec3 vViewDir;
      varying vec3 vWorldPos;

      void main() {
        vec3 N = normalize(vWorldNormal);
        if (!gl_FrontFacing) N = -N;
        vec3 V = normalize(vViewDir);

        // Camera-coupled + subtly drifting museum 3-point gallery lighting
        float ca = cos(uKeyAngle);
        float sa = sin(uKeyAngle);
        vec3 Lkey  = normalize(vec3(0.58 * ca - 0.55 * sa, 0.74, 0.58 * sa + 0.55 * ca));
        vec3 Lfill = normalize(vec3(-0.78, 0.24, 0.50));
        vec3 Lrim  = normalize(vec3(-0.35, 0.48, -0.80));

        float ndKey  = max(dot(N, Lkey), 0.0);
        float ndFill = max(dot(N, Lfill), 0.0);
        float ndRim  = max(dot(N, Lrim), 0.0);
        float ndUp   = N.y * 0.5 + 0.5;

        // Screen-space curvature crease AO makes carved panel seams pop cleanly
        vec3 dNdx = dFdx(N);
        vec3 dNdy = dFdy(N);
        float curv = clamp(length(dNdx) + length(dNdy), 0.0, 1.0);
        float creaseAO = 1.0 - smoothstep(0.05, 0.34, curv) * (uIsBase > 0.5 ? 0.16 : 0.30);

        // Soft matte-resin specular + silhouette Fresnel
        vec3 H = normalize(Lkey + V);
        float spec = pow(max(dot(N, H), 0.0), uIsBase > 0.5 ? 42.0 : 28.0) * (uIsBase > 0.5 ? 0.24 : 0.17);
        float fresnel = pow(1.0 - max(dot(N, V), 0.0), 3.0);

        vec3 col = uBaseColor * (0.21 + 0.14 * ndUp + 0.63 * ndKey + 0.23 * ndFill + 0.08 * ndRim) * creaseAO;
        col += vec3(0.96, 0.98, 1.0) * spec * creaseAO;
        col += mix(uRimColor, uAccentColor, 0.16) * fresnel * (0.46 * uRimBoost);

        // Subtle warm bounce from gallery floor on lower surfaces
        float floorBounce = clamp(1.0 - vWorldPos.y * 0.65, 0.0, 1.0) * max(-N.y, 0.0);
        col += vec3(0.14, 0.15, 0.19) * floorBounce * 0.35;

        // Filmic ACES roll-off
        col = (col * (2.51 * col + 0.03)) / (col * (2.43 * col + 0.59) + 0.14);
        gl_FragColor = vec4(clamp(col, 0.0, 1.0), 1.0);
      }
    \`,
  });
}

async function run() {
  const outCanvas = document.getElementById('out');
  const ctx = outCanvas.getContext('2d', { willReadFrequently: true });

  const glCanvas = document.createElement('canvas');
  glCanvas.width = W;
  glCanvas.height = H;
  const renderer = new THREE.WebGLRenderer({
    canvas: glCanvas,
    antialias: true,
    alpha: false,
    preserveDrawingBuffer: true,
    powerPreference: 'high-performance',
  });
  renderer.setSize(W, H, false);
  renderer.setPixelRatio(1);
  renderer.setClearColor(0x0b0d12, 1);

  const scene = new THREE.Scene();
  scene.fog = new THREE.FogExp2(0x0b0d12, 0.075);

  const fovDeg = IS_PORTRAIT ? 35 : 30;
  const camera = new THREE.PerspectiveCamera(fovDeg, W / H, 0.05, 60);

  // Subtle architectural turntable stage floor
  const floorGeo = new THREE.CircleGeometry(9.0, 96);
  floorGeo.rotateX(-Math.PI / 2);
  const floorMat = new THREE.ShaderMaterial({
    uniforms: { uRingRadius: { value: 1.05 } },
    vertexShader: 'varying vec3 vPos; void main(){ vPos = position; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }',
    fragmentShader: /* glsl */ \`
      uniform float uRingRadius;
      varying vec3 vPos;
      void main() {
        float r = length(vPos.xz);
        // Smooth gallery spotlight pool fading into obsidian
        vec3 col = mix(vec3(0.095, 0.105, 0.130), vec3(0.038, 0.043, 0.056), smoothstep(0.15, 3.8, r));
        // Subtle architectural turntable calibration rings
        float ring1 = exp(-abs(r - uRingRadius) * 85.0);
        float ring2 = exp(-abs(r - uRingRadius * 1.42) * 110.0) * 0.45;
        col += vec3(0.32, 0.37, 0.46) * (ring1 * 0.42 + ring2 * 0.30);
        // Soft ground contact shadow beneath base/feet
        float shadow = exp(-r * r / max(0.25, uRingRadius * uRingRadius * 0.55)) * 0.48;
        col *= (1.0 - shadow);
        gl_FragColor = vec4(col, 1.0);
      }
    \`,
  });
  const floor = new THREE.Mesh(floorGeo, floorMat);
  floor.position.y = -0.002;
  scene.add(floor);

  // Delicate floating gallery dust motes
  const dustN = 110;
  const dustPos = new Float32Array(dustN * 3);
  let ds = 92717;
  const drnd = () => { ds = (ds * 1664525 + 1013904223) >>> 0; return ds / 0xffffffff; };
  for (let i = 0; i < dustN; i++) {
    const a = drnd() * Math.PI * 2;
    const rad = 0.9 + drnd() * 3.4;
    dustPos[i * 3 + 0] = Math.cos(a) * rad;
    dustPos[i * 3 + 1] = 0.15 + drnd() * 2.8;
    dustPos[i * 3 + 2] = Math.sin(a) * rad;
  }
  const dustGeo = new THREE.BufferGeometry();
  dustGeo.setAttribute('position', new THREE.BufferAttribute(dustPos, 3));
  const dust = new THREE.Points(
    dustGeo,
    new THREE.PointsMaterial({ color: 0xd0d8e8, size: 0.015, transparent: true, opacity: 0.22 }),
  );
  scene.add(dust);

  // Load 3D assets
  const figMat = createSculptMaterial({ baseColor: 0xd8dce4, rimColor: 0xf4f7fc, accentColor: 0xe63946, isBase: false });
  const baseMat = createSculptMaterial({ baseColor: 0x5c6370, rimColor: 0xd4dcea, accentColor: 0xe63946, isBase: true });

  const loader = new GLTFLoader();
  const root = new THREE.Group();
  scene.add(root);

  const figGltf = await loader.loadAsync('/assets/figure.glb');
  const figObj = figGltf.scene;
  figObj.traverse((c) => { if (c.isMesh) c.material = figMat; });
  figObj.position.y = SEATED_Y;
  root.add(figObj);

  if (HAS_BASE) {
    const baseGltf = await loader.loadAsync('/assets/base.glb');
    const baseObj = baseGltf.scene;
    baseObj.traverse((c) => { if (c.isMesh) c.material = baseMat; });
    root.add(baseObj);
  }

  // Dynamic Bounding-Box Auto-Framing (works for ANY model height, width, or aspect ratio!)
  root.updateMatrixWorld(true);
  const box = new THREE.Box3().setFromObject(root);
  const size = new THREE.Vector3();
  const center = new THREE.Vector3();
  box.getSize(size);
  box.getCenter(center);

  // Recenter XZ cleanly on turntable origin
  root.position.x -= center.x;
  root.position.z -= center.z;
  root.position.y -= box.min.y;
  root.updateMatrixWorld(true);

  const finalBox = new THREE.Box3().setFromObject(root);
  finalBox.getSize(size);
  finalBox.getCenter(center);

  const modelH = Math.max(0.2, size.y);
  const modelW = Math.max(0.2, size.x);
  const modelD = Math.max(0.2, size.z);
  const maxSpanXZ = Math.max(modelW, modelD);
  floorMat.uniforms.uRingRadius.value = Math.max(0.75, maxSpanXZ * 0.68);

  const halfV = Math.tan(THREE.MathUtils.degToRad(fovDeg * 0.5));
  const halfH = halfV * (W / H);

  // Solve exact camera distance so full 360 spin never clips horizontally OR vertically
  const fillV = IS_PORTRAIT ? 0.56 : 0.72;
  const fillH = IS_PORTRAIT ? 0.76 : 0.52;
  const distV = modelH / (2.0 * fillV * halfV);
  const distH = maxSpanXZ / (2.0 * fillH * halfH);
  const FULL_DIST = Math.max(distV, distH);

  // Load optional audio timeline for pre-integrated cumPhase
  let audioTimeline = null;
  try {
    const r = await fetch('/assets/audio_timeline.json');
    if (r.ok) audioTimeline = await r.json();
  } catch (_) {}

  // Shot timing scaled cleanly to DURATION (default 18.0s)
  const S = DURATION / 18.0;
  const T1 = 3.8 * S;
  const T2 = 11.0 * S;
  const T3 = 14.4 * S;

  function drawMinimalOverlay(t, shotIdx, shotLabel, heroAlpha) {
    ctx.save();
    // Subtle dark cinematic vignette
    const vg = ctx.createRadialGradient(W * 0.5, H * 0.48, Math.min(W, H) * 0.30, W * 0.5, H * 0.5, Math.max(W, H) * 0.78);
    vg.addColorStop(0, 'rgba(0,0,0,0)');
    vg.addColorStop(1, 'rgba(6,8,12,0.44)');
    ctx.fillStyle = vg;
    ctx.fillRect(0, 0, W, H);

    // Subtle fade-in / fade-out at film boundaries
    const filmFade = smoothstep(0.0, 0.45, t) * (1.0 - smoothstep(DURATION - 0.55, DURATION, t));

    // Top-left ultra-minimal gallery shot index (respects 9:16 top safe zone)
    const padX = IS_PORTRAIT ? 56 : 64;
    const padY = IS_PORTRAIT ? 120 : 54;
    ctx.globalAlpha = 0.88 * filmFade;
    ctx.fillStyle = '#e63946';
    ctx.beginPath();
    ctx.arc(padX + 5, padY, 4.5, 0, Math.PI * 2);
    ctx.fill();

    ctx.font = IS_PORTRAIT ? '600 22px "SF Mono", Menlo, monospace' : '600 18px "SF Mono", Menlo, monospace';
    ctx.fillStyle = 'rgba(235, 240, 248, 0.86)';
    ctx.textBaseline = 'middle';
    ctx.textAlign = 'left';
    ctx.fillText(shotLabel, padX + 20, padY + 1);

    // Shot 04 Hero Lockup — ultra-minimal gallery title + millimeter/triangle spec
    if (heroAlpha > 0.005) {
      const a = heroAlpha * filmFade;
      ctx.globalAlpha = a;
      const slideY = (1.0 - easeOutCubic(heroAlpha)) * 18;

      if (IS_PORTRAIT) {
        // 9:16 Portrait: centered in lower-safe zone (above Douyin/XHS caption bar)
        const baseY = H * 0.79 + slideY;
        ctx.textAlign = 'center';

        // Thin crimson architectural rule
        ctx.fillStyle = '#e63946';
        ctx.fillRect(W * 0.5 - 32, baseY - 46, 64, 3);

        ctx.font = '700 62px -apple-system, "SF Pro Display", "Helvetica Neue", sans-serif';
        ctx.fillStyle = '#f5f7fb';
        ctx.fillText(TITLE, W * 0.5, baseY);

        ctx.font = '500 24px "SF Mono", Menlo, monospace';
        ctx.fillStyle = 'rgba(202, 212, 228, 0.88)';
        ctx.fillText(META_LINE, W * 0.5, baseY + 52);

        ctx.font = '500 18px "SF Mono", Menlo, monospace';
        ctx.fillStyle = 'rgba(154, 168, 190, 0.72)';
        ctx.fillText(SUBTITLE, W * 0.5, baseY + 88);
      } else {
        // 16:9 Landscape: refined right-side editorial lockup
        const anchorX = W * 0.58;
        const baseY = H * 0.47 + slideY;
        ctx.textAlign = 'left';

        ctx.fillStyle = '#e63946';
        ctx.fillRect(anchorX, baseY - 56, 56, 3);

        ctx.font = '700 64px -apple-system, "SF Pro Display", "Helvetica Neue", sans-serif';
        ctx.fillStyle = '#f5f7fb';
        ctx.fillText(TITLE, anchorX, baseY);

        ctx.font = '500 22px "SF Mono", Menlo, monospace';
        ctx.fillStyle = 'rgba(202, 212, 228, 0.88)';
        ctx.fillText(META_LINE, anchorX, baseY + 54);

        ctx.font = '500 17px "SF Mono", Menlo, monospace';
        ctx.fillStyle = 'rgba(154, 168, 190, 0.70)';
        ctx.fillText(SUBTITLE, anchorX, baseY + 90);
      }
    }

    // Hairline gallery progress indicator (cleanly inside safe area)
    ctx.globalAlpha = 0.55 * filmFade;
    const barW = IS_PORTRAIT ? W - 112 : W - 128;
    const barX = IS_PORTRAIT ? 56 : 64;
    const barY = IS_PORTRAIT ? H - 108 : H - 40;
    ctx.fillStyle = 'rgba(255,255,255,0.14)';
    ctx.fillRect(barX, barY, barW, 2);
    ctx.fillStyle = 'rgba(230,57,70,0.88)';
    ctx.fillRect(barX, barY, barW * clamp(t / DURATION, 0, 1), 2);

    // Film fade-to-black curtain
    if (filmFade < 0.999) {
      ctx.globalAlpha = 1.0 - filmFade;
      ctx.fillStyle = '#090b10';
      ctx.fillRect(0, 0, W, H);
    }
    ctx.restore();
  }

  function renderFrame(fIdx) {
    const t = fIdx / FPS;
    const af = audioTimeline && audioTimeline.frames[fIdx] ? audioTimeline.frames[fIdx] : null;
    const cumPhase = af ? af.cumPhase : t * 0.32;
    dust.rotation.y = cumPhase * 0.08;

    let camAzim = 0.0;
    let camElev = 0.14;
    let camDist = FULL_DIST;
    let lookX = 0.0;
    let lookY = center.y;
    let rimBoost = 1.0;
    let shotIdx = 1;
    let shotLabel = '01 / SCULPT';
    let heroAlpha = 0.0;

    if (t < T1) {
      // SHOT 01: Macro Upper-Body & Head Sculpt Showcase
      shotIdx = 1;
      shotLabel = '01 / SCULPT';
      const u = clamp(t / T1, 0, 1);
      camAzim = -0.34 + easeInOutCubic(u) * 0.66;
      camElev = 0.14 - 0.05 * u;
      camDist = FULL_DIST * (IS_PORTRAIT ? 0.66 : 0.60) * (1.0 - 0.05 * u);
      lookY = finalBox.min.y + modelH * 0.72;
      lookX = 0.0;
      rimBoost = 1.18;
    } else if (t < T2) {
      // SHOT 02: Silky 360-Degree Full Turntable
      shotIdx = 2;
      shotLabel = '02 / FORM · 360°';
      const u = clamp((t - T1) / (T2 - T1), 0, 1);
      camAzim = easeInOutCubic(u) * Math.PI * 2.0;
      camElev = 0.15 + 0.05 * Math.sin(u * Math.PI);
      camDist = FULL_DIST * (1.02 - 0.04 * Math.sin(u * Math.PI));
      lookY = center.y - (IS_PORTRAIT ? modelH * 0.02 : 0.0);
      lookX = 0.0;
      rimBoost = 1.05;
    } else if (t < T3) {
      // SHOT 03: Low-Angle Detail & Carved Seam Close-Up
      shotIdx = 3;
      shotLabel = '03 / DETAIL';
      const u = clamp((t - T2) / (T3 - T2), 0, 1);
      camAzim = -0.50 + easeInOutCubic(u) * 0.72;
      camElev = -0.02 + 0.14 * u;
      camDist = FULL_DIST * (IS_PORTRAIT ? 0.68 : 0.66) * (1.04 - 0.08 * u);
      lookY = finalBox.min.y + modelH * 0.64;
      lookX = 0.0;
      rimBoost = 1.28;
    } else {
      // SHOT 04: Iconic 3/4 Hero Lockup + Minimal Spec Typography
      shotIdx = 4;
      shotLabel = '04 / HERO';
      const u = clamp((t - T3) / (DURATION - T3), 0, 1);
      camAzim = -0.34 + easeOutCubic(u) * 0.46;
      camElev = 0.13 + 0.04 * u;
      camDist = FULL_DIST * (IS_PORTRAIT ? 1.14 : 1.04) * (1.04 - 0.05 * easeOutCubic(u));
      if (IS_PORTRAIT) {
        lookX = 0.0;
        lookY = center.y - modelH * 0.11; // lifts statue cleanly above bottom title lockup
      } else {
        lookX = maxSpanXZ * 0.42; // shifts statue cleanly left of right-side title lockup
        lookY = center.y;
      }
      rimBoost = 1.48;
      heroAlpha = smoothstep(T3 + 0.35 * S, T3 + 1.25 * S, t);
    }

    const keyDrift = Math.sin(t * 0.35) * 0.25;
    for (const m of [figMat, baseMat]) {
      m.uniforms.uKeyAngle.value = keyDrift;
      m.uniforms.uRimBoost.value = rimBoost;
    }

    const cx = lookX + Math.sin(camAzim) * Math.cos(camElev) * camDist;
    const cy = lookY + Math.sin(camElev) * camDist;
    const cz = Math.cos(camAzim) * Math.cos(camElev) * camDist;
    camera.position.set(cx, cy, cz);
    camera.lookAt(lookX, lookY, 0);

    renderer.render(scene, camera);
    ctx.drawImage(glCanvas, 0, 0);
    drawMinimalOverlay(t, shotIdx, shotLabel, heroAlpha);
  }

  if (MODE === 'preview') {
    // 8 representative keyframes spanning all 4 shots including 180-deg back view (4x2 contact sheet)
    const sampleTimes = [0.8, 2.8, 4.3, 6.0, 7.4, 9.2, 12.6, 16.6].map((sec) => clamp(sec * S, 0, DURATION - 0.05));
    for (const sec of sampleTimes) {
      const fIdx = Math.min(TOTAL_FRAMES - 1, Math.round(sec * FPS));
      renderFrame(fIdx);
      const blob = await new Promise((res) => outCanvas.toBlob(res, 'image/png'));
      const buf = await blob.arrayBuffer();
      await fetch('/preview_frame/' + fIdx, { method: 'POST', body: buf });
    }
    await fetch('/done', { method: 'POST', body: JSON.stringify({ mode: 'preview', frames: sampleTimes.length }) });
  } else {
    for (let f = 0; f < TOTAL_FRAMES; f++) {
      renderFrame(f);
      const imgData = ctx.getImageData(0, 0, W, H);
      await fetch('/raw_frame/' + f, { method: 'POST', body: imgData.data.buffer });
    }
    await fetch('/done', { method: 'POST', body: JSON.stringify({ mode: 'full', frames: TOTAL_FRAMES }) });
  }
}

run().catch(async (err) => {
  await fetch('/error', { method: 'POST', body: String(err && err.stack ? err.stack : err) });
});
</script>
</body>
</html>`;
}

function fullEncoderArgs(width, height, stagedOutput) {
  const ffArgs = [
    '-y',
    '-f', 'rawvideo',
    '-pixel_format', 'rgba',
    '-video_size', `${width}x${height}`,
    '-framerate', String(cfg.fps),
    '-i', 'pipe:0',
  ];
  if (cfg.audio) {
    ffArgs.push('-i', cfg.audio);
  }
  ffArgs.push(
    '-c:v', 'libx264',
    '-preset', 'medium',
    '-crf', '16',
    '-profile:v', 'high',
    '-level:v', '4.2',
    '-pix_fmt', 'yuv420p',
    '-color_primaries', 'bt709',
    '-color_trc', 'bt709',
    '-colorspace', 'bt709',
  );
  if (cfg.audio) {
    ffArgs.push(
      '-c:a', 'aac',
      '-b:a', '320k',
      '-ar', '48000',
      '-af', 'loudnorm=I=-14:TP=-1.0:LRA=10',
      '-shortest',
    );
  } else {
    ffArgs.push('-an');
  }
  ffArgs.push('-movflags', '+faststart', stagedOutput);

  return ffArgs;
}

async function stopChild(child) {
  if (!child?.pid || child.exitCode !== null || child.signalCode !== null) return;
  await new Promise((resolve) => {
    const force = setTimeout(() => child.kill('SIGKILL'), 2500);
    child.once('exit', () => {
      clearTimeout(force);
      resolve();
    });
    child.kill('SIGTERM');
  });
}

async function renderOneAspect(aspectName) {
  const width = aspectName === '9x16' ? 1080 : 1920;
  const height = aspectName === '9x16' ? 1920 : 1080;
  const totalFrames = Math.round(cfg.duration * cfg.fps);
  const preview = cfg.mode === 'preview';
  const expected = preview ? 8 : totalFrames;
  const html = buildPageHtml({
    width, height, aspectName, totalFrames, fps: cfg.fps, duration: cfg.duration, mode: cfg.mode,
  });
  const basename = preview
    ? `contact_sheet_${aspectName}.png`
    : `${slug}_showcase_${aspectName}_1080p${cfg.fps}.mp4`;
  const output = path.join(cfg.outDir, basename);
  fs.mkdirSync(cfg.outDir, { recursive: true });
  // Keep interrupted jobs private and preserve the last completed output on failure.
  const stage = fs.mkdtempSync(path.join(cfg.outDir, '.showcase-'));
  const stagedOutput = path.join(stage, basename);
  const tStart = Date.now();
  let frameCount = 0;
  let profile, chrome, ffmpeg, encoded;
  let browserDone = false;
  let finish;
  const rendered = new Promise(resolve => { finish = resolve; });
  let fail;
  const failed = new Promise((_, reject) => { fail = reject; });
  const wait = task => Promise.race([task, failed]);

  const timer = setTimeout(() => {
    fail(new Error(`${aspectName} timed out after ${cfg.idleTimeoutSec}s without progress (${frameCount}/${expected} frames)`));
  }, cfg.idleTimeoutSec * 1000);
  const interrupted = signal => fail(new Error(`Interrupted by ${signal}`));
  process.on('SIGINT', interrupted);
  process.on('SIGTERM', interrupted);

  function startEncoder(args) {
    ffmpeg = spawn('ffmpeg', args, { stdio: [preview ? 'ignore' : 'pipe', 'ignore', 'pipe'] });
    ffmpeg.on('error', fail);
    ffmpeg.stdin?.on('error', fail);
    let diagnostics = '';
    ffmpeg.stderr.on('data', chunk => { diagnostics = (diagnostics + chunk).slice(-2000); });
    encoded = new Promise(resolve => {
      ffmpeg.once('close', (code, signal) => {
        if (!browserDone || code !== 0) {
          fail(new Error(`FFmpeg exited ${signal ?? code} after ${frameCount}/${expected} frames\n${diagnostics}`));
        } else {
          resolve();
        }
      });
    });
  }

  async function handle(req, res) {
    const urlPath = decodeURIComponent(req.url.split('?')[0]);
    const serve = (filename, type) => {
      res.writeHead(200, { 'Content-Type': type });
      fs.createReadStream(filename).on('error', fail).pipe(res);
    };
    if (req.method === 'GET') {
      if (urlPath === '/' || urlPath === '/index.html') {
        res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' });
        res.end(html);
        return;
      }
      if (urlPath.startsWith('/three/')) {
        const fp = path.join(THREE_ROOT, urlPath.slice('/three/'.length));
        if (!fp.startsWith(THREE_ROOT + path.sep) || !fs.existsSync(fp)) {
          throw new Error('Missing Three.js resource ' + urlPath);
        }
        return serve(fp, MIME[path.extname(fp).toLowerCase()] || 'application/octet-stream');
      }
      if (urlPath === '/assets/figure.glb') return serve(cfg.figure, 'model/gltf-binary');
      if (urlPath === '/assets/base.glb' && cfg.base) return serve(cfg.base, 'model/gltf-binary');
      if (urlPath === '/assets/audio_timeline.json' && cfg.audioTimeline) {
        return serve(cfg.audioTimeline, 'application/json; charset=utf-8');
      }
    }
    if (req.method !== 'POST' || browserDone) {
      res.writeHead(404); res.end();
      return;
    }

    const chunks = [];
    let bytes = 0;
    for await (const chunk of req) {
      bytes += chunk.length;
      if (bytes > width * height * 5) throw new Error('Oversized frame');
      chunks.push(chunk);
    }
    const data = Buffer.concat(chunks);
    if (urlPath === '/error') throw new Error(`Browser error (${aspectName}):\n${data}`);
    if (urlPath === '/done') {
      const result = JSON.parse(data.toString());
      if (result.mode !== cfg.mode || result.frames !== expected || frameCount !== expected) {
        throw new Error(`Incomplete render (${frameCount}/${expected} frames)`);
      }
      browserDone = true;
      finish(result);
    } else if (preview && /^\/preview_frame\/\d+$/.test(urlPath) && frameCount < expected) {
      const idx = Number(urlPath.split('/').pop());
      if (idx >= totalFrames || !data.length) throw new Error('Invalid preview frame');
      // A short clip can select the same sample frame twice. Keep all eight tiles.
      fs.writeFileSync(path.join(stage, `f_${frameCount}_${idx}.png`), data);
      console.log(`[preview:${aspectName}] Saved keyframe ${++frameCount}/8`);
    } else if (!preview && urlPath === '/raw_frame/' + frameCount && frameCount < expected) {
      if (bytes !== width * height * 4) throw new Error(`Invalid RGBA frame ${frameCount} (${bytes} bytes)`);
      await new Promise((resolve, reject) => {
        ffmpeg.stdin.write(data, error => error ? reject(error) : resolve());
      });
      frameCount++;
      if (frameCount % 60 === 0 || frameCount === totalFrames) {
        const elapsed = (Date.now() - tStart) / 1000;
        const rate = frameCount / Math.max(elapsed, 0.001);
        const eta = (totalFrames - frameCount) / Math.max(rate, 0.001);
        console.log(`[render:${aspectName}] ${frameCount}/${totalFrames} (${(frameCount / totalFrames * 100).toFixed(1)}%) | ${rate.toFixed(1)} fps | ETA ${eta.toFixed(0)}s`);
      }
    } else {
      throw new Error(`Unexpected frame ${urlPath}, received ${frameCount}/${expected}`);
    }
    timer.refresh();
    res.end('ok');
  }

  const server = http.createServer((req, res) => {
    handle(req, res).catch(error => {
      res.destroy();
      fail(error);
    });
  });
  server.on('error', fail);
  try {
    profile = fs.mkdtempSync(path.join(os.tmpdir(), 'ctp-showcase-'));
    await wait(new Promise(resolve => server.listen(0, '127.0.0.1', resolve)));
    if (!preview) startEncoder(fullEncoderArgs(width, height, stagedOutput));
    const url = `http://127.0.0.1:${server.address().port}/`;
    console.log(`[render:${aspectName}] Launching Headless Chrome Metal GPU (${cfg.mode}) -> ${url}`);
    chrome = spawn(cfg.chrome, [
      `--user-data-dir=${profile}`,
      '--headless=new',
      '--no-first-run',
      '--no-default-browser-check',
      '--disable-background-timer-throttling',
      '--disable-renderer-backgrounding',
      '--use-gl=angle',
      '--use-angle=metal',
      '--enable-webgl',
      '--ignore-gpu-blocklist',
      `--window-size=${width},${height}`,
      url,
    ], { stdio: ['ignore', 'ignore', 'pipe'] });
    chrome.on('error', fail);
    let diagnostics = '';
    chrome.stderr.on('data', chunk => {
      const s = chunk.toString();
      diagnostics = (diagnostics + s).slice(-2000);
      if (/Shader|ERROR:gl|Uncaught/.test(s)) process.stderr.write(`[Chrome:${aspectName}] ` + s);
    });
    chrome.once('exit', (code, signal) => {
      if (!browserDone) {
        fail(new Error(`Chrome exited ${signal ?? code} before /done (${frameCount}/${expected} frames)\n${diagnostics}`));
      }
    });

    await wait(rendered);
    if (preview) {
      const scaleFilter = aspectName === '9x16'
        ? 'scale=360:640,tile=4x2:padding=8:margin=8:color=#0B0E14'
        : 'scale=640:360,tile=4x2:padding=8:margin=8:color=#0B0E14';
      startEncoder([
        '-y', '-pattern_type', 'glob', '-i', path.join(stage, 'f_*.png'),
        '-vf', scaleFilter, stagedOutput,
      ]);
    } else {
      ffmpeg.stdin.end();
    }
    await wait(encoded);
    const size = fs.statSync(stagedOutput).size;
    if (!size) throw new Error('Empty FFmpeg output');
    fs.renameSync(stagedOutput, output);
    const elapsed = ((Date.now() - tStart) / 1000).toFixed(2);
    console.log(`[${cfg.mode}:${aspectName}] Done in ${elapsed}s -> ${output} (${(size / 1e6).toFixed(2)} MB)`);
  } finally {
    clearTimeout(timer);
    server.close();
    server.closeAllConnections?.();
    ffmpeg?.stdin?.destroy();
    await Promise.all([stopChild(chrome), stopChild(ffmpeg)]);
    process.off('SIGINT', interrupted);
    process.off('SIGTERM', interrupted);
    for (const dir of [profile, stage]) {
      if (dir) fs.rmSync(dir, { recursive: true, force: true, maxRetries: 4, retryDelay: 150 });
    }
  }
}

try {
  for (const asp of aspects) await renderOneAspect(asp);
} catch (error) {
  console.error('ERROR:', error.message);
  process.exitCode = 1;
}
