/**
 * Analytics win-rate contract (node --test, no dependencies).
 * The backend returns win_rate_pct bounded to 0–100, or null when no quote is decided yet.
 * null must render as an em-dash with a spoken explanation, never as "0 %".
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';

const ROOT = path.resolve(import.meta.dirname, '..', '..');
const SRC = fs.readFileSync(path.join(ROOT, 'src', 'frontend', 'js', 'pages', 'analytics_dashboard.js'), 'utf8');

function load() {
  const win = { SalesViews: {}, SeliaFX: { h() {} } };
  win.window = win;
  // readyState 'loading' defers init(), so only the pure helpers run.
  const sandbox = { window: win, document: { readyState: 'loading', addEventListener() {} }, Object, Number, Math, Date, Map };
  vm.runInNewContext(SRC, sandbox);
  return win.SeliaAnalytics;
}

test('null win rate renders as an em-dash with an accessible explanation', () => {
  const { winRateView } = load();
  for (const v of [null, undefined, NaN]) {
    const w = winRateView(v);
    assert.equal(w.text, '—');
    assert.notEqual(w.text, '0 %');
    assert.match(w.label, /non disponible/);
    assert.match(w.note, /aucun devis décidé/);
  }
});

test('numeric win rates 0–100 keep the existing percent formatting', () => {
  const { winRateView } = load();
  assert.equal(winRateView(0).text, (0).toLocaleString('fr-FR') + ' %');
  assert.equal(winRateView(100).text, (100).toLocaleString('fr-FR') + ' %');
  assert.equal(winRateView(42.25).text, (42.3).toLocaleString('fr-FR') + ' %');
  assert.equal(winRateView(0).note, null);
  assert.match(winRateView(37.5).label, /^Taux de gain /);
});

test('the funnel note renders the win rate from the API field', () => {
  assert.match(SRC, /winRateLine\(d\.funnel\.win_rate_pct\)/);
  assert.match(SRC, /span\.visually-hidden/);
});
