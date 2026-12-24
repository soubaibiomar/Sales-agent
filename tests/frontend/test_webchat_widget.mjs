/**
 * Embeddable web chat widget (src/frontend/webchat_widget/selia-webchat.js): token lifecycle, limits, error
 * messages and safe rendering. The real file runs against a small DOM whose HTML parsers throw, so a test
 * fails as soon as the widget tries to turn text into markup. The real browser run is scripts/c16/live_ui_check.mjs.
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';

const FILE = path.resolve(import.meta.dirname, '..', '..', 'src', 'frontend', 'webchat_widget', 'selia-webchat.js');
const SOURCE = fs.readFileSync(FILE, 'utf8');
const settle = () => new Promise((r) => setTimeout(r, 10));
const HOUR = 3600;
const now = () => Math.floor(Date.now() / 1000);

class El {
  constructor(tag) { Object.assign(this, { tag, attrs: {}, on: {}, children: [], parent: null, value: '', scrollTop: 0, scrollHeight: 0, style: { setProperty() {} } }); }
  get classList() { const set = new Set((this.attrs.class || '').split(' ').filter(Boolean)), save = () => { this.attrs.class = [...set].join(' '); };
    return { add: (c) => { set.add(c); save(); }, remove: (c) => { set.delete(c); save(); }, contains: (c) => set.has(c) }; }
  setAttribute(k, v) { this.attrs[k] = String(v); if (k === 'hidden') this.hidden = true; }
  getAttribute(k) { return this.attrs[k] ?? null; }
  addEventListener(ev, fn) { (this.on[ev] ||= []).push(fn); }
  appendChild(c) { c.parent = this; this.children.push(c); return c; }
  remove() { this.parent.children = this.parent.children.filter((c) => c !== this); }
  attachShadow() { return (this.shadow = new El('#shadow')); }
  focus() { El.focused = this; }
  get textContent() { return this.text ?? this.children.map((c) => c.textContent).join(''); }
  set textContent(v) { this.children = []; this.text = String(v); }
  set innerHTML(_) { throw new Error('innerHTML used'); }
  set outerHTML(_) { throw new Error('outerHTML used'); }
  insertAdjacentHTML() { throw new Error('insertAdjacentHTML used'); }
  all() { return [this, ...this.children.flatMap((c) => c.all())]; }
}

/** answers: [status, body, headers] consumed in order, or a function of the call. */
function boot(answers = [], { stored, lang = 'fr' } = {}) {
  const calls = [], store = new Map(stored ? [['selia.webchat.wgt', JSON.stringify(stored)]] : []), timers = [];
  const document = { documentElement: { lang }, body: new El('body'), readyState: 'complete', currentScript: null, createElement: (t) => new El(t), createElementNS: (_, t) => new El(t),
    createTextNode: (t) => Object.assign(new El('#text'), { text: String(t) }) };
  const window = { document, URL, TextEncoder, AbortController, console, setTimeout, clearTimeout, setInterval: (fn) => timers.push(fn), clearInterval() {}, crypto: { randomUUID: () => 'id-' + calls.length },
    sessionStorage: { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, v), removeItem: (k) => store.delete(k) },
    fetch: async (url, init) => {
      const call = { url, init, route: new URL(url).pathname.split('/').pop(), body: JSON.parse(init.body), token: init.headers['X-WebChat-Session-Token'] };
      calls.push(call);
      const answer = typeof answers === 'function' ? answers(call, calls) : answers.shift();
      if (!answer) throw new TypeError('Failed to fetch');
      const [status, data, headers = {}] = answer;
      return { ok: status < 400, status, json: async () => data, headers: { get: (k) => headers[k] ?? null } };
    } };
  window.window = window;
  vm.createContext(window);
  vm.runInContext(SOURCE, window);
  return { window, document, calls, store, timers, api: window.SeliaWebChat, options: { api: 'https://selia.example/', widgetId: 'wgt' } };
}
const opened = (token = 'T1', age = HOUR) => [200, { session_token: token, session_id: 's', expires_at: now() + age }];
const SENT = [200, { status: 'success' }];

