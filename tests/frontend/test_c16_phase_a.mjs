/**
 * C16 Phase A — commercial pages: the real page scripts run on a small fake DOM and a scripted API.
 * Covers the two new read endpoints, 403 as "Accès restreint", locked actions, MFA on both quote decisions, and the
 * optimistic takeover/release of a conversation with its rollback. Server rules are proven by tests/security/test_c16_*.py.
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';

const ROOT = path.resolve(import.meta.dirname, '..', '..');
const FRONT = (...p) => fs.readFileSync(path.join(ROOT, 'src', 'frontend', ...p), 'utf8');
const COMMERCIAL = ['quotes', 'quote_builder', 'approvals', 'orders', 'checkout', 'inbox', 'catalog', 'inventory'];
const MANAGER = ['quotes:read', 'quotes:create', 'quotes:write', 'quotes:approve', 'refunds:approve', 'orders:read', 'crm:read', 'catalog:read',
  'catalog:write', 'inventory:manage', 'conversations:read', 'conversations:write', 'conversations:handoff', 'ai:copilot'];
const jwt = (claims) => 'h.' + Buffer.from(JSON.stringify(claims)).toString('base64url') + '.s';
const plain = (v) => JSON.parse(JSON.stringify(v)); // objects made inside the vm have another Object.prototype

function element(id) {
  const kids = {};
  return {
    id, hidden: false, disabled: false, value: '', textContent: '', className: '', innerHTML: '', attrs: {}, listeners: {}, children: [], scrollTop: 0, scrollHeight: 0,
    classList: { add() {}, remove() {}, toggle() {}, contains: () => false },
    setAttribute(k, v) { this.attrs[k] = String(v); }, getAttribute(k) { return this.attrs[k] ?? null; }, removeAttribute(k) { delete this.attrs[k]; },
    addEventListener(ev, fn) { (this.listeners[ev] ||= []).push(fn); }, appendChild(c) { this.children.push(c); return c; },
    querySelector(sel) { return (kids[sel] ||= element(sel)); }, querySelectorAll: () => [], closest: () => null, focus() {}, select() {}, scrollIntoView() {}, reset() { this.wasReset = true; }
  };
}

/** target that answers closest('[data-x]') for the given attributes only */
const target = (attrs) => ({
  disabled: false, getAttribute: (k) => attrs[k] ?? null,
  closest(sel) { const k = (sel.match(/^\[([\w-]+)\]$/) || [])[1]; return k && k in attrs ? this : null; }
});

function page(name, { permissions = MANAGER, userId = 'me', mfa = false, api = {}, search = '' } = {}) {
  const ids = {}, docListeners = [], calls = [], toasts = [], opened = [];
  const session = JSON.stringify({ access_token: jwt({ sub: userId, permissions, mfa_verified: mfa }), user: { id: userId, roles: ['x'] } });
  const document = {
    readyState: 'complete', body: element('body'), activeElement: null, getElementById: (id) => (ids[id] ||= element(id)), createElement: (t) => element(t),
    querySelector: () => null, querySelectorAll: () => [], addEventListener: (ev, fn, capture) => docListeners.push([ev, fn, !!capture]), dispatchEvent() {}
  };
  const win = {
    document, URL, URLSearchParams, Headers, Promise, console, setTimeout, clearTimeout, Date, Math, Intl, atob, escape, decodeURIComponent, encodeURIComponent,
    location: { pathname: `/app/${name}.html`, search, href: '', origin: 'http://t' }, addEventListener() {}, matchMedia: () => ({ matches: false }), navigator: {}, CustomEvent: class {},
    sessionStorage: { getItem: () => session, setItem() {}, removeItem() {} },
    fetch: async (url, init = {}) => {
      const method = init.method || 'GET', call = { method, url, body: init.body ? JSON.parse(init.body) : undefined };
      calls.push(call);
      const key = Object.keys(api).filter(k => (method + ' ' + url).startsWith(k)).sort((a, b) => b.length - a.length)[0];
      const [status, data] = key ? await (typeof api[key] === 'function' ? api[key](call) : api[key]) : [200, []];
      return { ok: status < 400, status, json: async () => data };
    }
  };
  win.window = win;
  vm.createContext(win);
  const run = (...p) => vm.runInContext(FRONT('js', ...p), win);
  run('api_client.js'); run('data_views.js');
  win.SalesAI = { icon: () => '', showToast: (t) => toasts.push(t), openModal: (id) => opened.push(id) };
  run('precision.js'); run('list_page.js'); run('pages', name + '.js');
  const $ = document.getElementById;
  return {
    win, $, calls, toasts, opened, docListeners, P: win.SeliaPrecision, V: win.SalesViews,
    async fire(id, ev, tgt) { const e = { target: tgt || $(id), key: '', preventDefault() {}, stopImmediatePropagation() { e.stopped = true; } }; for (const fn of $(id).listeners[ev] || []) await fn(e); await settle(); return e; },
    settle
  };
}
const settle = () => new Promise(r => setTimeout(r, 15));

