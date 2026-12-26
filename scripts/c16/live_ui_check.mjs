/**
 * C16 live check (Phases A and B): the real pages, served by the real API on a real PostgreSQL, in a headless Chromium.
 * One browser, one page, sequential.
 *
 * Usage: PLAYWRIGHT_CORE=<dir of playwright-core> CHROMIUM=<exe> node scripts/c16/live_ui_check.mjs MODE BASE SEED.json OUTDIR
 *   Phase B: MODE = phase_b_desktop | phase_b_mobile | phase_b_rbac | widget | widget_outage (Redis stopped); add scripts/c16/seed_phase_b.py to the seed
 *   MODE = shared | pages_desktop | pages_mobile | mutations | create | rbac  (mutations and create change data: seed again before repeating them)     (seed: scripts/c16/seed_ui_stack.py)
 * Writes OUTDIR/<mode>.json and screenshots; exits 1 if a check fails.
 */
import { createHmac } from 'node:crypto';
import { createRequire } from 'node:module';
import fs from 'node:fs';
import path from 'node:path';
import { serveHarness } from './webchat_embed_server.mjs';

const [mode, base, seedFile, outDir] = process.argv.slice(2);
const seed = JSON.parse(fs.readFileSync(seedFile, 'utf8'));
const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE);
fs.mkdirSync(path.join(outDir, 'screenshots'), { recursive: true });

const FLAGSHIPS = ['index', 'voice_agent', 'voice_copilot', 'clients', 'analytics_dashboard'];
const COMMERCIAL = ['quotes', 'quote_builder', 'approvals', 'orders', 'checkout', 'inbox', 'catalog', 'inventory'];
const PHASE_B = ['agent_workspace', 'ai_governance', 'ai_operations_dashboard', 'integrations', 'invoices', 'logistics', 'mlops_lab', 'notifications', 'pipeline', 'procurement', 'profile',
  'release_console', 'saas_admin_dashboard', 'schedule', 'support', 'voice_observability', 'workflow_reliability_dashboard', 'workflows'];
const VIEWPORTS = { desktop: { width: 1440, height: 900 }, mobile: { width: 390, height: 844 } };
const sleep = (ms) => new Promise(r => setTimeout(r, ms));
const failures = [], report = { mode, base, startedAt: new Date().toISOString(), checks: [], pages: [] };
const check = (name, ok, detail) => { report.checks.push({ name, ok: !!ok, detail }); if (!ok) failures.push(name + ' ' + JSON.stringify(detail ?? '')); };

function totp(secret) {
  const alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567';
  const bits = [...secret.replace(/=+$/, '')].map(c => alphabet.indexOf(c).toString(2).padStart(5, '0')).join('');
  const key = Buffer.from(bits.match(/.{8}/g).map(b => parseInt(b, 2)));
  const step = Buffer.alloc(8); step.writeBigUInt64BE(BigInt(Math.floor(Date.now() / 30000)));
  const h = createHmac('sha1', key).update(step).digest(), o = h[19] & 15;
  return String((h.readUInt32BE(o) & 0x7fffffff) % 1e6).padStart(6, '0');
}

