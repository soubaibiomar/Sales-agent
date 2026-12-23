/**
 * Role-aware UI (control 05): what a sales rep sees after analytics, observability and subscription
 * routes started to answer 403. The real page scripts run here against a small fake DOM.
 * Hiding is only presentation; tests/security/test_control05_*.py prove the server refuses.
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';

const ROOT = path.resolve(import.meta.dirname, '..', '..');
const JS = (...p) => fs.readFileSync(path.join(ROOT, 'src', 'frontend', 'js', ...p), 'utf8');
const REP = ['catalog:read', 'quotes:read', 'orders:read', 'crm:read', 'support:read', 'ai:rag'];
const ADMIN = [...REP, 'analytics:read', 'observability:read', 'tenant:read', 'quotes:approve', 'procurement:read',
  'workflows:read', 'notifications:manage', 'integrations:manage', 'voice:copilot'];
const RESTRICTED = ['analytics_dashboard.html', 'ai_operations_dashboard.html', 'voice_observability.html',
  'workflow_reliability_dashboard.html', 'release_console.html', 'saas_admin_dashboard.html', 'approvals.html',
  'procurement.html', 'workflows.html', 'notifications.html', 'integrations.html', 'voice_copilot.html'];

const jwt = (claims) => 'h.' + Buffer.from(JSON.stringify(claims)).toString('base64url') + '.s';

class Node {}

/** Any-tag element: enough for the page scripts, and everything written to it can be read back. */
function element(tag = 'div') {
  const el = {
    tagName: tag, hidden: false, html: '', text: '', value: '30', children: [], attrs: {}, listeners: {}, style: {}, className: '',
    classList: { add() {}, remove() {}, toggle() {}, contains: () => false },
    set innerHTML(v) { this.html = v; this.children = []; }, get innerHTML() { return this.html; },
    set textContent(v) { this.text = v; this.children = []; this.html = ''; }, get textContent() { return this.text; },
    appendChild(c) { this.children.push(c); return c; }, insertAdjacentHTML() {}, insertBefore(c) { this.children.unshift(c); },
    setAttribute(k, v) { this.attrs[k] = String(v); }, getAttribute(k) { return this.attrs[k] ?? null; },
    addEventListener(ev, fn) { this.listeners[ev] = fn; }, focus() {}, scrollIntoView() {}, contains: () => false, closest: () => null,
    querySelector(sel) { return (this.found ||= {})[sel] ||= element(sel); }, querySelectorAll: () => [],
    all() { return this.html + this.text + this.children.map(c => (c.all ? c.all() : String(c.text ?? ''))).join(''); }
  };
  return Object.setPrototypeOf(el, Node.prototype);
}

function browser({ permissions, page = 'index.html', responses = {}, signedIn = true }) {
  const ids = {}, ready = [], requests = [], panels = [element(), element(), element()], links = [];
  const session = JSON.stringify({ access_token: jwt({ sub: 'u1', roles: ['x'], permissions }), user: { full_name: 'Sara Rep', roles: ['x'] } });
  const nav = element();
  const document = {
    title: 'Selia — Test', readyState: 'complete', activeElement: null, documentElement: { clientWidth: 1200 }, body: element('body'),
    getElementById: (id) => (ids[id] ||= element()), createElement: (t) => element(t), createElementNS: (_, t) => element(t),
    createTextNode: (t) => Object.assign(new Node(), { text: t, all: () => t }),
    querySelector: (s) => (s === '[data-app-nav]' ? nav : s === '.app-container' ? element() : null),
    querySelectorAll: (s) => (s === '[data-panel]' ? panels : s === '.content-wrapper a[href]' ? links : []),
    addEventListener: (ev, fn) => { if (ev === 'DOMContentLoaded') ready.push(fn); }, dispatchEvent() {}
  };
  const win = {
    document, Node, URL, Headers, Promise, console, setTimeout, clearTimeout, Date, Math, atob, escape, decodeURIComponent, encodeURIComponent,
    location: { pathname: '/app/' + page, search: '', href: '' }, scrollY: 0, addEventListener() {}, CustomEvent: class {},
    sessionStorage: { getItem: () => (signedIn ? session : null), setItem() {}, removeItem() {} },
    fetch: async (url) => {
      requests.push(url);
      const hit = Object.keys(responses).find(k => url.startsWith(k));
      const [status, body] = hit ? responses[hit] : [200, []];
      return { ok: status < 400, status, json: async () => body };
    }
  };
  win.window = win;
  vm.createContext(win);
  for (const f of ['api_client.js', 'data_views.js']) vm.runInContext(JS(f), win);
  return {
    win, nav, ids, panels, links, requests, body: document.body, $: document.getElementById,
    run(...p) { vm.runInContext(JS(...p), win); }, ready() { ready.forEach(fn => fn()); },
    settle: () => new Promise(r => setTimeout(r, 20))
  };
}

const hrefs = (html) => [...html.matchAll(/href="([^"]+)"/g)].map(m => m[1]);

function shell(permissions, extra = {}) {
  const b = browser({ permissions, ...extra });
  const link = (href) => { const a = element('a'); a.attrs.href = href; b.links.push(a); return a; };
  const approvals = link('approvals.html'), clients = link('clients.html?x=1');
  b.run('app_shell.js'); b.ready();
  const chrome = b.body.children;
  const palette = chrome.find(c => /palette /.test(c.className));
  b.$('paletteTrigger').listeners.click();
  return {
    rail: hrefs(b.nav.innerHTML), more: hrefs(chrome.find(c => c.id === 'modulesPanel').innerHTML),
    dock: hrefs(chrome.find(c => c.className === 'bottom-nav').innerHTML),
    palette: palette.querySelector('ul').innerHTML, approvals, clients
  };
}

