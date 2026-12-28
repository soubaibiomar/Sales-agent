/**
 * C08/C09 isolated Glass UI preview — invariant tests (node --test, no dependencies).
 * Covers the AI sphere contract (nine states, explicit simulation, fallback), CSP safety,
 * isolation from production routes, Option 05 dock order and reduced-motion gating.
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';

const ROOT = path.resolve(import.meta.dirname, '..', '..');
const FRONT = path.join(ROOT, 'src', 'frontend');
const C08 = path.join(FRONT, 'c08');
const read = (p) => fs.readFileSync(p, 'utf8');
const list = (dir, ext) => fs.readdirSync(dir).filter((f) => f.endsWith(ext)).map((f) => path.join(dir, f));
const PAGES = list(C08, '.html');
const SCRIPTS = list(path.join(C08, 'js'), '.js');
const STYLES = list(path.join(C08, 'css'), '.css');

function sphereSandbox({ webgl = false, reduce = false } = {}) {
  const rafCalls = [];
  const attrs = new Map();
  const classes = new Set();
  const host = {
    classList: { add: (c) => classes.add(c), remove: (c) => classes.delete(c), contains: (c) => classes.has(c) },
    setAttribute: (k, v) => attrs.set(k, String(v)),
    getAttribute: (k) => (attrs.has(k) ? attrs.get(k) : null),
  };
  const canvas = { parentNode: host, clientWidth: 300, clientHeight: 300, width: 0, height: 0, getContext: () => (webgl ? null : null), addEventListener() {} };
  const win = {
    matchMedia: (q) => ({ matches: reduce && /reduce/.test(q), media: q, addEventListener() {} }),
    addEventListener() {},
    devicePixelRatio: 1,
    requestAnimationFrame: (f) => { rafCalls.push(f); return rafCalls.length; },
    cancelAnimationFrame() {},
    console: { warn() {} },
  };
  const sandbox = { window: win, document: { hidden: false, addEventListener() {} }, navigator: {}, performance: { now: () => 0 }, Math, Float32Array, Uint8Array, Error, Promise };
  win.window = win;
  vm.createContext(sandbox);
  vm.runInContext(read(path.join(C08, 'js', 'c08-sphere.js')), sandbox);
  return { Orb: win.SeliaOrb, canvas, host, classes, attrs, rafCalls };
}

test('sphere exposes exactly the nine specified states, each with a French label', () => {
  const { Orb } = sphereSandbox();
  assert.deepEqual([...Orb.STATES], ['idle', 'listening', 'transcribing', 'thinking', 'executing', 'speaking', 'interrupted', 'handoff', 'error']);
  for (const s of Orb.STATES) assert.ok(typeof Orb.LABELS[s] === 'string' && Orb.LABELS[s].length > 1, `label for ${s}`);
});

test('sphere only changes state through set(), rejects unknown states and reports each change', () => {
  const { Orb, canvas, attrs } = sphereSandbox();
  const seen = [];
  const orb = Orb.create(canvas, { onState: (s, label) => seen.push([s, label]) });
  assert.equal(orb.state, 'idle');
  orb.set('thinking');
  assert.equal(orb.state, 'thinking');
  assert.equal(attrs.get('data-state'), 'thinking');
  assert.deepEqual(seen.at(-1), ['thinking', Orb.LABELS.thinking]);
  assert.throws(() => orb.set('dancing'), /Unknown sphere state/);
  assert.equal(orb.state, 'thinking');
});

test('without WebGL the sphere falls back to a static CSS form and never schedules frames', () => {
  const { Orb, canvas, classes, rafCalls } = sphereSandbox({ webgl: false });
  const orb = Orb.create(canvas, {});
  assert.ok(classes.has('sphere--fallback'));
  for (const s of Orb.STATES) orb.set(s);
  orb.setLevel(0.8);
  assert.equal(rafCalls.length, 0, 'no animation frames requested in fallback');
  assert.equal(orb.stats().webgl, false);
});

test('simulated audio level is explicit and can be switched off', () => {
  const { Orb, canvas } = sphereSandbox();
  const orb = Orb.create(canvas, {});
  assert.equal(orb.levelSource, 'none');
  orb.useSimulatedLevel(true);
  assert.equal(orb.levelSource, 'simulated');
  orb.useSimulatedLevel(false);
  assert.equal(orb.levelSource, 'none');
});

test('the sphere state lab is labelled as simulated wherever it can drive the sphere by hand', () => {
  for (const f of ['page-voice-studio.js', 'page-index.js']) {
    assert.match(read(path.join(C08, 'js', f)), /États simulés/, `${f} labels the state lab`);
  }
});

test('preview pages are CSP-safe: no inline script, no inline handlers, no style elements', () => {
  for (const p of PAGES) {
    const html = read(p);
    for (const m of html.matchAll(/<script\b([^>]*)>([\s\S]*?)<\/script>/gi)) {
      assert.match(m[1], /\bsrc=/, `${path.basename(p)}: inline <script>`);
      assert.equal(m[2].trim(), '', `${path.basename(p)}: script body`);
    }
    assert.doesNotMatch(html, /\son[a-z]+\s*=/i, `${path.basename(p)}: inline event handler`);
    assert.doesNotMatch(html, /<style\b/i, `${path.basename(p)}: <style> element`);
    assert.match(html, /<meta name="robots" content="noindex">/, `${path.basename(p)}: noindex`);
    assert.match(html, /<html lang="fr"/, `${path.basename(p)}: lang`);
  }
});

test('preview scripts never build HTML from strings or evaluate code', () => {
  for (const s of SCRIPTS) {
    const src = read(s);
    assert.doesNotMatch(src, /\.(innerHTML|outerHTML)\s*=|insertAdjacentHTML|document\.write|\beval\s*\(|new Function\s*\(/, path.basename(s));
  }
});

test('previews are isolated: no production page links into /c08/ and previews create no network calls', () => {
  for (const p of list(FRONT, '.html')) assert.doesNotMatch(read(p), /c08\//, `${path.basename(p)} links into the preview`);
  for (const s of SCRIPTS) assert.doesNotMatch(read(s), /\bfetch\s*\(|XMLHttpRequest|new WebSocket|sendBeacon/, `${path.basename(s)} performs network I/O`);
});

test('demonstration data is disclosed once, in the shell, without repeating labels on every element', () => {
  const shell = read(path.join(C08, 'js', 'c08-shell.js'));
  assert.match(shell, /span\.preview-chip/, 'shell renders the single preview chip');
  assert.match(shell, /données de démonstration/, 'preview chip explains the data is for demonstration');
  for (const s of SCRIPTS) {
    assert.doesNotMatch(read(s), /\(fictif\)|synthetic-note|\(synth[eé]tique\)|[A-Z]-SYN-\d/, `${path.basename(s)} repeats synthetic labels`);
  }
});

test('the brand mark is the twisted S-ribbon in the shell and the favicon', () => {
  const shell = read(path.join(C08, 'js', 'c08-shell.js'));
  const svg = read(path.join(C08, 'assets', 'selia-mark.svg'));
  for (const src of [shell, svg]) {
    assert.match(src, /M43\.25 14\.78/, 'upper lobe');
    assert.match(src, /M20\.75 49\.22/, 'lower lobe');
  }
  assert.match(svg, /#C5F536/); assert.match(svg, /#DFFF9A/); assert.match(svg, /#0B0B0B/);
});

test('the legacy terracotta/olive palette is absent from the preview', () => {
  const legacy = ['#C7644A', '#D28A6A', '#6B7F52', '#E5D1B8', '#F9F3EA', '#5D7A2D', '#CF6639', '#F8F1E9'];
  for (const f of [...STYLES, ...SCRIPTS, ...PAGES]) {
    const src = read(f).toUpperCase();
    for (const hex of legacy) assert.ok(!src.includes(hex), `${path.basename(f)} uses legacy ${hex}`);
  }
  const tokens = read(path.join(C08, 'css', 'c08-materials.css')).toUpperCase();
  for (const hex of ['#0B0B0B', '#C5F536', '#DFFF9A', '#F5F6F2', '#292929']) assert.ok(tokens.includes(hex), `token ${hex}`);
});

test('Option 05 mobile dock keeps Accueil · Clients · central action · Analyses · Profil', () => {
  const shell = read(path.join(C08, 'js', 'c08-shell.js'));
  const start = shell.indexOf("h('nav.dock'");
  const block = shell.slice(start, shell.indexOf('var sheet', start));
  assert.match(shell, /var actionBtn = h\('button\.dock-action/, 'central action is the dock-action button');
  const order = [...block.matchAll(/tab\('[^']+', '[^']+', '([^']+)'|\b(actionBtn)\b/g)].map((m) => m[1] || 'ACTION');
  assert.deepEqual(order, ['Accueil', 'Clients', 'ACTION', 'Analyses', 'Profil']);
  assert.match(read(path.join(C08, 'css', 'c08-shell.css')), /mask:\s*radial-gradient\(circle 42px at 50% -4px/, 'curved notch');
});

test('motion is gated by gsap.matchMedia on both reduced-motion queries and reverted on pagehide', () => {
  const shell = read(path.join(C08, 'js', 'c08-shell.js'));
  assert.match(shell, /gsap\.matchMedia\(\)/);
  assert.match(shell, /\(prefers-reduced-motion: no-preference\)/);
  assert.match(shell, /\(prefers-reduced-motion: reduce\)/);
  assert.match(shell, /pagehide[\s\S]{0,80}mm\.revert\(\)/);
  const sphere = read(path.join(C08, 'js', 'c08-sphere.js'));
  assert.match(sphere, /prefers-reduced-motion: reduce/);
  assert.match(sphere, /WEBGL_lose_context/, 'GPU context released on destroy');
});

test('glass materials provide opaque fallbacks for every accessibility preference', () => {
  const css = read(path.join(C08, 'css', 'c08-materials.css')) + read(path.join(C08, 'css', 'c08-shell.css'));
  assert.match(css, /@supports not \(\(backdrop-filter/);
  assert.match(css, /prefers-reduced-transparency: reduce/);
  assert.match(css, /prefers-contrast: more/);
  assert.match(css, /forced-colors: active/);
});

test('the evidence server applies exactly the production Content-Security-Policy', () => {
  const join = (src) => [...src.matchAll(/"([^"]+)"/g)].map((m) => m[1]).join('');
  const prod = read(path.join(ROOT, 'src', 'backend', 'main.py'));
  const prodCsp = join(prod.slice(prod.indexOf('response.headers["Content-Security-Policy"]') + 45, prod.indexOf('response.headers["Permissions-Policy"]')));
  const srv = read(path.join(ROOT, 'scripts', 'c08', 'c08_static_server.py'));
  const srvCsp = join(srv.slice(srv.indexOf('CSP = ('), srv.indexOf('class H')));
  assert.ok(prodCsp.includes("script-src 'self'") && prodCsp.length > 100, 'production CSP parsed');
  assert.equal(srvCsp, prodCsp);
});
