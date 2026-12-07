#!/usr/bin/env node
/**
 * Minimal Luxury Museum Atmosphere Audio Synthesizer (48kHz 16-bit Stereo WAV)
 * + 30fps synchronized audio_timeline.json with pre-integrated smooth cumPhase.
 *
 * Usage:
 *   node scripts/synth_showcase_audio.mjs --out video/audio/ --duration 18
 */

import fs from 'node:fs';
import path from 'node:path';

function parseArgs(argv) {
  const out = { outDir: 'video/audio', duration: 18, fps: 30 };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === '--out' || a === '--out-dir') out.outDir = argv[++i];
    else if (a === '--duration') out.duration = parseFloat(argv[++i]);
    else if (a === '--fps') out.fps = parseInt(argv[++i], 10);
  }
  return out;
}

function clamp(v, lo, hi) {
  return Math.max(lo, Math.min(hi, v));
}

function smoothstep(e0, e1, x) {
  const t = clamp((x - e0) / (e1 - e0), 0, 1);
  return t * t * (3 - 2 * t);
}

function writeWavStereo16(filePath, left, right, sampleRate) {
  const n = left.length;
  const dataBytes = n * 4;
  const buf = Buffer.alloc(44 + dataBytes);
  buf.write('RIFF', 0);
  buf.writeUInt32LE(36 + dataBytes, 4);
  buf.write('WAVE', 8);
  buf.write('fmt ', 12);
  buf.writeUInt32LE(16, 16);
  buf.writeUInt16LE(1, 20); // PCM
  buf.writeUInt16LE(2, 22); // Stereo
  buf.writeUInt32LE(sampleRate, 24);
  buf.writeUInt32LE(sampleRate * 4, 28);
  buf.writeUInt16LE(4, 32);
  buf.writeUInt16LE(16, 34);
  buf.write('data', 36);
  buf.writeUInt32LE(dataBytes, 40);

  let off = 44;
  for (let i = 0; i < n; i++) {
    const l = clamp(left[i], -0.98, 0.98);
    const r = clamp(right[i], -0.98, 0.98);
    buf.writeInt16LE(Math.round(l * 32767), off);
    buf.writeInt16LE(Math.round(r * 32767), off + 2);
    off += 4;
  }
  fs.writeFileSync(filePath, buf);
}

const cfg = parseArgs(process.argv.slice(2));
const SR = 48000;
const DUR = cfg.duration;
const FPS = cfg.fps;
const N = Math.round(SR * DUR);

const left = new Float32Array(N);
const right = new Float32Array(N);

// Shot cut cues (proportional if duration != 18)
const scaleT = DUR / 18.0;
const cues = [0.15 * scaleT, 3.8 * scaleT, 11.0 * scaleT, 14.4 * scaleT];
// D minor 9 museum chord frequencies (Hz)
const chord = [73.42, 110.0, 146.83, 174.61, 220.0, 329.63]; // D2, A2, D3, F3, A3, E4
const pluckFreqs = [440.0, 523.25, 587.33, 659.25]; // A4, C5, D5, E5

let seed = 133791;
const rand = () => {
  seed = (seed * 1664525 + 1013904223) >>> 0;
  return (seed / 0xffffffff) * 2 - 1;
};

let lpL = 0;
let lpR = 0;

