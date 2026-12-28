/* C16: the web page and the app shell tell the server when a reply is really playing, and stop it when the
 * caller's voice interrupts it. The real scripts run against small DOM, socket and audio doubles. */
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';

const ROOT = path.resolve(import.meta.dirname, '..', '..');
const tick = () => new Promise(r => setTimeout(r, 5));

function world() {
  const els = {}, w = { sent: [], players: [], socket: null, states: [] };
  const element = () => {
    const on = {};
    return { on, children: [], value: '', textContent: '', className: '', style: {}, dataset: {}, disabled: false,
      classList: { toggle() {}, add() {}, remove() {} }, setAttribute() {}, appendChild() {},
      addEventListener: (e, f) => { on[e] = f; } };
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
  const ctx = { console, setTimeout, Uint8Array, atob, Blob, Promise, JSON, Audio, WebSocket, navigator: {},
    URL: { createObjectURL: () => 'blob:x', revokeObjectURL() {} }, location: { protocol: 'https:', host: 'x' },
    document: { getElementById: $, createElement: element, addEventListener() {}, querySelector: () => null, querySelectorAll: () => [] },
    addEventListener() {} };
  ctx.window = ctx;
  return Object.assign(w, { $, ctx });
}

async function webPage() {
  const w = world();
  w.ctx.SeliaSphere = { mount: () => ({ set: s => w.states.push(s), setLevelSource() {}, destroy() {} }) };
  w.ctx.SalesViews = { getJson: async () => ({ ok: true, data: { session_id: 's1', session_token: 't' } }), errorText: () => '' };
  w.ctx.SalesApi = { fetch: async () => ({ ok: true }) };
  vm.runInNewContext(fs.readFileSync(path.join(ROOT, 'src/frontend/js/pages/voice_agent.js'), 'utf8'), w.ctx);
  w.$('micBtn').on.click();
  await tick();
  w.receive = m => w.socket.on.message({ data: JSON.stringify(m) });
  return w;
}

async function appShell() {
  const w = world();
  w.ctx.SalesApi = { user: () => null, isAuthenticated: () => true, restoreSession: async () => null, fetch: async () => ({ ok: true, json: async () => ({ session_id: 's1', session_token: 't' }) }) };
  w.ctx.SeliaNative = { detectPlatform: () => 'web', secureStorage: { isAvailable: () => false }, getBackendOrigin: () => '', configure() {}, isNative: () => false,
    requestMicrophone: () => Promise.reject(new Error('none')), releaseMediaStream() {},
    createReconnectingVoiceSocket: (_p, h) => { w.handlers = h; return { send: d => w.sent.push(JSON.parse(d).type), isClosed: () => false, close() {} }; } };
  vm.runInNewContext(fs.readFileSync(path.join(ROOT, 'apps/mobile/www/shell.js'), 'utf8'), w.ctx);
  w.$('btnStartVoice').on.click();
  await tick();
  w.receive = m => w.handlers.onMessage({ data: JSON.stringify(m) });
  return w;
}

const reply = { type: 'TURN_COMPLETED', agent_response: 'Bonjour', audio_base64: 'UklGRg==' };

for (const [name, open] of [['web page', webPage], ['app shell', appShell]]) {
  test(`${name}: reports the start and the end of a reply that really plays`, async () => {
    const w = await open();
    w.receive(reply);
    assert.deepEqual(w.sent, [], 'received is not playing');
    w.players[0].fire('playing');
    assert.deepEqual(w.sent, ['PLAYBACK_STARTED']);
    w.players[0].fire('ended');
    assert.deepEqual(w.sent, ['PLAYBACK_STARTED', 'PLAYBACK_ENDED']);
  });

  test(`${name}: the caller's voice stops the reply, and a stopped reply reports nothing more`, async () => {
    const w = await open();
    w.receive(reply);
    w.players[0].fire('playing');
    w.receive({ type: 'BARGE_IN_TRIGGERED' });
    assert.equal(w.players[0].paused, true);
    w.players[0].fire('ended');
    assert.deepEqual(w.sent, ['PLAYBACK_STARTED']);
  });
}

test('web page: an interruption that arrives after the reply ended is not shown', async () => {
  const w = await webPage();
  w.receive(reply);
  w.players[0].fire('playing');
  w.players[0].fire('ended');
  w.receive({ type: 'BARGE_IN_TRIGGERED' });
  assert.ok(!w.states.includes('interrupted'));
});

/* The legal notice is heard before the microphone opens. */
async function noticePage() {
  const w = await webPage();
  w.asked = 0;
  w.ctx.navigator.mediaDevices = { getUserMedia: () => { w.asked += 1; return Promise.reject(new Error('none')); } };
  w.ctx.AudioWorkletNode = class {};
  return w;
}
const hello = { type: 'SESSION_INITIALIZED', disclosure_text: 'Cet appel est enregistré', disclosure_audio_available: true };

test('web page: the microphone opens only after the spoken legal notice', async () => {
  const w = await noticePage();
  w.receive(hello);
  assert.deepEqual(w.sent, ['PLAY_DISCLOSURE']);
  w.receive({ type: 'DISCLOSURE_AUDIO', audio_base64: 'UklGRg==' });
  w.players[0].fire('playing');
  await tick();
  assert.equal(w.asked, 0);
  assert.equal(w.$('textTurnInput').disabled, true);
  assert.equal(w.$('micBtn').disabled, false, 'the call can be ended');
  w.players[0].fire('ended');
  await tick();
  assert.equal(w.asked, 1);
  assert.equal(w.$('textTurnInput').disabled, false);
  assert.deepEqual(w.sent, ['PLAY_DISCLOSURE'], 'the notice is not a reply that can be interrupted');
});

for (const [name, messages] of [['no voice is installed', [hello, { type: 'DISCLOSURE_AUDIO', audio_base64: null }]],
  ['the server does not offer it', [{ ...hello, disclosure_audio_available: undefined }]]]) {
  test(`web page: the call goes on with the written notice when ${name}`, async () => {
    const w = await noticePage();
    messages.forEach(w.receive);
    await tick();
    assert.equal(w.asked, 1);
  });
}

test('web page: hanging up during the notice never opens the microphone', async () => {
  const w = await noticePage();
  w.receive(hello);
  w.receive({ type: 'DISCLOSURE_AUDIO', audio_base64: 'UklGRg==' });
  w.$('micBtn').on.click();
  await tick();
  assert.equal(w.players[0].paused, true);
  assert.equal(w.asked, 0);
});
