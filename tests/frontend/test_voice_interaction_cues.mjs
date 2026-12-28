/* Human voice interaction UX cues: delayed TURN_THINKING feedback, live turn-taking labels
 * (Écoute / Compréhension / SELIA parle / Interrompu), and immediate barge-in playback stop. */
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';

const ROOT = path.resolve(import.meta.dirname, '..', '..');
const tick = () => new Promise(r => setTimeout(r, 5));

function buildPage() {
  const els = {};
  const w = { sent: [], players: [], socket: null, states: [], labels: [] };
  const element = () => {
    const on = {};
    const node = {
      on, children: [], value: '', textContent: '', className: '', style: {}, dataset: {}, disabled: false,
      parentNode: null,
      classList: { toggle() {}, add() {}, remove() {} },
      setAttribute() {},
      appendChild(child) { child.parentNode = node; node.children.push(child); return child; },
      removeChild(child) { node.children = node.children.filter(c => c !== child); child.parentNode = null; },
      remove() { if (node.parentNode) { node.parentNode.removeChild(node); } },
      addEventListener: (e, f) => { on[e] = f; },
    };
    return node;
  };
  class Audio {
    constructor() { this.on = {}; this.paused = false; w.players.push(this); }
    addEventListener(e, f) { this.on[e] = f; }
    play() { return Promise.resolve(); }
    pause() { this.paused = true; }
    fire(e) { (this.on[e] || this['on' + e])?.({}); }
  }
  class WebSocket {
    static OPEN = 1;
    constructor() { this.on = {}; this.readyState = 1; w.socket = this; setTimeout(() => this.on.open(), 0); }
    addEventListener(e, f) { this.on[e] = f; }
    send(d) { w.sent.push(JSON.parse(d).type); }
    close() {}
  }
  const $ = id => (els[id] ??= element());
  const ctx = {
    console, setTimeout, Uint8Array, atob, Blob, Promise, JSON, Audio, WebSocket, navigator: {},
    URL: { createObjectURL: () => 'blob:x', revokeObjectURL() {} },
    location: { protocol: 'https:', host: 'x' },
    document: { getElementById: $, createElement: element, addEventListener() {}, querySelector: () => null, querySelectorAll: () => [] },
    addEventListener() {},
  };
  ctx.window = ctx;
  ctx.SeliaSphere = {
    mount: () => ({
      set: (s, label) => { w.states.push(s); w.labels.push(label || ''); },
      setLevelSource() {},
      destroy() {},
    }),
  };
  ctx.SalesViews = { getJson: async () => ({ ok: true, data: { session_id: 's1', session_token: 't' } }), errorText: () => '' };
  ctx.SalesApi = { fetch: async () => ({ ok: true }) };
  vm.runInNewContext(fs.readFileSync(path.join(ROOT, 'src/frontend/js/pages/voice_agent.js'), 'utf8'), ctx);
  $('micBtn').on.click();
  return tick().then(() => Object.assign(w, { $, receive: m => w.socket.on.message({ data: JSON.stringify(m) }) }));
}

test('web voice console: TURN_THINKING shows ephemeral cue and clears cleanly on TURN_COMPLETED', async () => {
  const w = await buildPage();
  w.receive({ type: 'VAD_SPEECH_START' });
  assert.equal(w.$('sessionStatus').textContent, 'Écoute');
  w.receive({ type: 'VAD_SPEECH_STOP' });
  assert.equal(w.$('sessionStatus').textContent, 'Compréhension');

  w.receive({ type: 'TURN_THINKING', phase: 'THINKING', cue_text: 'Un instant, je vérifie cela pour vous.' });
  assert.equal(w.states.at(-1), 'thinking');
  assert.equal(w.labels.at(-1), 'Un instant, je vérifie cela pour vous.');
  assert.equal(w.$('conversationFeed').children.length, 1);

  w.receive({ type: 'TURN_COMPLETED', user_transcript: 'Bonjour', agent_response: 'Bonjour !', audio_base64: 'UklGRg==' });
  // Ephemeral hint removed, replaced cleanly by user + agent messages
  const classes = w.$('conversationFeed').children.map(c => c.className);
  assert.deepEqual(classes, ['user', 'agent']);

  w.players[0].fire('playing');
  assert.equal(w.$('sessionStatus').textContent, 'SELIA parle');
  assert.equal(w.labels.at(-1), 'SELIA parle');
});

test('web voice console: manual bargeInBtn stops playback immediately and sends BARGE_IN', async () => {
  const w = await buildPage();
  w.receive({ type: 'TURN_COMPLETED', agent_response: 'Réponse longue', audio_base64: 'UklGRg==' });
  w.players[0].fire('playing');
  w.$('bargeInBtn').on.click();
  assert.equal(w.players[0].paused, true);
  assert.ok(w.sent.includes('BARGE_IN'));
  w.receive({ type: 'BARGE_IN_CONFIRMED' });
  assert.equal(w.$('sessionStatus').textContent, 'Interrompu');
  assert.equal(w.states.at(-1), 'interrupted');
});