function client(answers, extra) {
  const b = boot(answers, extra);
  return { ...b, client: b.api.createClient({ ...b.options, storage: b.window.sessionStorage }) };
}
function widget(answers, extra) {
  const b = boot(answers, extra);
  const handle = b.api.mount(b.options), root = b.document.body.children[0].shadow;
  const find = (test) => root.all().find(test), cls = (c) => find((e) => e.classList.contains(c));
  const fire = async (el, ev, data = {}) => { for (const fn of el.on[ev] || []) fn({ preventDefault() {}, stopPropagation() {}, ...data }); await settle(); };
  return { ...b, handle, root, cls, find, fire, box: find((e) => e.tag === 'textarea'), alert: find((e) => e.attrs.id === 'alert'), submit: cls('primary'), panel: cls('panel'), launch: cls('launch'),
    async type(text) { this.box.value = text; await fire(find((e) => e.tag === 'form'), 'submit'); } };
}

test('a session is opened once, kept for the tab and sent with every message', async () => {
  const c = client([opened(), SENT, SENT]);
  await c.client.send({ id: 'm1', text: 'Bonjour', name: 'Nadia' });
  await c.client.send({ id: 'm2', text: 'Encore' });
  assert.deepEqual(c.calls.map((x) => x.route), ['session', 'send', 'send']);
  assert.equal(c.calls[0].url, 'https://selia.example/api/v1/channels/webchat/session?widget_id=wgt');
  assert.deepEqual(c.calls[0].body, { widget_id: 'wgt' });
  assert.deepEqual(c.calls[1].body, { message: 'Bonjour', message_id: 'm1', customer_name: 'Nadia' });
  assert.deepEqual(c.calls[2].body, { message: 'Encore', message_id: 'm2' });
  assert.deepEqual(c.calls.map((x) => x.token), [undefined, 'T1', 'T1']);
  assert.ok(c.calls.every((x) => x.init.credentials === 'omit' && x.init.mode === 'cors'), 'cookies never leave the site');
  assert.equal(JSON.parse(c.store.get('selia.webchat.wgt')).token, 'T1');
});

test('401 opens one new session and repeats the same message once', async () => {
  const c = client([[401, {}], opened('T2'), SENT], { stored: { token: 'OLD', expiresAt: now() + HOUR } });
  assert.equal((await c.client.send({ id: 'm1', text: 'x' })).status, 200);
  assert.deepEqual(c.calls.map((x) => [x.route, x.token]), [['send', 'OLD'], ['session', undefined], ['send', 'T2']]);
  assert.equal(c.calls[0].body.message_id, c.calls[2].body.message_id, 'the server can drop a duplicate');
  const again = client([[401, {}], opened('T2'), [401, {}]], { stored: { token: 'OLD', expiresAt: now() + HOUR } });
  assert.equal((await again.client.send({ id: 'm1', text: 'x' })).status, 401);
  assert.equal(again.calls.length, 3, 'no renewal loop');
});

test('a token close to its end is renewed with itself; an expired one is not sent', async () => {
  const near = client([opened('T2'), SENT], { stored: { token: 'NEAR', expiresAt: now() + 120 } });
  await near.client.send({ id: 'm', text: 'x' });
  assert.deepEqual(near.calls.map((x) => [x.route, x.token]), [['session', 'NEAR'], ['send', 'T2']]);
  const old = client([opened('T2'), SENT], { stored: { token: 'OLD', expiresAt: now() - 1 } });
  await old.client.send({ id: 'm', text: 'x' });
  assert.deepEqual(old.calls.map((x) => [x.route, x.token]), [['session', undefined], ['send', 'T2']]);
  const down = client([[503, {}, { 'Retry-After': '30' }], SENT], { stored: { token: 'NEAR', expiresAt: now() + 120 } });
  assert.equal((await down.client.send({ id: 'm', text: 'x' })).status, 200, 'a failed renewal does not waste a token that still works');
  assert.equal(down.calls[1].token, 'NEAR');
});

test('two calls at once open one session', async () => {
  const c = client((call) => (call.route === 'session' ? opened() : SENT));
  await Promise.all([c.client.send({ id: 'a', text: 'a' }), c.client.send({ id: 'b', text: 'b' })]);
  assert.equal(c.calls.filter((x) => x.route === 'session').length, 1);
});

test('a body over 64 KB is refused before any request', async () => {
  const c = client([]);
  assert.equal((await c.client.send({ id: 'm', text: 'é'.repeat(33 * 1024) })).status, 413, 'counted in bytes, not characters');
  assert.equal(c.calls.length, 0);
});

