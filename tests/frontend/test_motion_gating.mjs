/** Shared motion layer: both reduced-motion queries registered, opacity-only under reduce, full revert on pagehide. */
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fakeDocument, fakeGsap } from './_fake_dom.mjs';

const ROOT = path.resolve(import.meta.dirname, '..', '..');
const SRC = fs.readFileSync(path.join(ROOT, 'src', 'frontend', 'js', 'motion.js'), 'utf8');

function boot(reduce) {
  const gsap = fakeGsap({ reduce });
  const doc = fakeDocument();
  doc.nodes = [{ id: 'card-1' }, { id: 'card-2' }];
  const winListeners = {};
  const win = { gsap, document: doc, addEventListener: (ev, fn) => { winListeners[ev] = fn; } };
  vm.runInNewContext(SRC, { window: win });
  return { gsap, doc, win, winListeners };
}

test('registers both prefers-reduced-motion queries through gsap.matchMedia()', () => {
  const { gsap } = boot(false);
  assert.equal(gsap.media.length, 1);
  assert.deepEqual(JSON.parse(JSON.stringify(gsap.media[0].added[0])), { full: '(prefers-reduced-motion: no-preference)', reduce: '(prefers-reduced-motion: reduce)' });
});

test('full motion uses short transform entrances', () => {
  const { gsap } = boot(false);
  const [kind, , vars] = gsap.calls[0];
  assert.equal(kind, 'from');
  assert.equal(vars.y, 14);
  assert.ok(vars.duration <= 0.5);
});

test('reduced motion animates opacity only', () => {
  const { gsap, doc } = boot(true);
  const [, , vars] = gsap.calls[0];
  assert.equal(vars.y, undefined);
  assert.equal(vars.autoAlpha, 0);
  doc.dispatch('selia:sheet-open', { sheet: { id: 'sheet' } });
  const sheetTween = gsap.calls[gsap.calls.length - 1];
  assert.equal(sheetTween[0], 'fromTo');
  assert.equal(sheetTween[1].y, undefined, 'no slide under reduced motion');
});

test('pagehide reverts all animations and removes listeners', () => {
  const { gsap, doc, winListeners } = boot(false);
  assert.equal((doc.listeners['selia:sheet-open'] || []).length, 1);
  winListeners.pagehide();
  assert.equal(gsap.media[0].reverted, true);
  assert.equal((doc.listeners['selia:sheet-open'] || []).length, 0);
});

test('without GSAP the module is a no-op', () => {
  const win = { document: fakeDocument(), addEventListener() {} };
  vm.runInNewContext(SRC, { window: win });
  const m = win.SeliaMotion.create(null, null);
  assert.equal(m.enabled, false);
  assert.doesNotThrow(() => { m.reveal([1]); m.revert(); });
});

test('panels that receive the focus never start hidden: visibility:hidden would drop the cursor', () => {
  const openings = SRC.slice(SRC.indexOf('const onSheet'), SRC.indexOf('const wired'));
  assert.equal([...openings.matchAll(/autoAlpha: 0\.\d+/g)].length, 5);
  assert.doesNotMatch(openings, /autoAlpha: 0[ ,}]/);
});