test('SalesApi.can reads the permissions of the signed token', () => {
  const can = (permissions, extra) => browser({ permissions, ...extra }).win.SalesApi.can('analytics:read');
  assert.equal(can(REP), false);
  assert.equal(can(ADMIN), true);
  assert.equal(can(['*']), true);
  assert.equal(can(undefined), false, 'a token without permissions grants nothing');
  assert.equal(can(REP, { signedIn: false }), true, 'no readable session yet: nothing is hidden, the server decides');
});

test('a sales rep sees no restricted entry in the rail, modules panel, dock or palette', () => {
  const s = shell(REP);
  for (const page of RESTRICTED) assert.ok(![...s.rail, ...s.more, ...s.dock].includes(page), page);
  for (const label of ['Analyses', 'Fiabilité', 'Approbations', 'Abonnement', 'Intégrations']) assert.ok(!s.palette.includes(label), label);
  for (const page of ['clients.html', 'quotes.html', 'orders.html', 'inbox.html']) assert.ok(s.rail.includes(page), page);
  assert.ok(s.more.includes('catalog.html') && s.palette.includes('Clients'));
  assert.deepEqual(s.dock, ['index.html', 'clients.html', 'quotes.html', 'profile.html'], 'the dock keeps four tabs');
  assert.equal(s.approvals.hidden, true, 'links inside the page follow the same rule');
  assert.equal(s.clients.hidden, false);
});

test('an administrator keeps every entry, in the approved dock order', () => {
  for (const permissions of [ADMIN, ['*']]) {
    const s = shell(permissions);
    for (const page of RESTRICTED) assert.ok([...s.rail, ...s.more].includes(page), page);
    assert.deepEqual(s.dock, ['index.html', 'clients.html', 'analytics_dashboard.html', 'profile.html']);
    assert.ok(s.palette.includes('Analyses') && s.palette.includes('Fiabilité'));
    assert.equal(s.approvals.hidden, false);
  }
});

const SALES = '/api/v1/analytics/sales';
async function home(permissions, responses = {}) {
  const b = browser({ permissions, responses });
  b.run('app_shell.js'); b.run('selia_flagship.js'); b.run('pages', 'index.js');
  await b.settle();
  return { card: b.$('revenueCard'), figure: b.$('revFigure'), chart: b.$('revenueChart'), kpis: b.$('kpis'), asked: b.requests.some(u => u.startsWith(SALES)) };
}

test('the home revenue card is left out for a sales rep and its API is not called', async () => {
  const h = await home(REP);
  assert.equal(h.card.hidden, true);
  assert.equal(h.asked, false);
  assert.equal(h.figure.all(), '', 'no figure, and in particular no 0 MAD');
  assert.ok(h.kpis.children.length >= 4, 'the rest of the dashboard still renders');
});

test('an empty 200 still shows the revenue card; a 403 from the server hides it', async () => {
  const empty = await home(ADMIN, { [SALES]: [200, { revenue_trend: [] }] });
  assert.equal(empty.asked, true);
  assert.equal(empty.card.hidden, false);
  assert.match(empty.figure.all(), /0.*MAD/);
  const refused = await home(ADMIN, { [SALES]: [403, { detail: {} }] });
  assert.equal(refused.card.hidden, true);
  const broken = await home(ADMIN, { [SALES]: [500, null] });
  assert.equal(broken.card.hidden, false, 'an outage is reported, not hidden');
  assert.equal(broken.figure.all(), '—');
});

const OBS = '/api/v1/observability/';
async function reliability(health, alerts, traces) {
  const b = browser({ permissions: ADMIN, page: 'workflow_reliability_dashboard.html',
    responses: { [OBS + 'health']: health, [OBS + 'alerts']: alerts, [OBS + 'traces']: traces } });
  b.run('app_shell.js'); b.run('pages', 'workflow_reliability_dashboard.js');
  await b.settle();
  const kpis = b.$('kpis').innerHTML;
  return { b, kpis, alertCount: (kpis.match(/Alertes ouvertes<\/span><span class="kpi-number">([^<]*)</) || [])[1], panels: b.panels.map(p => p.hidden) };
}
const HEALTH = [200, { status: 'READY', checked_at: new Date().toISOString(), dependencies: { database: { status: 'UP', latency_ms: 1, required: true, rls_enforced: true } } }];

test('403 on the reliability dashboard says "Accès restreint" and never 0 alerts', async () => {
  const no = [403, { detail: { error: 'Access denied.' } }];
  const r = await reliability(no, no, no);
  assert.match(r.kpis, /Accès restreint/);
  assert.match(r.kpis, /role="alert"/);
  assert.doesNotMatch(r.kpis, /Alertes ouvertes|kpi-number/);
  assert.deepEqual(r.panels, [true, true, true], 'the empty tables are hidden');
});

test('an empty 200 on the reliability dashboard shows a real 0', async () => {
  const r = await reliability(HEALTH, [200, { alerts: [] }], [200, { traces: [], count: 0 }]);
  assert.equal(r.alertCount, '0');
  assert.doesNotMatch(r.kpis, /Accès restreint/);
  assert.deepEqual(r.panels, [false, false, false]);
  assert.match(r.b.$('alertRows').innerHTML, /Aucune alerte/);
});

test('an outage shows a dash, not 0 alerts', async () => {
  const r = await reliability([500, null], [500, null], [500, null]);
  assert.equal(r.alertCount, '—');
  assert.match(r.kpis, /Dépendances en panne<\/span><span class="kpi-number">—</);
  assert.doesNotMatch(r.kpis, /Accès restreint/);
  assert.match(r.b.$('alertRows').innerHTML, /erreur 500/);
});
