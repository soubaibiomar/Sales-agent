/** Login page: pinned GSAP copy, the page motion helper, the organisation field, the password toggle and double submits. */
import test from 'node:test';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';

const ROOT = path.resolve(import.meta.dirname, '..', '..');
const read = (...p) => fs.readFileSync(path.join(ROOT, 'src', 'frontend', ...p), 'utf8').replaceAll('\r\n', '\n');
const settle = () => new Promise((r) => setTimeout(r, 5));

test('GSAP is the official 3.12.7 build, served from this origin', () => {
  // SHA-256 of dist/gsap.min.js in the npm package gsap@3.12.7
  assert.equal(createHash('sha256').update(read('js', 'vendor', 'gsap.min.js')).digest('hex'), '5468a19b889d234135baaad67b35ac892701f45fe3328b27eeab3aa4f4a479a7');
  const html = read('login.html');
  assert.doesNotMatch(html, /(src|href)="(https?:)?\/\//);
  assert.ok(html.indexOf('js/selia-motion.js') < html.indexOf('js/vendor/gsap.min.js') && html.indexOf('js/vendor/gsap.min.js') < html.indexOf('js/pages/login.js'));
});

function element(id = '') {
  return { id, hidden: false, disabled: false, value: '', textContent: '', type: '', top: 0, attrs: {}, listeners: {},
    setAttribute(k, v) { this.attrs[k] = v; }, removeAttribute(k) { delete this.attrs[k]; }, focus() { element.focused = this.id; },
    getBoundingClientRect() { return { top: this.top }; },
    addEventListener(ev, fn) { (this.listeners[ev] ||= []).push(fn); }, fire(ev) { (this.listeners[ev] || []).forEach((fn) => fn({ preventDefault() {} })); } };
}

/** gsap.context() and gsap.matchMedia() as far as the helper uses them. */
function fakeGsap(reduce) {
  const g = { tweens: [], reverted: 0, ticks: new Set(),
    ticker: { add: (f) => g.ticks.add(f), remove: (f) => g.ticks.delete(f) },
    context(fn) { fn(); return { add: (f) => f(), revert() { g.reverted++; } }; },
    matchMedia: () => ({ add(q, fn) { g.queries = q; fn({ conditions: { full: !reduce, reduce } }); }, revert() { g.reverted++; } }),
    fromTo(els, from, to) { g.tweens.push({ els, from, to }); }, killTweensOf() {}, set() {} };
  return g;
}

function motionPage({ reduce = false, gsap = true } = {}) {
  const classes = new Set(), on = {}, items = [element('a'), element('b')];
  const win = { matchMedia: (q) => ({ matches: q.includes('no-preference') ? !reduce : reduce }), addEventListener: (ev, fn) => { on[ev] = fn; },
    document: { readyState: 'loading', documentElement: { classList: { add: (c) => classes.add(c), remove: (c) => classes.delete(c) } }, addEventListener: (ev, fn) => { on[ev] = fn; } } };
  if (gsap) win.gsap = fakeGsap(reduce);
  vm.runInNewContext(read('js', 'selia-motion.js'), { window: win });
  return { win, classes, on, items, motion: () => win.SeliaPageMotion.create({ querySelectorAll: () => items }) };
}

test('the entrance lasts 300-500 ms, moves only transform and opacity, and cleans up', () => {
  const p = motionPage();
  assert.ok(p.classes.has('motion-pending'), 'held back before the first paint');
  const m = p.motion(); m.enter();
  assert.ok(!p.classes.has('motion-pending'));
  const [{ from, to }] = p.win.gsap.tweens, total = to.duration + to.stagger.amount;
  assert.ok(total >= 0.3 && total <= 0.5, String(total));
  assert.deepEqual(Object.keys(from).sort(), ['opacity', 'y']);
  assert.equal(to.clearProps, 'transform,opacity');
  assert.equal(to.lazy, false, 'a lazy first render lets one frame of the end state through');
  p.on.pagehide();
  assert.equal(p.win.gsap.reverted, 2, 'context and matchMedia');
});

test('reduced motion or a missing GSAP: no tween, nothing hidden, the change still happens', () => {
  for (const options of [{ reduce: true }, { gsap: false }]) {
    const p = motionPage(options), m = p.motion();
    let changed = 0;
    m.enter(); m.shift(() => { changed++; }, p.items, p.items[0]); m.reveal(p.items[0]); m.refuse(p.items[0]); m.swell(p.items[0]);
    m.ambient(() => { changed++; });
    assert.equal(p.win.gsap ? p.win.gsap.ticks.size : 0, 0);
    assert.equal(changed, 1);
    assert.equal(p.classes.size, 0);
    assert.equal(p.win.gsap ? p.win.gsap.tweens.length : 0, 0);
  }
  const broken = motionPage();
  broken.on.DOMContentLoaded();
  assert.equal(broken.classes.size, 0, 'the page shows even if its script never ran');
});

test('shift slides followers from their old position', () => {
  const p = motionPage(), [button] = p.items;
  button.top = 100;
  p.motion().shift(() => { button.top = 180; }, button, null);
  assert.equal(p.win.gsap.tweens[0].from.y, -80);
});

test('an error settles sideways, briefly, and leaves no inline style', () => {
  const p = motionPage();
  p.motion().refuse(p.items[0]);
  const [{ from, to }] = p.win.gsap.tweens;
  assert.deepEqual(Object.keys(from).sort(), ['opacity', 'x']);
  assert.ok(to.duration <= 0.3 && to.x === 0 && to.clearProps === 'transform,opacity');
  assert.match(read('js', 'pages', 'login.js'), /motion\.refuse\(message\)/);
});

test('the voice lines open once, within 600 ms, and are decorative', () => {
  const p = motionPage();
  p.motion().swell(p.items[0]);
  const [{ from, to }] = p.win.gsap.tweens;
  assert.deepEqual(Object.keys(from).sort(), ['opacity', 'scaleY']);
  assert.ok(to.duration <= 0.6 && to.scaleY === 1 && to.repeat === undefined && to.clearProps === 'transform,opacity');
  assert.match(read('login.html'), /<svg class="login-wave" id="loginWave"[^>]* aria-hidden="true"/);
});

test('the voice lines start where the page shows them, keep moving, and end in straight lines', () => {
  const win = {}; vm.runInNewContext(read('js', 'pages', 'login_wave.js'), { window: win });
  const { LINES, path: line } = win.SeliaLoginWave, drawn = [...read('login.html').matchAll(/<path d="([^"]+)" stroke="url\(#wave/g)].map((m) => m[1]);
  assert.deepEqual(drawn, Array.from({ length: LINES }, (_, n) => line(n, 0)), 'no jump on the first frame');
  assert.notEqual(line(5, 1), line(5, 0));
  for (let t = 0; t < 60; t += 0.25) for (const n of [0, 5, 10]) {
    const y = [...line(n, t).matchAll(/[ML ]([\d.-]+) ([\d.-]+)(?=[CL]|$)/g)].map((m) => +m[2]);
    assert.ok(y.every((v) => v > -10 && v < 230), `line ${n} leaves its box at ${t} s`);
    assert.ok(Math.abs(y.at(-1) - (110 + (n - 5) * 15)) < 0.2, 'the right end is straight');
  }
});

test('ambient motion pauses, resumes where it stopped, and ends with the page', () => {
  const p = motionPage(), seen = [], flow = p.motion().ambient((s) => seen.push(s)), ticks = p.win.gsap.ticks;
  const tick = () => ticks.forEach((f) => f(0, 16));
  tick(); assert.equal(flow.toggle(), false); tick(); assert.equal(seen.length, 1);
  assert.equal(flow.toggle(), true); tick(); assert.deepEqual(seen, [0.016, 0.032]);
  p.on.pagehide(); assert.equal(ticks.size, 0);
  assert.match(read('login.html'), /id="wavePause" aria-label="Mettre l'animation en pause" hidden/);
});

function loginPage({ status = 401, data = {}, tenant = '' } = {}) {
  const ids = {}, calls = [], pending = [], on = {};
  const $ = (id) => (ids[id] ||= element(id));
  $('tenantPanel').hidden = true; $('password').type = 'password'; $('tenantId').value = tenant; $('mfaForm').hidden = true;
  const win = { location: { search: '', replace(u) { this.went = u; } }, addEventListener: (ev, fn) => { on[ev] = fn; },
    SalesApi: { isAuthenticated: () => false, login: (...a) => { calls.push(a); return new Promise((r) => pending.push(() => r({ ok: status < 400, status, data }))); } } };
  vm.runInNewContext(read('js', 'pages', 'login.js'), { window: win, document: { getElementById: $, body: element() }, URLSearchParams });
  on.pageshow();
  return { win, $, calls, async answer() { pending.shift()(); await settle(); } };
}

test('the organisation field is closed by default, toggles, and opens when it already has a value', () => {
  assert.match(read('login.html'), /id="tenantToggle" aria-expanded="false" aria-controls="tenantPanel"/);
  assert.match(read('login.html'), /id="tenantPanel" hidden/);
  const { $ } = loginPage();
  assert.equal($('tenantPanel').hidden, true);
  $('tenantToggle').fire('click');
  assert.deepEqual([$('tenantPanel').hidden, $('tenantToggle').attrs['aria-expanded']], [false, 'true']);
  $('tenantToggle').fire('click');
  assert.deepEqual([$('tenantPanel').hidden, $('tenantToggle').attrs['aria-expanded']], [true, 'false']);
  assert.equal(loginPage({ tenant: 'org-1' }).$('tenantPanel').hidden, false);
});

test('the password toggle switches the field and is hidden again on submit', () => {
  const { $ } = loginPage();
  $('passwordToggle').fire('click');
  assert.deepEqual([$('password').type, $('passwordToggle').attrs['aria-pressed']], ['text', 'true']);
  $('email').value = 'a@b.c'; $('password').value = 'x';
  $('loginForm').fire('submit');
  assert.deepEqual([$('password').type, $('passwordToggle').attrs['aria-pressed']], ['password', 'false']);
});

test('one request at a time; a refusal keeps the e-mail; success stays busy until the next page', async () => {
  const bad = loginPage({ tenant: 'org-1' });
  bad.$('email').value = ' a@b.c '; bad.$('password').value = 'x';
  bad.$('loginForm').fire('submit'); bad.$('loginForm').fire('submit');
  assert.deepEqual(bad.calls, [['a@b.c', 'x', 'org-1']]);
  assert.deepEqual([bad.$('loginSubmit').disabled, bad.$('loginSubmitLabel').textContent], [true, 'Connexion…']);
  await bad.answer();
  assert.deepEqual([bad.$('loginSubmit').disabled, bad.$('loginSubmitLabel').textContent, bad.$('email').value], [false, 'Se connecter', ' a@b.c ']);
  assert.match(bad.$('loginMessage').textContent, /incorrect/);
  const good = loginPage({ status: 200 });
  good.$('email').value = 'a@b.c'; good.$('password').value = 'x';
  good.$('loginForm').fire('submit'); await good.answer();
  assert.deepEqual([good.win.location.went, good.$('loginSubmit').disabled], ['index.html', true]);
});

test('an empty field is marked and focused, without a request', () => {
  const { $, calls } = loginPage();
  $('email').value = 'a@b.c';
  $('loginForm').fire('submit');
  assert.deepEqual([$('email').attrs['aria-invalid'], $('password').attrs['aria-invalid'], element.focused, calls.length], [undefined, 'true', 'password', 0]);
});
