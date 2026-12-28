/** Truthful AI sphere: state only changes through set(), never by itself; reduced motion disables GSAP accents. */
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fakeDocument, fakeGsap, timerSpy, FakeElement } from './_fake_dom.mjs';

const ROOT = path.resolve(import.meta.dirname, '..', '..');
const SRC = fs.readFileSync(path.join(ROOT, 'src', 'frontend', 'js', 'ai_sphere.js'), 'utf8');

function load({ gsap } = {}) {
  const timers = timerSpy();
  const win = { gsap, ...timers };
  vm.runInNewContext(SRC, { window: win, ...timers });
  return { Sphere: win.SeliaSphere, timers };
}

test('exposes the nine voice states plus the two session-lifecycle states, with French labels', () => {
  const { Sphere } = load();
  assert.deepEqual([...Sphere.STATES], ['offline', 'connecting', 'idle', 'listening', 'transcribing', 'thinking', 'executing', 'speaking', 'interrupted', 'handoff', 'error']);
  Sphere.STATES.forEach(s => assert.ok(Sphere.LABELS[s], 'label for ' + s));
});

test('machine starts offline and only changes through set()', () => {
  const { Sphere, timers } = load();
  const m = Sphere.createMachine();
  assert.equal(m.state, 'offline');
  const seen = [];
  m.onChange((s, prev) => seen.push(prev + '->' + s));
  assert.equal(m.set('connecting'), true);
  assert.equal(m.set('connecting'), false, 'same state is a no-op');
  m.set('listening', 'Le client parle…');
  assert.equal(m.label(), 'Le client parle…');
  m.set('thinking'); m.set('speaking'); m.set('listening');
  assert.deepEqual(seen, ['offline->connecting', 'connecting->listening', 'listening->thinking', 'thinking->speaking', 'speaking->listening']);
  assert.deepEqual(timers.used, [], 'the sphere never schedules its own transitions');
});

test('unknown states are rejected and leave the state unchanged', () => {
  const { Sphere } = load();
  const m = Sphere.createMachine('idle');
  assert.throws(() => m.set('dancing'), /Unknown sphere state/);
  assert.equal(m.state, 'idle');
});

test('mount renders a decorative orb and a polite status label', () => {
  const doc = fakeDocument();
  const host = new FakeElement('div', doc);
  const { Sphere } = load({ gsap: null });
  const s = Sphere.mount(host, { initial: 'offline', gsap: null });
  const orb = host.children[0], label = host.children[1];
  assert.equal(orb.getAttribute('aria-hidden'), 'true');
  assert.equal(label.getAttribute('role'), 'status');
  assert.equal(label.getAttribute('aria-live'), 'polite');
  assert.equal(host.getAttribute('data-state'), 'offline');
  assert.equal(label.textContent, 'Hors ligne');
  s.set('error', 'Flux vocal fermé');
  assert.equal(host.getAttribute('data-state'), 'error');
  assert.equal(label.textContent, 'Flux vocal fermé');
});

test('state-change accent runs with full motion and is skipped under prefers-reduced-motion', () => {
  for (const reduce of [false, true]) {
    const gsap = fakeGsap({ reduce });
    const host = new FakeElement('div', fakeDocument());
    const { Sphere } = load({ gsap });
    const s = Sphere.mount(host, { initial: 'idle', gsap });
    assert.deepEqual(Object.values(gsap.media[0].added[0]), ['(prefers-reduced-motion: no-preference)', '(prefers-reduced-motion: reduce)']);
    s.set('thinking');
    assert.equal(gsap.calls.length, reduce ? 0 : 1, 'reduce=' + reduce);
    s.destroy();
    assert.equal(gsap.media[0].reverted, true);
  }
});

test('voice pages drive the sphere only from real events', () => {
  const agent = fs.readFileSync(path.join(ROOT, 'src', 'frontend', 'js', 'pages', 'voice_agent.js'), 'utf8');
  const copilot = fs.readFileSync(path.join(ROOT, 'src', 'frontend', 'js', 'pages', 'voice_copilot.js'), 'utf8');
  for (const src of [agent, copilot]) {
    assert.doesNotMatch(src, /setInterval|requestAnimationFrame/, 'no self-driven sphere activity');
  }
  // Every sphere.set in the agent console sits next to a genuine transport or playback event.
  ["case 'VAD_SPEECH_START'", "case 'VAD_SPEECH_STOP'", "case 'TURN_COMPLETED'", "addEventListener('playing'", "addEventListener('ended'",
    "addEventListener('close'", "addEventListener('error'", "case 'BARGE_IN_CONFIRMED'"].forEach(ev => assert.ok(agent.includes(ev), ev));
  assert.match(copilot, /sphere\.set\('thinking'\);\s*const res = await V\.getJson\('\/api\/v1\/voice\/copilot\/command'/);
  // transcribing follows server VAD end-of-turn; executing wraps only the MFA-confirmed action request.
  assert.match(agent, /case 'VAD_SPEECH_STOP':[\s\S]{0,120}sphere\.set\('transcribing'\)/);
  assert.match(copilot, /sphere\.set\('executing'\);\s*const res = await V\.getJson\('\/api\/v1\/voice\/copilot\/confirm-action'/);
  for (const src of [agent, copilot]) assert.doesNotMatch(src, /useSimulatedLevel|setTimeout|runTurn|stopScript/, 'no simulated activity in production voice pages');
  // the level source is the real analyser on the granted microphone stream
  assert.match(agent, /createAnalyser\(\)[\s\S]*sphere\.setLevelSource\(function/);
});