const browser = await chromium.launch({ executablePath: process.env.CHROMIUM, args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader', '--disable-dev-shm-usage'] });
process.on('uncaughtException', async (e) => { for (const f of failures) console.log('FAIL', f.slice(0, 600)); console.log('STOPPED after', report.checks.length, 'checks:', e.message.split('\n').slice(0, 4).join(' | ')); await browser.close(); process.exit(2); });
const events = { console: [], external: [], http: [] };
async function open(options = {}) {
  const context = await browser.newContext({ viewport: VIEWPORTS.desktop, locale: 'fr-FR', serviceWorkers: 'block', ...options });
  const page = await context.newPage(); page.setDefaultTimeout(8000);
  page.on('console', m => { if (m.type() === 'error') events.console.push(m.text() + ' @ ' + (m.location().url || '')); });
  page.on('pageerror', e => events.console.push('pageerror: ' + e.message));
  page.on('request', r => { if (/^(https?|wss?):/.test(r.url()) && new URL(r.url()).host !== new URL(base).host) events.external.push(r.url()); });
  page.on('response', r => { if (r.status() >= 400) events.http.push(r.status() + ' ' + r.request().method() + ' ' + new URL(r.url()).pathname); });
  return page;
}
const take = () => { const e = { console: events.console.splice(0), external: events.external.splice(0), http: events.http.splice(0) }; return e; };

async function login(page, who) {
  const u = seed.users[who];
  await page.goto(base + '/app/login.html');
  await page.fill('#email', u.email); await page.fill('#password', u.password); await page.click('#loginSubmit');
  if (who !== 'rep') {
    await page.waitForSelector('#mfaForm:not([hidden])');
    const enter = async () => { await page.fill('#mfaCode', totp(seed.totp)); const [r] = await Promise.all([page.waitForResponse(x => /\/auth\/.*mfa/.test(x.url())), page.click('#mfaForm button[type=submit]')]); return r.ok(); };
    // A code works once: after an earlier run in the same 30 seconds, wait for the next one.
    if (!await enter()) { await sleep(30500 - Date.now() % 30000); await enter(); }
  }
  await page.waitForURL('**/index.html');
}
const goto = async (page, name, query = '') => { await page.goto(`${base}/app/${name}.html${query}`, { waitUntil: 'load' }); await page.waitForLoadState('networkidle', { timeout: 6000 }).catch(() => {}); await sleep(350); };
const shot = (page, name, fullPage = false) => page.screenshot({ path: path.join(outDir, 'screenshots', name + '.png'), fullPage });

/** Runs in the page: overflow, text contrast on opaque surfaces, blur layers and touch targets. */
const probe = () => {
  const seen = (e) => { const r = e.getBoundingClientRect(), s = getComputedStyle(e); return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none' && +s.opacity > 0; };
  const rgb = (c) => { const m = c.match(/[\d.]+/g); return m ? [+m[0], +m[1], +m[2], m[3] === undefined ? 1 : +m[3]] : [0, 0, 0, 0]; };
  const lum = ([r, g, b]) => [r, g, b].map(v => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; }).reduce((n, v, i) => n + v * [0.2126, 0.7152, 0.0722][i], 0);
  const over = (top, under) => [0, 1, 2].map(i => top[i] * top[3] + under[i] * (1 - top[3])).concat(1);
  const surface = (e) => { const stack = []; for (let n = e; n; n = n.parentElement) { const s = getComputedStyle(n), c = rgb(s.backgroundColor); if (c[3] < 1 && s.backgroundImage !== 'none') return null; stack.push(c); if (c[3] === 1) break; }
    let base = [255, 255, 255, 1]; for (const c of stack.reverse()) base = over(c, base); return base; };
  const main = document.querySelector('main'), low = []; let measured = 0, worst = 99;
  for (const e of main.querySelectorAll('th,td,td *,.kpi-label,.kpi-number,.kpi-sub,.pill,.btn,.chip,h1,h2,label,.cell-sub,p')) {
    if (!seen(e) || e.disabled || e.closest('[aria-hidden=true]') || ![...e.childNodes].some(n => n.nodeType === 3 && n.textContent.trim())) continue;
    const bg = surface(e); if (!bg) continue;
    const s = getComputedStyle(e), fg = over(rgb(s.color), bg), a = lum(fg), b = lum(bg), ratio = (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
    measured++; worst = Math.min(worst, ratio);
    if (ratio < 4.5) low.push(e.textContent.trim().slice(0, 40) + ' ' + ratio.toFixed(2));
  }
  const blurred = [...document.querySelectorAll('*')].filter(e => seen(e) && !['none', ''].includes(getComputedStyle(e).backdropFilter));
  const name = (e) => e.tagName.toLowerCase() + (e.id ? '#' + e.id : '') + '.' + String(e.className.baseVal ?? e.className).trim().split(/\s+/).slice(0, 3).join('.');
  const nested = blurred.filter(e => blurred.some(o => o !== e && o.contains(e))).map(name);
  const w = document.documentElement.clientWidth;
  const scrolled = (e) => { for (let n = e.parentElement; n && n !== main; n = n.parentElement) if (/auto|scroll/.test(getComputedStyle(n).overflowX)) return true; return false; };  // the scroller itself must fit
  const wide = [...main.querySelectorAll('*')].filter(e => seen(e) && e.getBoundingClientRect().right > w + 1 && !e.closest('.table-responsive,.kanban,.chip-row,.px-pills,.visually-hidden') && !scrolled(e)).slice(0, 5).map(name);
  const small = innerWidth < 761 ? [...main.querySelectorAll('button,a.btn,select,input:not([type=checkbox]):not([type=radio])')].filter(e => seen(e) && e.getBoundingClientRect().height < 43.5).map(e => name(e) + ' ' + Math.round(e.getBoundingClientRect().height)) : [];
  return { overflowPx: Math.max(document.documentElement.scrollWidth, document.body.scrollWidth) - w, wide, text: { measured, worst: +worst.toFixed(2), low: low.slice(0, 8) },
    blur: { layers: blurred.map(name), nested, inMain: blurred.filter(e => main.contains(e)).map(name) }, small: small.slice(0, 8) };
};

if (/^(pages|phase_b)_(desktop|mobile)$/.test(mode)) {
  const phaseB = mode.startsWith('phase_b'), solid = phaseB ? [...PHASE_B, 'login', 'quote_view'] : COMMERCIAL;
  const page = await open(); await login(page, 'admin'); take();
  const query = {};
  if (phaseB) {
    // The customer page needs a real signed link. A quote is sent once, so the link is kept in the seed file for the next run.
    if (!seed.quoteLink) {
      const link = await page.evaluate(async (id) => {
        const post = (part, body) => window.SalesApi.fetch(`/api/v1/quotes/${id}/${part}`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
        await post('issue', {}); const r = await post('send', { channel_type: 'EMAIL', recipient_identifier: 'client@example.com' });
        return { status: r.status, body: await r.json() };
      }, seed.quotes.priced.id);
      check('signed quote link issued', link.status === 200, link.status === 200 ? undefined : link); take();
      seed.quoteLink = (link.body.acceptance_path || '').split('.html')[1] || '';
      if (seed.quoteLink) fs.writeFileSync(seedFile, JSON.stringify(seed));
    }
    query.quote_view = seed.quoteLink;
  }
  for (const [vp, size] of Object.entries(VIEWPORTS).filter(([k]) => mode.endsWith(k))) {
    await page.setViewportSize(size);
    for (const name of phaseB ? solid : [...FLAGSHIPS, ...COMMERCIAL]) {
      if (name === 'login') await page.evaluate(() => { sessionStorage.clear(); localStorage.clear(); });
      await goto(page, name, query[name]);
      if (phaseB) check(`${name}@${vp}: this page, fully loaded`, new URL(page.url()).pathname.endsWith(`/${name}.html`) && !/Chargement…|undefined|NaN|\[object/.test(await page.locator('main').innerText()), page.url().split('?')[0]);
      if (name === 'quote_view') check(`quote_view@${vp}: the customer sees the quote and its actions`, /QT-/.test(await page.locator('#quoteDoc').innerText()) && await page.locator('#quoteActions').isVisible());
      const p = await page.evaluate(probe), e = take();
      const sphere = await page.evaluate(() => { const c = [...document.querySelectorAll('canvas')].find(x => x.getContext('webgl2')); if (!c) return null; const g = c.getContext('webgl2'); return { size: [c.width, c.height], glError: g.getError(), lost: g.isContextLost() }; });
      report.pages.push({ page: name, viewport: vp, ...p, ...e, sphere });
      await shot(page, `${name}_${vp}`);
      const at = `${name}@${vp}`;
      // The MLOps bridge is a separate service that this stack does not run: its 503 is expected and reported apart.
      const noBridge = e.console.filter(x => /503/.test(x) && /\/api\/v1\/mlops\//.test(x));
      if (noBridge.length) (report.mlopsBridgeAbsent ||= []).push({ at, notices: noBridge });
      check(`${at}: no console error`, e.console.length === noBridge.length, e.console);
      check(`${at}: no external request`, !e.external.length, e.external);
      check(`${at}: no horizontal overflow`, p.overflowPx <= 0 && !p.wide.length, { px: p.overflowPx, wide: p.wide });
      check(`${at}: text contrast >= 4.5`, p.text.measured > 0 && !p.text.low.length, p.text);
      check(`${at}: no nested blur`, !p.blur.nested.length, p.blur.nested);
      if (solid.includes(name)) check(`${at}: working surface is solid`, !p.blur.inMain.length, p.blur.inMain);
      if (vp === 'mobile') check(`${at}: touch targets >= 44px`, !p.small.length, p.small);
      if (['index', 'voice_agent', 'voice_copilot'].includes(name)) check(`${at}: WebGL2 sphere renders`, sphere && !sphere.lost && sphere.glError === 0, sphere);
    }
  }
}

// Every other page of the app loads the same shared scripts: they must still open cleanly. Nothing is changed or captured.
if (mode === 'shared') {
  const page = await open(); await login(page, 'admin'); take();
  const own = new Set([...FLAGSHIPS, ...COMMERCIAL, 'login']);
  const others = fs.readdirSync('src/frontend').filter(f => f.endsWith('.html')).map(f => f.slice(0, -5)).filter(n => !own.has(n));
  for (const name of others) {
    await page.goto(`${base}/app/${name}.html`, { waitUntil: 'load' }); await sleep(900);
    const px = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth), e = take();
    report.pages.push({ page: name, overflowPx: px, ...e });
    check(`${name}: opens without script error, external request or overflow`, !e.console.some(x => !/^Failed to load resource/.test(x)) && !e.external.length && px <= 0, { px, ...e });
  }
}

if (mode === 'mutations') {
  const page = await open(); await login(page, 'admin');
  const api = (url) => page.evaluate(async (u) => { const r = await window.SalesApi.fetch(u); return { status: r.status, data: await r.json() }; }, url);
  const answered = (part, method = 'POST') => page.waitForResponse(r => r.url().includes(part) && r.request().method() === method);
  const toast = () => page.locator('.toast').last().textContent();
  take();

  // Approvals: one quote approved, one refused, a refund approved; the approver's own requests stay locked.
  await goto(page, 'approvals');
  const row = (body, text) => page.locator(`#${body} tr`, { hasText: text });
  const q = seed.quotes, pending = await api('/api/v1/approvals/pending');
  const idOf = (quote) => pending.data.find(a => a.quote_id === quote.id).id;
  check('own quote is locked', await row('quoteRows', q.own.number).locator('[data-lock]').count() === 2);
  await row('quoteRows', q.own.number).locator('[data-approve]').click({ force: true });  // aria-disabled: a person can still click it
  check('a locked action opens nothing and says why', await page.locator('#approveModal').isHidden(), await toast());
  await shot(page, 'approvals_own_request_locked_desktop');
  await row('quoteRows', q.approve.number).locator('[data-approve]').click();
  await sleep(300); await shot(page, 'approvals_approve_dialog_desktop');
  let [res] = await Promise.all([answered(`/approvals/${idOf(q.approve)}/decide`), page.click('#approveForm button[type=submit]')]);
  check('approve quote', res.status() === 200, { status: res.status(), server: (await api('/api/v1/quotes/' + q.approve.id)).data.status });
  check('approved in the database', (await api('/api/v1/quotes/' + q.approve.id)).data.status === 'APPROVED');
  await row('quoteRows', q.reject.number).locator('[data-reject]').click();
  await page.fill('#rejectReason', 'Marge trop basse pour ce volume');
  [res] = await Promise.all([answered(`/approvals/${idOf(q.reject)}/decide`), page.click('#rejectForm button[type=submit]')]);
  check('refuse quote', res.status() === 200, { status: res.status(), server: (await api('/api/v1/quotes/' + q.reject.id)).data.status });
  check('refund refusal is locked, own refund too', await page.locator(`#refundRows [data-refund="${seed.refunds.own}"][data-lock]`).count() === 1 && await page.locator('#refundRows [data-lock*="refus d’un remboursement"]').count() >= 1);
  await page.locator(`#refundRows [data-refund="${seed.refunds.theirs}"]`).click();
  [res] = await Promise.all([answered(`/refunds/${seed.refunds.theirs}/approve`), page.click('#refundForm button[type=submit]')]);
  const after = (await api('/api/v1/payments/refunds')).data.find(r => r.id === seed.refunds.theirs);
  check('approve refund (payment simulator)', res.status() === 200 && ['COMPLETED', 'PROCESSING'].includes(after.status) && after.can_approve === false, { status: res.status(), server: after.status, approvedBy: after.approved_by_name });
  await sleep(500); await shot(page, 'approvals_after_decisions_desktop');

  // Order drawer and history.
  await goto(page, 'orders');
  await page.locator(`#rows [data-open="${seed.orders.history}"]`).first().click();
  await page.waitForSelector('#orderHistory li'); await sleep(300);
  const history = await page.locator('#orderHistory li').allTextContents();
  check('order history shows the three recorded steps', history.length === 3 && /Youssef Alaoui/.test(history.join()) && /Préparation lancée/.test(history.join()), history);
  const inDrawer = await page.evaluate(probe);
  check('one blur layer at most per stack with the drawer open', !inDrawer.blur.nested.length, inDrawer.blur);
  await shot(page, 'orders_history_drawer_desktop');
  await page.setViewportSize(VIEWPORTS.mobile); await sleep(250); await shot(page, 'orders_history_drawer_mobile');
  check('drawer fits a phone', await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth));
  await page.keyboard.press('Escape'); check('Escape closes the drawer', await page.locator('.px-drawer').count() === 0 || await page.locator('.px-drawer').isHidden());
  await page.setViewportSize(VIEWPORTS.desktop);

  // Inbox: takeover, release, then an injected failure to see the rollback.
  await goto(page, 'inbox');
  const conv = seed.conversations.waiting;
  await page.click(`[data-conv="${conv}"]`); await page.waitForSelector('[data-control=handoff]');
  [res] = await Promise.all([answered(`/conversations/${conv}/handoff`), page.click('[data-control=handoff]')]);
  await page.waitForSelector('[data-control=release]:not([disabled])');
  const state = async () => (await api('/api/v1/inbox/conversations?limit=200')).data.conversations.find(c => c.id === conv);
  let now = await state(); check('takeover', res.status() === 200 && now.status === 'HUMAN_ACTIVE' && now.is_ai_silenced === true, { status: now.status, silenced: now.is_ai_silenced });
  await shot(page, 'inbox_taken_over_desktop');
  [res] = await Promise.all([answered(`/conversations/${conv}/release`), page.click('[data-control=release]')]);
  await page.waitForSelector('[data-control=handoff]:not([disabled])');
  now = await state(); check('release', res.status() === 200 && now.status === 'BOT_ACTIVE' && now.is_ai_silenced === false, { status: now.status, silenced: now.is_ai_silenced });
  const clean = take(); check('no console error, external request or HTTP error during the real mutations', !clean.console.length && !clean.external.length && !clean.http.length, clean);
  await page.route('**/handoff', async r => { await sleep(500); await r.fulfill({ status: 500, contentType: 'application/json', body: '{}' }); });
  await page.click('[data-control=handoff]');
  const optimistic = await page.locator('#threadHead').textContent();
  await page.waitForSelector('[data-control=handoff]:not([disabled])');
  check('injected 500: shown at once, then rolled back with a reason', /Agent humain/.test(optimistic) && /Assistant IA/.test(await page.locator('#threadHead').textContent()) && /impossible/.test(await toast()) && (await state()).status === 'BOT_ACTIVE', { optimistic, toast: await toast() });
  await page.unroute('**/handoff'); take();

}

if (mode === 'create') {
  const page = await open(); await login(page, 'admin'); take(); let res;
  const answered = (part) => page.waitForResponse(r => r.url().includes(part) && r.request().method() === 'POST');
  await goto(page, 'catalog');
  await page.click('#btnNew'); await page.fill('#pSku', 'TA-REU-07'); await page.fill('#pName', 'Table de réunion Souss'); await page.fill('#pPrice', '3250');
  [res] = await Promise.all([answered('/catalog/products'), page.click('#newModalForm button[type=submit]')]);
  await page.locator('#rows tr', { hasText: 'TA-REU-07' }).waitFor(); check('create product', res.status() === 201, res.status());
  await goto(page, 'inventory');
  await page.click('#btnNew'); await page.selectOption('#iWh', { index: await page.locator('#iWh option').count() - 1 }); await page.fill('#iSku', 'TA-REU-07'); await page.fill('#iQty', '12');
  [res] = await Promise.all([answered('/inventory/items'), page.click('#newModalForm button[type=submit]')]);
  await page.locator('#rows tr', { hasText: 'TA-REU-07' }).waitFor(); check('add stock', res.status() === 201, res.status());
  await goto(page, 'quote_builder');
  await page.locator('#qbCustomerBody [data-account]').first().click(); await page.locator('#qbProductBody button').first().click();
  [res] = await Promise.all([answered('/quotes'), page.click('#qbSave')]);
  await page.waitForSelector('#qbIssue:not([disabled])'); [res] = await Promise.all([answered('/issue'), page.click('#qbIssue')]);
  await page.waitForSelector('#qbSend:not([disabled])'); check('create, price and issue a quote', res.status() === 200, await page.locator('#qbError').textContent());
  await shot(page, 'quote_builder_issued_desktop', true);
  const last = take(); check('no console error on catalogue, stock and quote creation', !last.console.length && !last.external.length, last);
}

if (mode === 'rbac') {
  const page = await open(); await login(page, 'rep'); take();
  await goto(page, 'index');
  const home = await page.evaluate(() => ({ text: document.querySelector('main').innerText, nav: [...document.querySelectorAll('nav a')].map(a => a.getAttribute('href')), dock: [...document.querySelectorAll('[data-dock-tab]')].map(e => e.textContent.trim()) }));
  check('rep: no company revenue card', !/chiffre d.affaires|revenu encaissé/i.test(home.text), home.text.slice(0, 200));
  check('rep: no restricted entry', !home.nav.some(h => /approvals|analytics_dashboard|users|audit/.test(h || '')), home.nav);
  await page.setViewportSize(VIEWPORTS.mobile); await sleep(200);
  check('rep: "Devis" replaces "Analyses" in the dock', home.dock.some(t => /Devis/.test(t)) && !home.dock.some(t => /Analyses/.test(t)), home.dock);
  await shot(page, 'rbac_rep_index_mobile'); await page.setViewportSize(VIEWPORTS.desktop);
  await goto(page, 'approvals');
  const denied = await page.locator('main').innerText();
  check('rep: approvals say "Accès restreint", never 0', (denied.match(/Accès restreint/g) || []).length >= 2 && !/\b0 (MAD|demande)/.test(denied), denied.slice(0, 300));
  await shot(page, 'rbac_rep_approvals_desktop');
  await goto(page, 'inventory');
  await shot(page, 'rbac_rep_inventory_desktop');
  check('rep: stock changes are locked with a reason', await page.locator('#btnNew[data-lock]').count() === 1);
  await goto(page, 'quote_builder');
  check('rep: pricing is locked and explained', await page.locator('#qbSave[data-lock]').count() === 1 && await page.locator('#qbReadOnly').isVisible());
  await shot(page, 'rbac_rep_quote_builder_desktop');
  report.expected403 = take();
  check('rep: only refusals (403) were reported', report.expected403.http.every(x => x.startsWith('403')) && report.expected403.console.every(x => /403/.test(x)), report.expected403);

  const calm = await open({ reducedMotion: 'reduce' }); await login(calm, 'rep');
  for (const name of ['index', 'orders', 'inbox']) {
    await calm.goto(`${base}/app/${name}.html`, { waitUntil: 'load' });
    const moved = await calm.evaluate(async () => { const hits = new Set(); const end = performance.now() + 500; while (performance.now() < end) { for (const e of document.querySelectorAll('main *')) if (/translate/.test(e.style.transform)) hits.add(e.className); await new Promise(requestAnimationFrame); } return { reduced: window.SeliaMotion.active.reduced, moved: [...hits] }; });
    check(`reduced motion on ${name}: no movement`, moved.reduced === true && !moved.moved.length, moved);
  }
  await calm.waitForSelector('main'); await shot(calm, 'reduced_motion_inbox_desktop');
}

if (/^phase_b_(desktop|mobile)$/.test(mode)) {
  // The ML service does not run here. This one picture uses invented answers, to check the filled layout only.
  const vp = mode.slice(8), page = await open({ viewport: VIEWPORTS[vp] }); await login(page, 'admin');
  await page.route('**/api/v1/mlops/overview', r => r.fulfill({ json: { champion: { version: 3, algorithm: 'gradient_boosting', test_roc_auc: 0.5, val_roc_auc: 0.5 },
    drift_summary: { overall_drift_alert: true, custom_controls: { max_psi: 0.25 }, evidently: { number_of_drifted_columns: 1, number_of_columns: 9 } }, delayed_evaluation: { labeled_count: 2, accuracy: 0.5, f1: 0.5 },
    training_summary: { comparison: [{ algorithm: 'gradient_boosting', val_roc_auc: 0.5, val_f1: 0.5, val_brier: 0.25 }] },
    recent_predictions: [{ prediction_id: 'exemple-0001', lead_id: 'LEAD-1', feature_source: 'request', model_version: 3, probability: 0.5, latency_ms: 10 }] } }));
  await goto(page, 'mlops_lab'); const p = await page.evaluate(probe);
  check(`mlops_lab@${vp} with invented data: no overflow, readable, solid`, p.overflowPx <= 0 && !p.wide.length && !p.text.low.length && !p.blur.inMain.length, p);
  await shot(page, `mlops_lab_mocked_data_${vp}`, true);
}

if (mode === 'phase_b_rbac') {
  const page = await open(); await login(page, 'rep'); take();
  report.refusedFor = [];
  for (const name of PHASE_B) {
    await goto(page, name);
    if (name === 'profile') await page.click('#tab-equipe');  // the refused list is in this tab
    const text = await page.locator('main').innerText(), e = take(), refused = e.http.filter(x => x.startsWith('403 GET'));
    const zeros = await page.evaluate(() => [...document.querySelectorAll('main .kpi-card')].filter(k => k.getClientRects().length).map(k => k.innerText.replace(/\s+/g, ' ')));
    report.refusedFor.push({ page: name, refused, kpis: zeros });
    check(`rep: ${name} ${refused.length ? 'says "Accès restreint"' : 'is open to the role'}`, refused.length ? /Accès restreint/.test(text) && !/erreur 403|Chargement…/.test(text) : !/Accès restreint/.test(text), { refused, text: text.slice(0, 300) });
    check(`rep: ${name} reports nothing but refusals`, !e.external.length && e.console.every(x => /403/.test(x) || (/503/.test(x) && /mlops/.test(x))), e);
    if (refused.length) await shot(page, `rbac_rep_${name}_desktop`);
  }
  const calm = await open({ reducedMotion: 'reduce' }); await login(calm, 'admin');
  for (const name of ['pipeline', 'support', 'schedule']) {
    await calm.goto(`${base}/app/${name}.html`, { waitUntil: 'load' });
    const moved = await calm.evaluate(async () => { const hits = new Set(); const end = performance.now() + 500; while (performance.now() < end) { for (const e of document.querySelectorAll('main *')) if (/translate/.test(e.style.transform)) hits.add(e.className); await new Promise(requestAnimationFrame); } return { reduced: window.SeliaMotion.active.reduced, moved: [...hits] }; });
    check(`reduced motion on ${name}: no movement`, moved.reduced === true && !moved.moved.length, moved);
  }
}

// A real customer site on its own origin (port 18788, the only one the seeded widgets allow).
if (mode === 'widget' || mode === 'widget_outage') {
  const SEND = '/api/v1/channels/webchat/send', SESSION = '/api/v1/channels/webchat/session';
  const site = (widget, port) => serveHarness({ api: base, widget, port });
  const raw = async (method, route, widget, origin, body) => {
    const r = await fetch(`${base}${route}?widget_id=${widget}`, { method, headers: { Origin: origin, 'Content-Type': 'application/json', ...(method === 'OPTIONS' ? { 'Access-Control-Request-Method': 'POST', 'Access-Control-Request-Headers': 'content-type' } : {}) }, body });
    await r.text(); return { status: r.status, origin: r.headers.get('access-control-allow-origin'), credentials: r.headers.get('access-control-allow-credentials') };
  };
  const visit = async (origin, options) => { const page = await open(options); await page.goto(origin); await page.waitForSelector('selia-webchat .launch'); return page; };
  const write = async (page, text) => { await page.fill('selia-webchat textarea', text); await page.click('selia-webchat button[type=submit]'); };
  const shop = await site(seed.widgets.active, 18788);
  report.origin = shop.origin;

  if (mode === 'widget_outage') {
    const page = await visit(shop.origin); await page.click('selia-webchat .launch'); await write(page, 'Bonjour');
    await page.waitForFunction(() => /indisponible/.test(document.querySelector('selia-webchat').shadowRoot.querySelector('.alert').textContent));
    check('Redis stopped: the visitor reads that the chat is unavailable, and the text is kept', /Non envoyé/.test(await page.locator('selia-webchat .log').innerText()), await page.locator('selia-webchat .alert').innerText());
    check('Redis stopped: the server answers 503, readable by the site', (await raw('POST', SESSION, seed.widgets.active, shop.origin, JSON.stringify({ widget_id: seed.widgets.active }))).status === 503);
    await shot(page, 'widget_redis_down_desktop');
  } else {
    const session = (w) => JSON.stringify({ widget_id: w }), W = seed.widgets, none = (r) => r.origin === null && r.credentials === null;
    const probes = report.cors = {
      allowedPreflight: await raw('OPTIONS', SESSION, W.active, shop.origin), allowedPost: await raw('POST', SESSION, W.active, shop.origin, session(W.active)),
      strangerPreflight: await raw('OPTIONS', SESSION, W.active, 'https://evil.example'), strangerPost: await raw('POST', SESSION, W.active, 'https://evil.example', session(W.active)),
      disabledPreflight: await raw('OPTIONS', SESSION, W.disabled, shop.origin), disabledPost: await raw('POST', SESSION, W.disabled, shop.origin, session(W.disabled)),
      otherRoute: await raw('OPTIONS', '/api/v1/orders', W.active, shop.origin) };
    check('allowed site: exact origin, no credentials', [probes.allowedPreflight, probes.allowedPost].every(r => r.status < 300 && r.origin === shop.origin && r.credentials === null), probes);
    check('unregistered site: refused, no header', none(probes.strangerPreflight) && none(probes.strangerPost) && probes.strangerPost.status === 403, probes);
    check('disabled widget: refused, no header', none(probes.disabledPreflight) && none(probes.disabledPost) && [401, 403].includes(probes.disabledPost.status), probes);
    check('other API routes stay closed to the site', probes.otherRoute.origin === null, probes.otherRoute);

    const page = await visit(shop.origin); take();
    await page.keyboard.press('Tab'); await page.keyboard.press('Enter');
    await page.waitForSelector('selia-webchat .panel:not([hidden])');
    const look = await page.evaluate(() => { const s = document.querySelector('selia-webchat').shadowRoot, b = getComputedStyle(s.querySelector('.launch')), t = getComputedStyle(s.querySelector('textarea')); return { transform: b.transform, border: b.borderStyle, background: b.backgroundColor, font: t.fontSize, spacing: t.letterSpacing, style: t.fontStyle, visible: b.visibility }; });
    check('the hostile CSS of the site does not reach the widget', look.transform === 'none' && !/dotted/.test(look.border) && look.font === '16px' && look.spacing === 'normal' && look.style === 'normal' && look.visible === 'visible', look);
    const attack = '<script>window.__xss=1</script><img src=x onerror="window.__xss=1"> Bonjour, avez-vous la chaise Atlas ? nadia@example.com';
    const [answer] = await Promise.all([page.waitForResponse(r => r.url().includes(SEND) && r.request().method() === 'POST'), write(page, attack)]);
    await page.waitForFunction(() => /Transmis/.test(document.querySelector('selia-webchat').shadowRoot.querySelector('.log').textContent));
    const inert = await page.evaluate(() => ({ xss: window.__xss, nodes: document.querySelector('selia-webchat').shadowRoot.querySelectorAll('.log img, .log script').length, text: document.querySelector('selia-webchat').shadowRoot.querySelector('.msg p').textContent }));
    check('cross-origin message accepted by the real API', answer.status() < 300 && (await answer.allHeaders())['access-control-allow-origin'] === shop.origin, answer.status());
    check('markup is shown as text and never runs', inert.xss === undefined && inert.nodes === 0 && inert.text === attack, inert);
    await shot(page, 'widget_customer_site_desktop');
    check('no console error on the customer site', !take().console.length);

    // An unknown token: one new session, one retry, and the visitor notices nothing.
    await page.evaluate(() => { for (const k of Object.keys(sessionStorage)) if (/selia/i.test(k)) sessionStorage.setItem(k, sessionStorage.getItem(k).replace(/("(?:t|token|session_token)":")[^"]{6}/, '$1AAAAAA')); });
    await page.reload(); await page.waitForSelector('selia-webchat .launch'); await page.click('selia-webchat .launch'); take();
    await write(page, 'Deuxième message'); await page.waitForFunction(() => /Transmis/.test(document.querySelector('selia-webchat').shadowRoot.querySelector('.log').textContent));
    const renewed = take().http; check('401 is followed by a new session and a delivered message', renewed.length === 1 && renewed[0] === `401 POST ${SEND}`, renewed);

    await page.fill('selia-webchat textarea', 'x'.repeat(4001)); await page.click('selia-webchat button[type=submit]');
    check('a message over the limit is refused before sending', /trop long/.test(await page.locator('selia-webchat .alert').innerText()));
    // The server's own limit (20 messages a minute per session), reached for real.
    for (let i = 0; i < 24 && !/beaucoup de messages/.test(await page.locator('selia-webchat .alert').textContent()); i++) {
      await write(page, `Message ${i}`); await page.waitForFunction(() => !/Envoi…/.test(document.querySelector('selia-webchat').shadowRoot.querySelector('.log').textContent));
    }
    check('429 is explained with a countdown', /beaucoup de messages.*Réessayez dans \d+ s/.test(await page.locator('selia-webchat .alert').innerText()), await page.locator('selia-webchat .alert').innerText());
    await shot(page, 'widget_rate_limited_desktop');
    await page.keyboard.press('Escape');
    check('Escape closes the panel and gives the focus back', await page.locator('selia-webchat .panel').isHidden() && await page.evaluate(() => document.querySelector('selia-webchat').shadowRoot.activeElement?.className === 'launch'));

    const phone = await visit(shop.origin, { viewport: VIEWPORTS.mobile }); await phone.click('selia-webchat .launch'); await sleep(300);
    const box = await phone.locator('selia-webchat .panel').boundingBox();
    check('the panel fits a phone', box.x >= 0 && box.x + box.width <= 390 && box.y >= 0 && box.y + box.height <= 844, box);
    await shot(phone, 'widget_customer_site_mobile');

    for (const [label, other] of [['unregistered site', await site(W.active, 18789)], ['disabled widget', null]]) {
      if (!other) shop.close();
      const s = other || await site(W.disabled, 18790), p = await visit(s.origin); await p.click('selia-webchat .launch'); await write(p, 'Bonjour');
      await p.waitForFunction(() => !document.querySelector('selia-webchat').shadowRoot.querySelector('.alert').hidden);
      check(`${label}: nothing is delivered and the visitor is told`, /Non envoyé/.test(await p.locator('selia-webchat .log').innerText()), await p.locator('selia-webchat .alert').innerText());
      s.close();
    }
    take();
    const desk = await open(); await login(desk, 'admin');
    const stored = await desk.evaluate(async () => { const c = (await (await window.SalesApi.fetch('/api/v1/inbox/conversations?limit=200')).json()).conversations; return c.filter(x => /WEB/.test(x.channel_type)).map(x => x.id); });
    const messages = await desk.evaluate(async (ids) => { const all = []; for (const id of ids) { const r = await window.SalesApi.fetch(`/api/v1/inbox/conversations/${id}/timeline`); if (r.ok) all.push(JSON.stringify(await r.json())); } return all.join(); }, stored);
    check('the message reached the tenant inbox', messages.includes('chaise Atlas ? nadia@example.com'), { conversations: stored.length });
  }
  shop.close();
}

await browser.close();
report.failed = failures.length; report.passed = report.checks.length - failures.length;
fs.writeFileSync(path.join(outDir, mode + '.json'), JSON.stringify(report, null, 1));
console.log(`${mode}: ${report.passed}/${report.checks.length} checks passed`);
for (const f of failures) console.log('FAIL', f.slice(0, 600));
process.exit(failures.length ? 1 : 0);
