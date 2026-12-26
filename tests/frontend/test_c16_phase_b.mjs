/**
 * C16 Phase B: the 20 secondary pages on the solid "precision" layer. The real page scripts run on a small fake
 * DOM against chosen API answers. The rule under test: a refusal or an outage is never shown as an empty list,
 * a zero or an endless "Chargement…". The real browser run is scripts/c16/live_ui_check.mjs.
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';

const ROOT = path.resolve(import.meta.dirname, '..', '..');
const FRONT = (...p) => fs.readFileSync(path.join(ROOT, 'src', 'frontend', ...p), 'utf8').replaceAll('\r\n', '\n');
const SHELL = ['agent_workspace', 'ai_governance', 'ai_operations_dashboard', 'integrations', 'invoices', 'logistics', 'mlops_lab', 'notifications', 'pipeline',
  'procurement', 'profile', 'release_console', 'saas_admin_dashboard', 'schedule', 'support', 'voice_observability', 'workflow_reliability_dashboard', 'workflows'];
const PUBLIC = ['login', 'quote_view'];
const settle = () => new Promise((r) => setTimeout(r, 15));
const jwt = (claims) => 'h.' + Buffer.from(JSON.stringify(claims)).toString('base64url') + '.s';

function element(id) {
  const kids = {};
  return {
    id, hidden: false, disabled: false, value: '', className: '', style: {}, attrs: {}, listeners: {}, children: [], html: null,
    get innerHTML() { return this.html ?? ''; }, set innerHTML(v) { this.html = v; }, get textContent() { return this.html ?? ''; }, set textContent(v) { this.html = String(v); },
    classList: { add() {}, remove() {}, toggle() {}, contains: () => false },
    setAttribute(k, v) { this.attrs[k] = String(v); }, getAttribute(k) { return this.attrs[k] ?? null; }, removeAttribute(k) { delete this.attrs[k]; },
    addEventListener(ev, fn) { (this.listeners[ev] ||= []).push(fn); }, appendChild(c) { this.children.push(c); return c; }, focus() { element.focused = this; }, reset() {},
    querySelector(sel) { return (kids[sel] ||= element(sel)); }, querySelectorAll: () => [], closest: () => null
  };
}

function page(name, { api = {}, otherwise = [200, []], permissions = ['*'], search = '', hash = '', attributes = {} } = {}) {
  const html = FRONT(name + '.html'), ids = {}, calls = [], opened = [], toasts = [];
  const panels = [...html.matchAll(/ data-panel/g)].map((_, i) => element('panel' + i));
  const session = JSON.stringify({ access_token: jwt({ sub: 'me', tenant_id: 'org-1', email: 'me@example.com', permissions }), user: { id: 'me' } });
  const document = {
    readyState: 'complete', body: element('body'), activeElement: null, getElementById: (id) => (ids[id] ||= element(id)), createElement: element, querySelector: () => null,
    querySelectorAll: (sel) => (sel === '[data-panel]' ? panels : attributes[sel] || []), addEventListener() {}, dispatchEvent() {}
  };
  const signedIn = !PUBLIC.includes(name);
  const win = {
    document, URL, URLSearchParams, Headers, Promise, console, setTimeout, clearTimeout, Date, Math, Intl, atob, escape, decodeURIComponent, encodeURIComponent,
    location: { pathname: `/app/${name}.html`, search, hash, href: '', origin: 'http://t', replace(u) { this.went = u; } }, addEventListener() {}, matchMedia: () => ({ matches: false }), navigator: {}, CustomEvent: class {},
    sessionStorage: { getItem: () => (signedIn ? session : null), setItem() {}, removeItem() {} }, open() {},
    fetch: async (url, init = {}) => {
      const call = { method: init.method || 'GET', url, headers: init.headers, body: init.body ? JSON.parse(init.body) : undefined };
      calls.push(call);
      const key = Object.keys(api).filter((k) => (call.method + ' ' + url).startsWith(k)).sort((a, b) => b.length - a.length)[0];
      const [status, data] = key ? api[key] : otherwise;
      return { ok: status < 400, status, json: async () => data };
    }
  };
  win.window = win;
  vm.createContext(win);
  const run = (...p) => vm.runInContext(FRONT('js', ...p), win);
  run('api_client.js'); run('data_views.js');
  win.SalesAI = { icon: () => '', showToast: (t) => toasts.push(t), openModal: (id) => opened.push(id) };
  if (signedIn) { run('precision.js'); run('list_page.js'); }
  run('pages', name + '.js');
  const $ = document.getElementById;
  return { win, html, ids, panels, calls, opened, toasts, $, shown: () => Object.values(ids).filter((e) => !e.hidden).map((e) => e.html ?? '').join('\n'),
    async fire(id, ev, extra = {}) { for (const fn of $(id).listeners[ev] || []) await fn({ target: $(id), preventDefault() {}, ...extra }); await settle(); } };
}
const kpi = (html, label) => (html.match(new RegExp(label + '</span><span class="kpi-number">(.*?)</span>')) || [])[1];
const REFUSED = [403, { detail: { error: 'Access denied.' } }], BROKEN = [500, null];

/** Ids whose "Chargement…" from the page markup is still on screen. */
function stillLoading(b) {
  const inPanels = [...b.html.matchAll(/<(section|div)[^>]* data-panel>[\s\S]*?<\/section>/g)].map((m) => m[0]).join('');
  return [...b.html.matchAll(/id="(\w+)"[^>]*>(?:(?!id=")[\s\S]){0,120}?Chargement/g)].map((m) => m[1])
    .filter((id) => b.$(id).html === null && !(b.panels.length && b.panels.every((p) => p.hidden) && inPanels.includes(`id="${id}"`)));
}

test('the 20 pages load the precision layer in order, with no third-party asset and no glass on working surfaces', () => {
  assert.equal(SHELL.length + PUBLIC.length, 20);
  for (const p of [...SHELL, ...PUBLIC]) {
    const html = FRONT(p + '.html'), at = (s) => { const i = html.indexOf(s); assert.ok(i > 0, `${p}: ${s}`); return i; };
    assert.match(html, /<main class="(content-wrapper px|px login-shell|px public-main)"/, p);
    assert.ok(at('design_system.css') < at('selia_precision.css') && at('selia_precision.css') < at(`css/pages/${p}.css`), p);
    if (SHELL.includes(p)) assert.ok(at('js/app_shell.js') < at('js/precision.js') && at('js/precision.js') < at(`js/pages/${p}.js`), p);
    assert.doesNotMatch(html, /(src|href)="(https?:)?\/\//, p);
    assert.doesNotMatch(html, /mat-(frost|smoke|liquid)|glass-panel| style="(?!width:)/, p);
    assert.doesNotMatch(FRONT('css', 'pages', p + '.css'), /backdrop-filter|@import|url\(|background:\s*rgba|gradient\(/, `${p}: opaque surfaces only`);
  }
});

for (const name of SHELL) {
  test(`${name}: a refusal reads "Accès restreint", never zero, empty or loading`, async () => {
    const b = page(name, { otherwise: REFUSED, permissions: [] });
    await settle();
    const shown = b.shown();
    assert.match(shown, /Accès restreint/);
    assert.doesNotMatch(shown, /kpi-number">\s*0/);
    assert.doesNotMatch(shown, /Aucun|Impossible de charger|indisponibles|erreur 403/);
    assert.deepEqual(stillLoading(b), []);
  });
  test(`${name}: an outage is an error, not a zero or a refusal`, async () => {
    const b = page(name, { otherwise: BROKEN });
    await settle();
    if (name === 'voice_observability') await b.fire('btnBenchmark', 'click');   // nothing is measured until asked
    const shown = b.shown();
    assert.match(shown, /erreur 500/);
    assert.doesNotMatch(shown, /kpi-number">\s*0|Accès restreint/);
    assert.deepEqual(stillLoading(b), []);
  });
}

test('a refused second list is named as such, and its figure is a dash', async () => {
  for (const [name, main, side, rows, label, extra] of [
    ['notifications', '/api/v1/notifications/history', '/api/v1/notifications/templates', 'templateRows', 'Modèles'],
    ['procurement', '/api/v1/procurement/purchase-orders', '/api/v1/procurement/suppliers', 'supplierRows', 'Fournisseurs'],
    ['support', '/api/v1/support/tickets', '/api/v1/support/rmas', 'rmaRows', 'Retours \\(RMA\\)'],
    ['workflows', '/api/v1/workflows/executions', '/api/v1/workflows/automations/rules', 'ruleRows', null]]) {
    const b = page(name, { api: { ['GET ' + side]: REFUSED } }); await settle();
    assert.match(b.$(rows).innerHTML, /Accès restreint/, name);
    if (label) assert.equal(kpi(b.$('kpis').innerHTML, label), '—', name);
    const reversed = page(name, { api: { ['GET ' + main]: REFUSED } }); await settle();
    assert.match(reversed.$('rows').innerHTML, /Accès restreint/, name);
    assert.doesNotMatch(reversed.$(rows).innerHTML, /Accès restreint/, `${name}: the list that is allowed still shows`);
    assert.match(reversed.$(rows).innerHTML, /Aucun/, name);
  }
  const agents = page('agent_workspace', { api: { 'GET /api/v1/agents/activity': REFUSED } }); await settle();
  assert.equal(kpi(agents.$('kpis').innerHTML, 'Activités récentes'), '—');
  assert.match(agents.$('activityRows').innerHTML, /Accès restreint/);
});

test('an allowed but empty answer still shows a real zero', async () => {
  const b = page('support'); await settle();
  assert.equal(kpi(b.$('kpis').innerHTML, 'Retours \\(RMA\\)'), '0');
  assert.equal(b.$('kpis').hidden, false);
});

test('messages held back by the server are counted, with the reason in French', async () => {
  const log = (id, status, error_reason) => ({ id, status, error_reason, channel_type: 'WHATSAPP', recipient_identifier: '+212600000001', created_at: new Date().toISOString() });
  const b = page('notifications', { api: { 'GET /api/v1/notifications/history': [200, [log('1', 'CANCELLED', 'Suppressed: Recipient has Opted out via STOP directive'), log('2', 'FAILED', '<i>x</i>'), log('3', 'DELIVERED')]] } }); await settle();
  assert.equal(kpi(b.$('kpis').innerHTML, 'Non envoyées'), '1');
  assert.match(b.$('rows').innerHTML, /Destinataire désinscrit/);
  assert.match(b.$('rows').innerHTML, /&lt;i&gt;x/);
});

test('without any model call, no latency or error rate is claimed', async () => {
  const run = (total) => page('ai_operations_dashboard', { otherwise: [200, { total_inferences: total, avg_ttft_ms: 0, avg_throughput_tok_s: 0, error_rate_pct: 0 }] });
  const none = run(0), some = run(4); await settle();
  assert.equal(kpi(none.$('kpis').innerHTML, 'Appels au modèle'), '0');
  assert.equal(kpi(none.$('kpis').innerHTML, 'Taux d’erreur'), '—');
  assert.equal(kpi(some.$('kpis').innerHTML, 'Taux d’erreur'), '0 %');
});

test('every agent family the server sends has a French name', () => {
  const sent = new Set([...fs.readFileSync(path.join(ROOT, 'src/ai/agents/registry.py'), 'utf8').matchAll(/role_group="(\w+)"/g)].map((m) => m[1]));
  assert.ok(sent.size >= 5);
  for (const g of sent) assert.match(FRONT('js', 'pages', 'agent_workspace.js'), new RegExp(`\\b${g}: '`), g);
});

test('totals never add currencies together', async () => {
  const inv = (id, cents, currency) => ({ id, invoice_number: id, order_id: 'o', grand_total_cents: cents, currency, issued_at: new Date().toISOString(), due_date: '2099-01-01T00:00:00Z' });
  const b = page('invoices', { api: { 'GET /api/v1/invoices': [200, [inv('F-1', 150000, 'MAD'), inv('F-2', 99900, 'EUR')]] } }); await settle();
  const total = b.$('kpis').innerHTML.split('Montant facturé')[1].split('</article>')[0];
  assert.match(total, /1\s?500<small>MAD/); assert.match(total, /hors 1 en autre devise/);
  assert.match(b.$('rows').innerHTML, /999,00 EUR/);
  const p = page('pipeline', { api: { 'GET /api/v1/crm/opportunities': [200, [{ id: '1', title: '<b>x</b>', stage: 'PROPOSAL', amount_cents: 100000, currency: 'MAD' }, { id: '2', title: 'y', stage: 'PROPOSAL', amount_cents: 700000, currency: 'USD' }]] } }); await settle();
  assert.match(p.$('board').innerHTML, /1\s?000,00 MAD<small>hors 1 en autre devise/);
  assert.match(p.$('board').innerHTML, /&lt;b&gt;x&lt;\/b&gt;/);
});

test('actions the role cannot perform are explained, not offered', async () => {
  const cases = [['ai_governance', 'btnEval', 'ai:manage'], ['ai_governance', 'btnDoc', 'ai:rag'], ['invoices', 'btnNew', 'orders:manage'], ['mlops_lab', 'btnSimDrift', 'ai:manage'], ['notifications', 'btnSend', 'notifications:manage'],
    ['notifications', 'btnOptOut', 'notifications:manage'], ['pipeline', 'btnNewOpp', 'crm:write'], ['pipeline', 'dealSave', 'crm:write'], ['pipeline', 'dealQuote', 'quotes:create'], ['procurement', 'btnNew', 'procurement:manage'],
    ['saas_admin_dashboard', 'btnAdjust', 'saas:manage'], ['schedule', 'btnNewAppt', 'scheduling:manage'], ['support', 'btnNew', 'support:manage'], ['voice_observability', 'btnBenchmark', 'observability:read'], ['workflows', 'btnResume', 'workflows:manage']];
  for (const [name, id, permission] of cases) {
    assert.match(page(name, { permissions: ['crm:read'] }).$(id).attrs['data-lock'] || '', /Votre rôle/, `${name}#${id}`);
    assert.equal(page(name, { permissions: [permission] }).$(id).attrs['data-lock'], undefined, `${name}#${id}`);
    assert.match(FRONT(name + '.html'), new RegExp(`id="${id}"`));
  }
  const alerts = { 'GET /api/v1/observability/alerts': [200, { alerts: [{ id: 'a', title: 'T', severity: 'HIGH', status: 'ACTIVE' }] }], 'GET /api/v1/observability/health': [200, {}], 'GET /api/v1/observability/traces': [200, { traces: [] }] };
  const locked = page('workflow_reliability_dashboard', { api: alerts, permissions: ['observability:read'] }), open = page('workflow_reliability_dashboard', { api: alerts }); await settle();
  assert.equal(locked.$('alertRows').innerHTML.match(/data-lock/g).length, 2);
  assert.doesNotMatch(open.$('alertRows').innerHTML, /data-lock/);
});

test('the #nouveau shortcut respects the same rule, and the form opens on the selected local day', () => {
  for (const [name, modal, permission] of [['pipeline', 'oppModal', 'crm:write'], ['schedule', 'apptModal', 'scheduling:manage']]) {
    assert.deepEqual(page(name, { hash: '#nouveau', permissions: [permission] }).opened, [modal]);
    assert.deepEqual(page(name, { hash: '#nouveau', permissions: [] }).opened, []);
  }
  const d = new Date(), today = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
  assert.equal(page('schedule', { hash: '#nouveau' }).$('aDate').value, today);
  assert.doesNotMatch(FRONT('js', 'pages', 'schedule.js'), /toISOString\(\)\.slice/, 'the UTC day is the day before, after midnight in Morocco');
});

test('invoice dialog says when the orders could not be read', async () => {
  const b = page('invoices', { api: { 'GET /api/v1/orders': REFUSED } });
  await b.fire('btnNew', 'click');
  assert.match(b.$('fOrder').innerHTML, /Accès restreint/);
  assert.doesNotMatch(b.$('fOrder').innerHTML, /Aucune commande/);
});

test('profile tabs follow the keyboard, one tab stop at a time', () => {
  const tabs = ['profil', 'entreprise', 'equipe', 'securite'].map((n) => { const t = element(n); t.attrs['data-tab'] = n; return t; });
  page('profile', { attributes: { '[role="tab"]': tabs } });
  const press = (i, key) => tabs[i].listeners.keydown[0]({ key, preventDefault() {} });
  press(0, 'ArrowLeft');
  assert.equal(element.focused, tabs[3]);
  press(3, 'Home'); press(0, 'ArrowRight');
  assert.deepEqual(tabs.map((t) => [t.attrs['aria-selected'], t.attrs.tabindex]), [['false', '-1'], ['true', '0'], ['false', '-1'], ['false', '-1']]);
});

test('login tells a refusal, a limit and an outage apart from a wrong password', async () => {
  for (const [status, expected] of [[401, /incorrect/], [403, /Accès restreint/], [429, /Trop de tentatives/], [503, /momentanément indisponible/]]) {
    const b = page('login', { otherwise: [status, {}] });
    b.$('email').value = 'a@b.c'; b.$('password').value = 'x';
    await b.fire('loginForm', 'submit');
    assert.match(b.$('loginMessage').textContent, expected, String(status));
  }
});

test('the public quote page names a refused link and hides the decision', async () => {
  const b = page('quote_view', { otherwise: REFUSED, search: '?quote=q&token=t' }); await settle();
  assert.match(b.$('quoteDoc').innerHTML, /Accès restreint/);
  assert.equal(b.$('quoteActions').hidden, true);
});

test('the MLOps page sends JSON, shows the signed-in organisation and explains a stopped service', async () => {
  const b = page('mlops_lab', { api: { 'GET /api/v1/mlops/overview': [200, {}], 'POST /api/v1/mlops/predict/lead': [200, { probability: 0.5 }] } }); await settle();
  assert.equal(b.$('mlopsTenantBadge').textContent, 'org-1');
  assert.match(b.$('mlopsKpis').innerHTML, /Modèle en service<\/span><span class="kpi-number">—/);
  assert.match(b.$('historyRows').innerHTML, /Aucune prédiction/);
  await b.fire('leadScoreForm', 'submit');
  const post = b.calls.find((c) => c.method === 'POST');
  assert.equal(new Headers(post.headers).get('Content-Type'), 'application/json');
  assert.equal(post.body.has_voice_contact, 0);
  const down = page('mlops_lab', { otherwise: [503, { detail: 'x' }] }); await settle();
  assert.match(down.$('mlopsKpis').innerHTML, /n’est pas démarré/);
  assert.ok(down.panels.length === 3 && down.panels.every((p) => p.hidden));
});