const QUOTES = { 'GET /api/v1/approvals/pending': [200, [
  { id: 'a1', quote_id: 'q1', quote_version: 2, requested_by_user_id: 'rep', requested_at: '2026-12-20T10:00:00Z' },
  { id: 'a2', quote_id: 'q2', quote_version: 1, requested_by_user_id: 'me', requested_at: '2026-12-21T10:00:00Z' }]],
  'GET /api/v1/quotes': [200, [{ id: 'q1', quote_number: 'Q-1', grand_total_cents: 1200000, currency: 'MAD', approval_reason: "Line 'EC' margin (-0.92%) breaches product margin floor (15.0%); <img src=x>" }, { id: 'q2', quote_number: 'Q-2', grand_total_cents: 5000, currency: 'EUR' }]] };
const refund = (o) => ({ id: 'r1', order_id: 'o1', order_number: 'ORD-1', order_total_cents: 90000, amount_cents: 30000, currency: 'MAD', reason: 'Article cassé', status: 'REQUESTED',
  requested_by_name: 'Sara', approved_by_name: null, is_own_request: false, can_approve: true, created_at: '2026-12-20T10:00:00Z', ...o });

test('every commercial page loads the precision layer in order and stays free of third-party assets', () => {
  for (const p of COMMERCIAL) {
    const html = FRONT(p + '.html');
    assert.match(html, /<main class="content-wrapper px" id="main">/, p);
    assert.ok(html.indexOf('design_system.css') < html.indexOf('selia_precision.css') && html.indexOf('selia_precision.css') < html.indexOf(`css/pages/${p}.css`), p);
    assert.ok(html.indexOf('js/app_shell.js') < html.indexOf('js/precision.js') && html.indexOf('js/precision.js') < html.indexOf(`js/pages/${p}.js`), p);
    assert.doesNotMatch(html, /(src|href)="https?:/, p);
    assert.doesNotMatch(html, /mat-(frost|smoke|liquid)|glass-panel/, `${p}: working surfaces are solid`);
  }
});

test('precision CSS adds no blur of its own and only the drawer frame is glass', () => {
  const css = FRONT('css', 'selia_precision.css');
  assert.doesNotMatch(css, /[^-]backdrop-filter\s*:\s*(?!none)[a-z]+\([^)]*\)[^{]*;/);
  assert.match(css, /@supports not \(backdrop-filter: blur\(1px\)\)/);
  assert.match(css, /\.px-drawer-body \{[^}]*background: var\(--s-surface\)/s);
  assert.deepEqual(FRONT('js', 'precision.js').match(/mat-\w+/g), ['mat-frost']);
});

test('shared motion stays within 120-200 ms and never animates blur', () => {
  const src = FRONT('js', 'motion.js');
  const durations = [...src.matchAll(/duration: ([\d.]+)/g)].map(m => Number(m[1]));
  assert.ok(durations.length >= 8);
  for (const d of durations) assert.ok(d >= 0.12 && d <= 0.2, String(d));
  const animated = new Set([...src.matchAll(/\{([^{}]*(?:duration|autoAlpha)[^{}]*)/g)].flatMap(m => [...m[1].matchAll(/(\w+):/g)].map(k => k[1])));
  assert.deepEqual([...animated].filter(k => !['autoAlpha', 'x', 'y', 'duration', 'ease', 'stagger', 'clearProps'].includes(k)), []);
});

test('approvals reads both queues and keeps user text escaped', async () => {
  const b = page('approvals', { api: { ...QUOTES, 'GET /api/v1/payments/refunds': [200, [refund()]] } });
  await b.settle();
  assert.ok(b.calls.some(c => c.url === '/api/v1/payments/refunds?limit=200'));
  assert.match(b.$('quoteRows').innerHTML, /EC : marge de -0,92 % sous le minimum du produit \(15 %\) ; &lt;img src=x&gt;/);
  assert.doesNotMatch(b.$('quoteRows').innerHTML, /<img/);
  assert.match(b.$('refundRows').innerHTML, /ORD-1.*Article cassé.*Sara/s);
  assert.match(b.$('kpis').innerHTML, /12\s?000<small>MAD<\/small>.*hors 1 en autre devise/s, 'currencies are never added together');
});

test('own requests are locked with the four-eyes reason, and refusing a refund is honestly unavailable', async () => {
  const b = page('approvals', { api: { ...QUOTES, 'GET /api/v1/payments/refunds': [200, [refund({ id: 'r2', is_own_request: true, can_approve: false })]] } });
  await b.settle();
  const own = b.$('quoteRows').innerHTML.split('<tr>').find(r => r.includes('Q-2'));
  const other = b.$('quoteRows').innerHTML.split('<tr>').find(r => r.includes('Q-1'));
  assert.equal((own.match(/data-lock="Vous êtes à l’origine/g) || []).length, 2);
  assert.doesNotMatch(other, /data-lock/);
  assert.match(b.$('refundRows').innerHTML, /data-refund="r2" aria-disabled="true" data-lock="Vous êtes à l’origine/);
  assert.match(b.$('refundRows').innerHTML, /data-lock="Le refus d’un remboursement n’est pas encore disponible/);
});

test('a refused queue says "Accès restreint" and shows no zero', async () => {
  const b = page('approvals', { api: { ...QUOTES, 'GET /api/v1/payments/refunds': [403, { detail: 'Forbidden' }] } });
  await b.settle();
  assert.match(b.$('refundRows').innerHTML, /Accès restreint/);
  assert.match(b.$('kpis').innerHTML, /Remboursements à valider<\/span><span class="kpi-number"><small>Accès restreint/);
  assert.equal(b.$('refundChips').hidden, true);
  assert.match(b.$('quoteRows').innerHTML, /Q-1/, 'the other queue still works');
});

test('approving and refusing a quote both send the code to /approvals/{id}/decide', async () => {
  const b = page('approvals', { api: { ...QUOTES, 'POST /api/v1/approvals/a1/decide': [200, {}] } });
  await b.settle();
  await b.fire('quoteRows', 'click', target({ 'data-approve': 'a1' }));
  assert.deepEqual(b.opened, ['approveModal']);
  const mfa = (form) => b.$(form).querySelector('[data-mfa] input');
  await b.fire('approveForm', 'submit');
  assert.equal(b.calls.filter(c => c.method === 'POST').length, 0, 'no request without a code');
  mfa('approveForm').value = '123456';
  await b.fire('approveForm', 'submit');
  await b.fire('quoteRows', 'click', target({ 'data-reject': 'a1' }));
  b.$('rejectReason').value = 'Marge trop basse'; mfa('rejectForm').value = '654321';
  await b.fire('rejectForm', 'submit');
  assert.deepEqual(plain(b.calls.filter(c => c.method === 'POST').map(c => [c.url, c.body])), [
    ['/api/v1/approvals/a1/decide', { decision: 'APPROVED', mfa_code: '123456' }],
    ['/api/v1/approvals/a1/decide', { decision: 'REJECTED', reason: 'Marge trop basse', mfa_code: '654321' }]]);
  assert.deepEqual(b.toasts, ['Devis approuvé.', 'Devis refusé.']);
});

test('approving a refund posts to its route and reports the status the server returned', async () => {
  const b = page('approvals', { mfa: true, api: { ...QUOTES, 'GET /api/v1/payments/refunds': [200, [refund()]], 'POST /api/v1/payments/refunds/r1/approve': [200, { status: 'PROCESSING' }] } });
  await b.settle();
  await b.fire('refundRows', 'click', target({ 'data-refund': 'r1' }));
  await b.fire('refundForm', 'submit');
  const post = b.calls.find(c => c.method === 'POST');
  assert.equal(post.url, '/api/v1/payments/refunds/r1/approve');
  assert.deepEqual(plain(post.body), { mfa_code: null }, 'a session already verified is not asked twice');
  assert.match(b.toasts[0], /Statut du remboursement/);
  assert.doesNotMatch(b.toasts[0], /effectué/);
});

test('a 403 on an action names its cause: code, four-eyes rule or role', () => {
  const { V } = page('orders');
  const text = (detail, status = 403) => V.actionError({ status, data: { detail } });
  assert.match(text({ error: 'Step-up MFA verification is mandatory', mfa_required: true }), /Code de vérification/);
  assert.match(text('Step-up MFA verification required to approve financial refunds'), /Code de vérification/);
  assert.match(text('Segregation of duties: a refund cannot be approved by its requester'), /autre personne/);
  assert.match(text('Self-approval is strictly prohibited: quote creator/requester cannot approve'), /autre personne/);
  assert.match(text("Forbidden: Insufficient privileges. Required permission: 'quotes:create'"), /Votre rôle/);
  assert.equal(text('SKU already exists', 409), 'SKU already exists');
  assert.equal(V.actionError({ status: 409, data: {} }, { 409: 'x' }), 'x');
});

const ORDER = { id: 'o1', order_number: 'ORD-1', account_id: 'c1', status: 'PAID', payment_status: 'PAID', currency: 'MAD', created_at: new Date().toISOString(),
  subtotal_cents: 1000, discount_total_cents: 0, tax_total_cents: 200, grand_total_cents: 1200, items: [{ name: 'Chaise', sku: 'CH', quantity: 1, unit_price_cents: 1000, total_cents: 1200 }] };
const HISTORY = { order_id: 'o1', current_status: 'PAID', currency: 'MAD', complete: true, events: [
  { event_type: 'ORDER_CREATED_FROM_QUOTE', from_status: null, to_status: 'PENDING_PAYMENT', actor_name: 'Sara', occurred_at: '2026-12-20T10:00:00Z' },
  { event_type: 'ORDER_STATUS_CHANGED', from_status: 'PENDING_PAYMENT', to_status: 'PAID', actor_name: null, reason: '<b>x</b>', occurred_at: '2026-12-20T11:00:00Z' }] };

test('an order opens with its lines and the recorded history', async () => {
  const b = page('orders', { api: { 'GET /api/v1/orders': [200, [ORDER]], 'GET /api/v1/orders/o1/history': [200, HISTORY] } });
  await b.settle();
  assert.match(b.$('rows').innerHTML, /data-open="o1".*12,00 MAD/s);
  await b.fire('rows', 'click', target({ 'data-open': 'o1' }));
  assert.ok(b.calls.some(c => c.url === '/api/v1/orders/o1/history'));
  assert.match(b.$('pxDrawerBody').innerHTML, /Chaise/);
  const h = b.$('orderHistory').innerHTML;
  assert.match(h, /créée à partir du devis.*Sara.*Paiement en attente → Payée.*&lt;b&gt;x/s);
  assert.doesNotMatch(h, /partiel/);
});

test('an incomplete history is stated, and a refused one is restricted, not empty', async () => {
  const { P } = page('orders');
  assert.match(P.timeline({ ...HISTORY, complete: false }), /Historique partiel.*Payée/);
  assert.match(P.timeline({ ...HISTORY, complete: false, events: [] }), /Aucune étape enregistrée/);
  const b = page('orders', { search: '?commande=o1', api: { 'GET /api/v1/orders': [200, [ORDER]], 'GET /api/v1/orders/o1/history': [403, {}] } });
  await b.settle();
  assert.match(b.$('orderHistory').innerHTML, /Accès restreint/, 'the deep link opens the order');
});

test('order filters use the statuses of the backend state machine', async () => {
  const src = fs.readFileSync(path.join(ROOT, 'src', 'backend', 'domains', 'orders', 'service.py'), 'utf8') + FRONT('js', 'pages', 'orders.js');
  const b = page('orders', { api: { 'GET /api/v1/orders': [200, ['PENDING_PAYMENT', 'PROCESSING', 'FULFILLED', 'REFUNDED', 'CANCELLED'].map((status, i) => ({ ...ORDER, id: 'o' + i, status }))] } });
  await b.settle();
  assert.match(b.$('chips').innerHTML, /À payer \(1\).*En traitement \(1\).*Livrées \(1\).*Remboursées \(1\).*Annulées \(1\)/s);
  for (const gone of ['SHIPPED', 'DELIVERED', 'IN_PREPARATION']) assert.ok(!FRONT('js', 'pages', 'orders.js').includes(gone), gone);
  assert.ok(src.includes('PARTIALLY_FULFILLED'));
});

for (const [name, url] of [['quotes', '/api/v1/quotes'], ['orders', '/api/v1/orders'], ['checkout', '/api/v1/payments/transactions'], ['catalog', '/api/v1/catalog/products'], ['inventory', '/api/v1/inventory/items']]) {
  test(`${name}: a 403 shows "Accès restreint" and no totals`, async () => {
    const b = page(name, { permissions: [], api: { ['GET ' + url]: [403, {}] } });
    await b.settle();
    assert.match(b.$('rows').innerHTML, /Accès restreint/);
    assert.equal(b.$('kpis').hidden, true);
    assert.equal(b.$('chips').hidden, true);
  });
}

test('actions the role lacks stay visible, locked and explained; nothing reaches the page or the network', async () => {
  const b = page('inventory', { permissions: ['catalog:read'] });
  await b.settle();
  for (const id of ['btnNew', 'btnNewWh']) { assert.equal(b.$(id).getAttribute('aria-disabled'), 'true'); assert.match(b.$(id).getAttribute('data-lock'), /pas de le modifier/); }
  const [, guard, capture] = b.docListeners.find(([ev]) => ev === 'click');
  let prevented = false, stopped = false;
  guard({ target: target({ 'data-lock': 'raison' }), preventDefault() { prevented = true; }, stopImmediatePropagation() { stopped = true; } });
  assert.ok(capture && prevented && stopped);
  assert.deepEqual(b.toasts, ['raison']);
  assert.equal(page('inventory').$('btnNew').getAttribute('data-lock'), null, 'a manager is not locked');
  assert.match(page('quote_builder', { permissions: ['quotes:create'] }).$('qbSave').getAttribute('data-lock'), /chiffrer/);
});

const CONV = { id: 'c1', contact_name: 'Nadia', channel_type: 'WEB_CHAT', status: 'HUMAN_PENDING', version: 3, is_ai_silenced: false, assigned_user_id: null, last_message_at: '2026-12-20T10:00:00Z', created_at: '2026-12-20T09:00:00Z' };
const inboxApi = (extra) => ({ 'GET /api/v1/inbox/conversations?': [200, { conversations: [{ ...CONV }] }], 'GET /api/v1/inbox/conversations/c1/timeline': [200, { messages: [] }], ...extra });

test('taking over shows at once, then keeps the server state', async () => {
  let answer;
  const b = page('inbox', { api: inboxApi({ 'POST /api/v1/inbox/conversations/c1/handoff': () => new Promise(r => { answer = r; }) }) });
  await b.settle();
  assert.match(b.$('threadHead').innerHTML, /data-control="handoff".*Prendre la main/);
  assert.match(b.$('waitCount').textContent, /^1 conversation attend/);
  b.fire('threadHead', 'click', target({ 'data-control': 'handoff' }));
  await b.settle();
  assert.match(b.$('threadHead').innerHTML, /Agent humain.*data-control="release" disabled/s, 'shown before the answer, and not clickable twice');
  assert.equal(b.toasts.length, 0, 'success is only announced once confirmed');
  answer([200, { conversation_status: 'HUMAN_ACTIVE', version: 4, is_ai_silenced: true }]);
  await b.settle();
  assert.match(b.$('threadHead').innerHTML, /data-control="release">Rendre à l’assistant IA/);
  assert.match(b.toasts[0], /pris la main/);
  assert.equal(b.calls.filter(c => c.method === 'POST').length, 1);
});

for (const [label, reply, expected] of [['403', [403, { detail: 'Forbidden' }], /rôle/], ['500', [500, {}], /erreur 500/]]) {
  test(`a refused takeover (${label}) is rolled back with its reason`, async () => {
    const b = page('inbox', { api: inboxApi({ 'POST /api/v1/inbox/conversations/c1/handoff': reply }) });
    await b.settle();
    await b.fire('threadHead', 'click', target({ 'data-control': 'handoff' }));
    assert.match(b.$('threadHead').innerHTML, /Attend un agent.*data-control="handoff">Prendre la main/s);
    assert.match(b.$('convList').innerHTML, /Attend un agent/);
    assert.match(b.toasts[0], /^Prise en main impossible/); assert.match(b.toasts[0], expected);
  });
}

test('release goes to its own route; closed conversations and missing permissions lock the control', async () => {
  const api = inboxApi({ 'POST /api/v1/inbox/conversations/c1/release': [200, { conversation_status: 'BOT_ACTIVE', version: 5, is_ai_silenced: false }] });
  api['GET /api/v1/inbox/conversations?'] = [200, { conversations: [{ ...CONV, status: 'HUMAN_ACTIVE' }] }];
  const b = page('inbox', { api });
  await b.settle();
  await b.fire('threadHead', 'click', target({ 'data-control': 'release' }));
  assert.ok(b.calls.some(c => c.url === '/api/v1/inbox/conversations/c1/release'));
  assert.match(b.$('threadHead').innerHTML, /Assistant IA/);
  const closed = page('inbox', { api: { ...api, 'GET /api/v1/inbox/conversations?': [200, { conversations: [{ ...CONV, status: 'CLOSED' }] }] } });
  const reader = page('inbox', { permissions: ['conversations:read'], api });
  await settle();
  assert.match(closed.$('threadHead').innerHTML, /data-lock="Cette conversation est fermée/);
  assert.equal(closed.$('replyInput').disabled, true);
  assert.match(reader.$('threadHead').innerHTML, /data-lock="Votre rôle/);
  assert.equal(reader.$('sendBtn').disabled, true);
});

test('the inbox itself is restricted on a 403', async () => {
  const b = page('inbox', { permissions: [], api: { 'GET /api/v1/inbox/conversations?': [403, {}] } });
  await b.settle();
  assert.match(b.$('inboxDenied').innerHTML, /Accès restreint/);
  assert.equal(b.$('inboxGrid').hidden, true);
});
