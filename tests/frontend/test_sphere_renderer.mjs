/** Organic sphere renderer: draws only the state it is given, stops the loop when calm, pauses when hidden,
 *  has no simulated audio, and releases everything on destroy(). Runs the real file against a fake canvas. */
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';

const ROOT = path.resolve(import.meta.dirname, '..', '..');
const SRC = fs.readFileSync(path.join(ROOT, 'src', 'frontend', 'js', 'sphere_renderer.js'), 'utf8');

function env({ reduce = false, webgl = false } = {}) {
  const frames = []; let now = 0; let nextId = 1;
  const listeners = {};
  const target = () => { const ls = []; return { ls, addEventListener: (e, f) => ls.push([e, f]), removeEventListener: (e, f) => { const i = ls.findIndex(x => x[0] === e && x[1] === f); if (i >= 0) ls.splice(i, 1); } }; };
  const doc = Object.assign(target(), { hidden: false });
  const mq = Object.assign(target(), { matches: reduce });
  const draws = { n: 0 };
  const ctx2d = { clearRect() { draws.n++; }, createRadialGradient: () => ({ addColorStop() {} }), fillRect() {}, beginPath() {}, arc() {}, fill() {}, set fillStyle(v) {} };
  const host = { attrs: {}, setAttribute(k, v) { this.attrs[k] = v; } };
  const win = Object.assign(target(), {
    devicePixelRatio: 1,
    matchMedia: () => mq,
    requestAnimationFrame: (fn) => { const id = nextId++; frames.push([id, fn]); return id; },
    cancelAnimationFrame: (id) => { const i = frames.findIndex(f => f[0] === id); if (i >= 0) frames.splice(i, 1); },
    console: { warn() {} }
  });
  const canvas = Object.assign(target(), {
    clientWidth: 200, clientHeight: 200, width: 0, height: 0, parentNode: host,
    ownerDocument: Object.assign(doc, { defaultView: win }),
    getContext: (kind) => (kind === '2d' ? ctx2d : (webgl ? null : null))
  });
  const sandbox = { window: win };
  vm.runInNewContext(SRC, sandbox);
  const R = win.SeliaSphereRenderer;
  const pump = (n) => { for (let i = 0; i < n && frames.length; i++) { const [, fn] = frames.shift(); now += 16.7; fn(now); } };
  return { R, canvas, win, doc, mq, frames, pump, draws, host, listeners };
}

test('covers the eleven states and marks only the five working states as animated', () => {
  const { R } = env();
  assert.deepEqual([...R.STATES], ['offline', 'connecting', 'idle', 'listening', 'transcribing', 'thinking', 'executing', 'speaking', 'interrupted', 'handoff', 'error']);
  assert.deepEqual([...R.ACTIVE], ['listening', 'transcribing', 'thinking', 'executing', 'speaking']);
});

test('falls back to Canvas 2D without WebGL and reports it', () => {
  const { R, canvas, host } = env();
  const s = R.create(canvas, { state: 'idle' });
  assert.equal(s.stats().renderer, 'canvas2d');
  assert.equal(host.attrs['data-renderer'], 'canvas2d');
});

test('idle settles to one static frame and stops the loop (no GPU work while idle)', () => {
  const { R, canvas, frames, pump, draws } = env();
  const s = R.create(canvas, { state: 'idle' });
  pump(5);
  assert.equal(frames.length, 0, 'loop stopped once settled');
  assert.equal(s.isRunning(), false);
  assert.ok(draws.n >= 1, 'at least one frame drawn');
});

test('an active state keeps animating until a calm state settles it again', () => {
  const { R, canvas, frames, pump } = env();
  const s = R.create(canvas, { state: 'idle' });
  pump(5);
  s.set('thinking');
  pump(30);
  assert.equal(frames.length, 1, 'thinking keeps one frame scheduled');
  s.set('idle');
  pump(600);
  assert.equal(frames.length, 0, 'back to idle: loop stops after easing');
});

test('hidden tab stops the loop; visible again resumes it', () => {
  const { R, canvas, doc, frames, pump } = env();
  const s = R.create(canvas, { state: 'speaking' });
  pump(3);
  doc.hidden = true; doc.ls.filter(l => l[0] === 'visibilitychange').forEach(l => l[1]());
  assert.equal(frames.length, 0);
  doc.hidden = false; doc.ls.filter(l => l[0] === 'visibilitychange').forEach(l => l[1]());
  assert.equal(frames.length, 1);
  assert.equal(s.state, 'speaking');
});

test('reduced motion draws one frame per change and never loops', () => {
  const { R, canvas, frames, pump } = env({ reduce: true });
  const s = R.create(canvas, { state: 'idle' });
  pump(2);
  s.set('speaking');
  pump(2);
  assert.equal(frames.length, 0);
});

test('audio reactivity only comes from an explicit level source, reported per drawn frame', () => {
  const { R, canvas, pump } = env();
  const seen = [];
  const s = R.create(canvas, { state: 'listening', onLevel: (v) => seen.push(v) });
  assert.equal(typeof s.useSimulatedLevel, 'undefined', 'no simulated level in production');
  assert.doesNotMatch(SRC, /useSimulatedLevel|Math\.sin\(s \* 9\.3\)|setTimeout|setInterval/);
  pump(3); assert.equal(seen.length, 0, 'no level callback without a source');
  s.setLevelSource(() => 0.8);
  pump(20);
  assert.ok(seen.length > 0 && seen[seen.length - 1] > 0.5);
  s.setLevelSource(null);
  assert.equal(seen[seen.length - 1], 0, 'detaching resets the meter');
});

test('destroy cancels the frame and removes every listener; pagehide destroys too', () => {
  const { R, canvas, win, doc, frames } = env();
  const s = R.create(canvas, { state: 'thinking' });
  assert.ok(frames.length === 1 && doc.ls.length > 0);
  win.ls.filter(l => l[0] === 'pagehide').forEach(l => l[1]());
  assert.equal(frames.length, 0);
  assert.equal(doc.ls.length, 0);
  assert.equal(s.stats().destroyed, true);
  assert.throws(() => s.set('dancing'), /Unknown sphere state/);
});
