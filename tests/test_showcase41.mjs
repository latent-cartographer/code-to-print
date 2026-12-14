// Run with node --test tests/test_showcase41.mjs on a host allowing loopback.
// Uses disposable browser/encoder doubles only. No GL context, model or video.
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';

const renderer = fileURLToPath(new URL('../scripts/render_model_showcase.mjs', import.meta.url));
const fakeChrome = String.raw`#!/usr/bin/env node
const fs = require('node:fs');
const arg = process.argv.find(x => x.startsWith('--user-data-dir='));
const profile = arg.split('=')[1];
fs.writeFileSync(profile + '/dummy', '');
fs.appendFileSync(process.env.TMPDIR + '/profiles', profile + '\n');
const url = process.argv.at(-1);
async function send(endpoint, body) {
  return fetch(url + endpoint, {method: 'POST', body});
}
(async () => {
  const mode = process.env.SCENARIO;
  if (mode === 'exit') process.exit(0);
  if (mode === 'hang' || mode === 'encoder-failure') return setTimeout(() => {}, 10000);
  if (mode === 'invalid') return send('done', '{"mode":"preview","frames":8}');
  for (let i = 0; i < 8; i++) await send('preview_frame/0', 'dummy');
  await send('done', '{"mode":"preview","frames":8}');
})();
`;
const fakeEncoder = String.raw`#!/usr/bin/env node
const fs = require('node:fs');
if (process.env.SCENARIO === 'encoder-failure') process.exit(4);
const output = process.argv.at(-1);
const dir = require('node:path').dirname(output);
if (fs.readdirSync(dir).filter(name => name.startsWith('f_')).length !== 8) process.exit(5);
fs.writeFileSync(output, 'done');
`;

function run(t, scenario) {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'ctp-render-test-'));
  t.after(() => fs.rmSync(tmp, {recursive: true, force: true}));
  const chrome = path.join(tmp, 'fake-browser');
  const figure = path.join(tmp, 'dummy.glb');
  const preview = path.join(tmp, 'contact_sheet_16x9.png');
  fs.writeFileSync(preview, 'previous');
  fs.writeFileSync(figure, '');
  fs.writeFileSync(chrome, fakeChrome, {mode: 0o700});
  fs.writeFileSync(path.join(tmp, 'ffmpeg'), fakeEncoder, {mode: 0o700});
  const job = spawnSync(process.execPath, [
    renderer, '--figure', figure, '--out-dir', tmp, '--chrome', chrome,
    '--idle-timeout-sec', scenario === 'hang' ? '1' : '4',
    scenario === 'encoder-failure' ? '--full' : '--preview',
  ], {
    encoding: 'utf8', timeout: 8000,
    env: {...process.env, TMPDIR: tmp, SCENARIO: scenario, PATH: tmp + path.delimiter + process.env.PATH},
  });
  assert.ifError(job.error);
  assert.deepEqual(fs.readdirSync(tmp).filter(f => /^(ctp-showcase-|\.showcase-)/.test(f)), []);
  assert.equal(fs.readFileSync(preview, 'utf8'), scenario === 'success' ? 'done' : 'previous');
  return {tmp, ...job};
}

for (const [scenario, reason] of [
  ['exit', /Chrome exited 0 before \/done/],
  ['invalid', /Incomplete render/],
  ['hang', /timed out/],
  ['encoder-failure', /FFmpeg exited 4/],
]) {
  test('showcase cleans up on ' + scenario, t => {
    const job = run(t, scenario);
    assert.equal(job.status, 1);
    assert.match(job.stderr, reason);
  });
}

test('showcase isolates the two browser profiles and retains duplicate sample times', t => {
  const job = run(t, 'success');
  assert.equal(job.status, 0, job.stderr);
  const profiles = fs.readFileSync(path.join(job.tmp, 'profiles'), 'utf8').trim().split('\n');
  assert.equal(new Set(profiles).size, 2);
  for (const profile of profiles) assert.equal(fs.existsSync(profile), false);
  assert.equal(fs.readFileSync(path.join(job.tmp, 'contact_sheet_9x16.png'), 'utf8'), 'done');
});