test('hostile text is shown as text, in the message, the name and the server answer', async () => {
  const evil = '<script>alert(1)</script><img src=x onerror=alert(2)>';
  const w = widget([opened(), [422, { detail: evil }], SENT]);
  w.find((e) => e.tag === 'input').value = evil;
  await w.type(evil);
  const message = w.cls('msg').children.find((e) => e.tag === 'p');
  assert.equal(message.textContent, evil);
  assert.ok(!w.root.all().some((e) => ['script', 'img'].includes(e.tag)));
  assert.ok(!w.alert.textContent.includes('<'), 'server text is never displayed');
  assert.doesNotMatch(SOURCE.replace(/\/\*[\s\S]*?\*\//g, ''), /innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\(|new Function|DOMParser|https?:\/\/(?!www\.w3\.org|YOUR)/);
});

test('sent, refused and unavailable are each explained, and a retry keeps the message id', async () => {
  const cases = [[429, { 'Retry-After': '42' }, /beaucoup de messages\. Réessayez dans 42 s/], [429, {}, /dans 60 s/], [503, {}, /momentanément indisponible\. Réessayez dans 30 s/],
    [500, {}, /momentanément indisponible/], [413, {}, /trop volumineux/], [422, {}, /pas été accepté/]];
  for (const [status, headers, expected] of cases) {
    const w = widget([opened(), [status, {}, headers], SENT]);
    await w.type('Bonjour');
    assert.match(w.alert.textContent, expected, String(status));
    assert.equal(w.cls('state').textContent, 'Non envoyé');
    const waits = status === 429 || status === 503;
    assert.equal(w.submit.attrs['aria-disabled'], String(waits), String(status));
    if (waits) {
      await w.fire(w.cls('retry'), 'click');
      assert.equal(w.calls.length, 2, 'nothing is sent while waiting');
      for (let i = 0; i < 60; i++) w.timers[0]();
      assert.equal(w.alert.textContent, 'Vous pouvez réessayer.');
    }
    await w.fire(w.cls('retry'), 'click');
    assert.equal(w.cls('state').textContent, 'Transmis à l’équipe');
    assert.equal(w.calls[1].body.message_id, w.calls[2].body.message_id);
    assert.equal(w.cls('retry'), undefined);
  }
});

test('an unregistered site is told so once and can no longer send', async () => {
  for (const [answer, expected] of [[[403, {}], /pas disponible sur ce site/], [undefined, /ne répond pas/]]) {
    const w = widget([answer]);
    await w.fire(w.launch, 'click');
    assert.match(w.alert.textContent, expected);
    assert.equal(w.submit.attrs['aria-disabled'] === 'true', !!answer);
  }
});

test('empty and overlong messages stay on the page', async () => {
  const w = widget([]);
  await w.type('   ');
  assert.equal(w.cls('msg'), undefined);
  await w.type('😀'.repeat(4001));
  assert.match(w.alert.textContent, /4001 caractères sur 4000/);
  assert.equal(w.box.value.length, 8002, 'the text is kept');
  assert.equal(w.calls.length, 0);
});

test('keyboard: Enter sends, Shift+Enter and an input method do not, Escape closes and returns focus', async () => {
  const w = widget([opened(), SENT]);
  await w.fire(w.launch, 'click');
  assert.equal(w.panel.hidden, false);
  assert.equal(w.launch.attrs['aria-expanded'], 'true');
  assert.equal(El.focused, w.box);
  w.box.value = 'Bonjour';
  await w.fire(w.box, 'keydown', { key: 'Enter', shiftKey: true });
  await w.fire(w.box, 'keydown', { key: 'Enter', isComposing: true });
  assert.equal(w.cls('msg'), undefined);
  await w.fire(w.box, 'keydown', { key: 'Enter' });
  assert.equal(w.cls('state').textContent, 'Transmis à l’équipe');
  await w.fire(w.cls('root'), 'keydown', { key: 'Escape' });
  assert.equal(w.panel.hidden, true);
  assert.equal(El.focused, w.launch);
});

test('the language follows the page, and Arabic is laid out right to left', () => {
  assert.equal(widget([], { lang: 'ar-MA' }).cls('root').attrs.dir, 'rtl');
  assert.equal(widget([], { lang: 'en' }).submit.textContent, 'Send');
  assert.equal(widget([], { lang: 'de' }).submit.textContent, 'Envoyer');
});

test('every language has every text', () => {
  const text = vm.runInNewContext('const MAX_CHARS = 4000; (' + SOURCE.match(/const TEXT = (\{[\s\S]*?\n {2}\});/)[1] + ')');
  const keys = Object.values(text).map((words) => Object.keys(words).sort());
  assert.equal(keys.length, 3);
  assert.ok(keys[0].length > 20);
  assert.deepEqual(keys[1], keys[0]);
  assert.deepEqual(keys[2], keys[0]);
});
