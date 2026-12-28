/** Shell contract: Option 05 "Curved Action" dock order, central action wiring and the approved S-ribbon mark. */
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';

const ROOT = path.resolve(import.meta.dirname, '..', '..');
const SHELL = fs.readFileSync(path.join(ROOT, 'src', 'frontend', 'js', 'app_shell.js'), 'utf8');
const CSS = fs.readFileSync(path.join(ROOT, 'src', 'frontend', 'css', 'design_system.css'), 'utf8');

function dockSource() {
  const start = SHELL.indexOf('function renderMobileChrome');
  return SHELL.slice(start, SHELL.indexOf('document.body.appendChild(nav)', start));
}

test('dock order is Accueil / Clients / central action / Analyses / Profil', () => {
  const src = dockSource();
  const order = [];
  const re = /tab\('([^']+)', '([^']+)'|class="fab[^"]*" id="fabCreate"/g;
  let m;
  while ((m = re.exec(src))) order.push(m[1] ? m[2] + ':' + m[1] : 'ACTION');
  assert.deepEqual(order, ['Accueil:index.html', 'Clients:clients.html', 'ACTION', 'Analyses:analytics_dashboard.html', 'Profil:profile.html']);
});

test('central action is a labelled dialog trigger with expanded state and focus return', () => {
  assert.match(SHELL, /id="fabCreate" aria-label="Créer rapidement" aria-haspopup="dialog" aria-expanded="false" aria-controls="quickCreateSheet"/);
  assert.match(SHELL, /fab\.setAttribute\('aria-expanded', 'true'\)/);
  assert.match(SHELL, /fab\.setAttribute\('aria-expanded', 'false'\); fab\.focus\(\)/);
  assert.match(SHELL, /role="dialog" aria-modal="true" aria-labelledby="sheetTitle"/);
  assert.match(SHELL, /aria-current="page"/);
});

test('dock is curved (masked notch), five columns, safe-area aware, with 48px+ targets', () => {
  assert.match(CSS, /grid-template-columns: 1fr 1fr 76px 1fr 1fr/);
  assert.match(CSS, /mask: radial-gradient\(circle 40px at 50% -6px/);
  assert.match(CSS, /env\(safe-area-inset-bottom\)/);
  assert.match(CSS, /\.bottom-nav-item \{[^}]*min-height: 52px/);
  assert.match(CSS, /\.fab \{[^}]*width: 60px; height: 60px/);
});

test('logo is the owner-approved twisted S-ribbon (2026-12-17)', () => {
  assert.match(SHELL, /data-logo="s-ribbon"/);
  assert.match(SHELL, /M43\.25 14\.78 A12\.99 11\.6/);
  assert.match(SHELL, /M20\.75 49\.22 A12\.99 11\.6/);
  assert.match(SHELL, /fill="#C5F536"/);
  assert.match(SHELL, /fill="#DFFF9A"/);
  assert.doesNotMatch(SHELL, /stroke="#C5F536"|#D0673A|#5F7A2E|#EBC9A8/);
});

test('every page shows the S-ribbon in the browser tab', () => {
  const dir = path.join(ROOT, 'src', 'frontend'), svg = fs.readFileSync(path.join(dir, 'assets', 'selia-mark.svg'), 'utf8');
  assert.match(svg, /M43\.25 14\.78[^>]*#C5F536[\s\S]*M20\.75 49\.22[^>]*#DFFF9A/);
  for (const page of fs.readdirSync(dir).filter((f) => f.endsWith('.html'))) {
    assert.match(fs.readFileSync(path.join(dir, page), 'utf8'), /<link rel="icon" type="image\/svg\+xml" href="assets\/selia-mark\.svg">/, page);
  }
});

test('command palette is a combobox/listbox dialog opened by Ctrl/Cmd+K that only navigates', () => {
  assert.match(SHELL, /role="combobox" aria-expanded="true" aria-controls="paletteList"/);
  assert.match(SHELL, /role="listbox"/);
  assert.match(SHELL, /aria-activedescendant/);
  assert.match(SHELL, /\(e\.ctrlKey \|\| e\.metaKey\) && e\.key\.toLowerCase\(\) === 'k'/);
  const palette = SHELL.slice(SHELL.indexOf('function setupPalette'), SHELL.indexOf('function renderMobileChrome'));
  assert.doesNotMatch(palette, /fetch\(|SalesApi\.|SalesViews\./, 'palette performs no API calls');
});

test('rail labels every icon for assistive tech and marks the current page', () => {
  const nav = SHELL.slice(SHELL.indexOf('function renderNav'), SHELL.indexOf('function pageTitle'));
  assert.match(nav, /class="visually-hidden">' \+ esc\(label\)/);
  assert.match(nav, /aria-current="page"/);
  assert.match(nav, /aria-controls="modulesPanel"/);
});

test('central action toggles the sheet and the dock stays above it', () => {
  assert.match(SHELL, /fab\.addEventListener\('click', \(\) => \{ if \(sheet\.hidden\) open\(\); else close\(\); \}\)/);
  assert.match(CSS, /body\.sheet-open \.bottom-nav \{ z-index: 81; \}/);
});