for (let i = 0; i < N; i++) {
  const t = i / SR;
  const masterEnv = smoothstep(0.0, 0.55, t) * (1.0 - smoothstep(DUR - 1.35, DUR, t));

  // 1. Deep warm architectural sub-bass & fifth foundation
  const subBreath = 0.82 + 0.18 * Math.sin(2 * Math.PI * 0.18 * t);
  const sub = Math.sin(2 * Math.PI * 73.42 * t) * 0.24 * subBreath
            + Math.sin(2 * Math.PI * 36.71 * t) * 0.14 * subBreath;

  // 2. Velvety stereo detuned museum pad
  let padL = 0;
  let padR = 0;
  const shimmer = 0.65 + 0.35 * smoothstep(3.8 * scaleT, 14.4 * scaleT, t);
  for (let k = 0; k < chord.length; k++) {
    const f = chord[k];
    const detune = (k % 2 === 0 ? 1 : -1) * (0.28 + k * 0.08);
    const amp = (k < 2 ? 0.11 : 0.055) * shimmer;
    const swell = 0.72 + 0.28 * Math.sin(2 * Math.PI * (0.11 + k * 0.03) * t + k * 1.1);
    padL += Math.sin(2 * Math.PI * (f + detune) * t + k * 0.7) * amp * swell;
    padR += Math.sin(2 * Math.PI * (f - detune) * t + k * 1.3) * amp * swell;
  }

  // 3. Soft tactile glassy bell resonance on shot transitions
  let bellL = 0;
  let bellR = 0;
  for (let c = 0; c < cues.length; c++) {
    const dt = t - cues[c];
    if (dt >= 0 && dt < 2.8) {
      const env = Math.exp(-dt * 2.4) * smoothstep(0.0, 0.012, dt);
      const pf = pluckFreqs[c % pluckFreqs.length];
      const tone = (Math.sin(2 * Math.PI * pf * dt) * 0.65 + Math.sin(2 * Math.PI * pf * 2.0 * dt) * 0.25 * Math.exp(-dt * 4.0)) * env * 0.14;
      const pan = c % 2 === 0 ? 0.65 : 0.35;
      bellL += tone * pan;
      bellR += tone * (1.0 - pan);
      // Warm soft sub-boom on the hero reveal cut
      if (c === 3 && dt < 1.6) {
        const boom = Math.sin(2 * Math.PI * (52.0 - 16.0 * dt) * dt) * Math.exp(-dt * 3.1) * 0.22;
        bellL += boom;
        bellR += boom;
      }
    }
  }

  // 4. Very subtle filtered gallery room air
  const air = rand() * 0.008;
  lpL = lpL * 0.94 + air * 0.06;
  lpR = lpR * 0.94 + rand() * 0.008 * 0.06;

  // Soft analog saturation
  const sL = Math.tanh((sub + padL + bellL + lpL) * masterEnv * 1.15) * 0.85;
  const sR = Math.tanh((sub + padR + bellR + lpR) * masterEnv * 1.15) * 0.85;
  left[i] = sL;
  right[i] = sR;
}

fs.mkdirSync(cfg.outDir, { recursive: true });
const wavPath = path.join(cfg.outDir, 'soundtrack.wav');
writeWavStereo16(wavPath, left, right, SR);

// Compute 30fps audio_timeline.json with strictly monotonic pre-integrated cumPhase
const totalFrames = Math.round(DUR * FPS);
const frames = [];
let cumPhase = 0;
const dtFrame = 1.0 / FPS;

for (let f = 0; f < totalFrames; f++) {
  const t0 = f / FPS;
  const i0 = Math.min(N - 1, Math.floor(t0 * SR));
  const i1 = Math.min(N, Math.floor((t0 + dtFrame) * SR));
  let sumSq = 0;
  for (let i = i0; i < i1; i++) {
    const m = 0.5 * (left[i] + right[i]);
    sumSq += m * m;
  }
  const rms = Math.sqrt(sumSq / Math.max(1, i1 - i0));
  const energy = clamp(rms * 2.8, 0, 1);

  // Smooth cue pulse envelope
  let pulse = 0;
  for (const c of cues) {
    const d = t0 - c;
    if (d >= 0 && d < 1.2) {
      pulse = Math.max(pulse, Math.exp(-d * 3.2));
    }
  }
  cumPhase += (0.28 + 0.35 * energy) * dtFrame;
  frames.push({
    frame: f,
    t: Number(t0.toFixed(4)),
    energy: Number(energy.toFixed(4)),
    pulse: Number(pulse.toFixed(4)),
    cumPhase: Number(cumPhase.toFixed(5)),
  });
}

const timelinePath = path.join(cfg.outDir, 'audio_timeline.json');
fs.writeFileSync(
  timelinePath,
  JSON.stringify({ fps: FPS, duration: DUR, totalFrames, sampleRate: SR, frames }, null, 2),
);

console.log(`[audio] Synthesized ${DUR}s 48kHz stereo gallery soundtrack -> ${wavPath}`);
console.log(`[audio] Saved ${totalFrames}-frame timeline -> ${timelinePath}`);
