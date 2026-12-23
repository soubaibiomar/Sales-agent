/* Selia — Tableau de bord (C08 executive composition, production data only).
 * Sources (all tenant-scoped server-side from the authenticated session):
 *   GET /api/v1/analytics/sales?days=365  revenue_trend[] {date, net_revenue_cents, orders_count}  -> hero figure + chart
 *   GET /api/v1/crm/pipeline              stages{STAGE:{count,total_cents,opportunities[]}}       -> river + KPI
 *   GET /api/v1/crm/accounts              accounts                                                -> KPI, activity, names
 *   GET /api/v1/crm/leads                 leads {status, score}                                   -> temperature (heuristic)
 *   GET /api/v1/quotes                    quotes {status, created_at, quote_number}               -> KPI, priorities
 *   GET /api/v1/orders                    orders {status, grand_total_cents, account_id}          -> activity, top clients
 * Trends compare the selected period with the previous one of equal length and are omitted when the previous
 * value is zero or missing. The preview's "recent calls" block is omitted: there is no voice-session list API. */
(function () {
  'use strict';
  const V = window.SalesViews, F = window.SeliaFX, UI = window.SalesAI;
  const h = F.h, $ = (id) => document.getElementById(id);
  const DAY = 86400000;
  const OPEN_QUOTES = ['DRAFT', 'PRICED', 'PENDING_APPROVAL', 'APPROVED', 'ISSUED', 'SENT'];
  const OPEN_STAGES = ['DISCOVERY', 'QUALIFICATION', 'PROPOSAL', 'NEGOTIATION'];
  const RIVER = [['DISCOVERY', 'Prospection'], ['QUALIFICATION', 'Qualification'], ['PROPOSAL', 'Proposition'], ['NEGOTIATION', 'Négociation'], ['CLOSED_WON', 'Gagnées']];
  let d = null;

  const t = (iso) => new Date(iso).getTime();
  const inRange = (iso, a, b) => { const x = t(iso); return x >= a && x < b; };
  const fill = (host, nodes) => { host.textContent = ''; [].concat(nodes).forEach(n => n && host.appendChild(n)); };
  const err = (res, what) => F.state('error', what + ' indisponible', V.errorText(res));

  function period() { const days = Number($('periodSelect').value), now = Date.now(); return { days, a: now - days * DAY, b: now + DAY, p: now - 2 * days * DAY }; }

  function renderHeadline() {
    const bits = [];
    if (d.pipeline.ok) { const n = OPEN_STAGES.reduce((s, k) => s + ((d.pipeline.data.stages || {})[k] || {}).count || 0, 0); bits.push(n + ' opportunité' + (n > 1 ? 's' : '') + ' ouverte' + (n > 1 ? 's' : '')); }
    if (d.quotes.ok) { const n = d.quotes.list.filter(q => q.status === 'PENDING_APPROVAL').length; bits.push(n + ' devis en attente d’approbation'); }
    $('headline').textContent = bits.length ? ' — ' + bits.join(', ') + '.' : '.';
    const today = new Date().toLocaleDateString('fr-FR', { weekday: 'long', day: 'numeric', month: 'long' });
    $('todayLabel').textContent = today.charAt(0).toUpperCase() + today.slice(1) + ' · Tableau de bord commercial';
  }

  // Company revenue needs analytics:read (control 05). Without it the card is left out, not shown as a zero or an error.
  const revenueRefused = () => d.sales.status === 403;

  function renderHero() {
    $('revenueCard').hidden = revenueRefused();
    if (revenueRefused()) return;
    const { days, a, b, p } = period();
    fill($('revProv'), F.prov('observed'));
    if (!d.sales.ok) { $('revFigure').textContent = '—'; fill($('revSub'), []); fill($('revenueChart'), err(d.sales, 'Chiffre d’affaires')); return; }
    const sum = (x, y) => d.sales.list.filter(r => inRange(r.date, x, y)).reduce((n, r) => n + (r.net_revenue_cents || 0), 0);
    const cur = sum(a, b), prev = sum(p, a);
    fill($('revFigure'), [document.createTextNode(F.mad(cur)), h('span.unit', { text: 'MAD' })]);
    const delta = F.deltaBadge(cur, prev, ' vs période précédente');
    fill($('revSub'), [delta, document.createTextNode((delta ? ' ' : '') + 'sur les ' + days + ' derniers jours · commandes payées')]);
    renderChart();
  }

  function renderChart() {
    const host = $('revenueChart'); host.textContent = '';
    if (!d.sales.ok) return;
    const byMonth = $('granularity').value === 'month', now = new Date(), buckets = [];
    if (byMonth) for (let i = 11; i >= 0; i--) { const m = new Date(now.getFullYear(), now.getMonth() - i, 1); buckets.push({ a: m.getTime(), b: new Date(m.getFullYear(), m.getMonth() + 1, 1).getTime(), label: m.toLocaleDateString('fr-FR', { month: 'short' }).replace('.', ''), v: 0 }); }
    else for (let i = 11; i >= 0; i--) { const end = now.getTime() - i * 7 * DAY + DAY; buckets.push({ a: end - 7 * DAY, b: end, label: new Date(end - DAY).toLocaleDateString('fr-FR', { day: '2-digit', month: '2-digit' }), v: 0 }); }
    d.sales.list.forEach(r => { const x = t(r.date); const k = buckets.find(q => x >= q.a && x < q.b); if (k) k.v += r.net_revenue_cents || 0; });
    if (!buckets.some(q => q.v)) { host.appendChild(F.state('empty', 'Aucune vente payée sur 12 ' + (byMonth ? 'mois' : 'semaines') + '.', 'Le graphique apparaîtra dès la première commande payée.')); return; }
    F.area(host, { values: buckets.map(q => q.v / 100), labels: buckets.map(q => q.label.charAt(0).toUpperCase() + q.label.slice(1)), caption: 'Chiffre d’affaires net ' + (byMonth ? 'mensuel' : 'hebdomadaire') + ' (MAD)',
      unit: 'MAD', height: 190, every: 2, fmt: v => F.fmtInt(v) + ' MAD' });
  }

  function renderPriorities() {
    const host = $('priorities'), items = [];
    const names = new Map(d.accounts.list.map(x => [x.id, x.name]));
    if (d.quotes.ok && window.SalesApi.can('quotes:approve')) d.quotes.list.filter(q => q.status === 'PENDING_APPROVAL').slice(0, 2).forEach(q => items.push(
      h('a.reco.mat-smoke', { href: 'approvals.html' }, h('div', F.prov('observed')), h('h3', { text: 'Approuver ou refuser ' + (q.quote_number || 'le devis') }),
        h('p.ev', { text: (names.get(q.account_id) || 'Client') + (q.grand_total_cents ? ' · ' + V.money(q.grand_total_cents, q.currency) : '') + ' · en attente depuis ' + V.ago(q.updated_at || q.created_at) }))));
    if (d.leads.ok) d.leads.list.filter(l => F.tempOf(l) === 'hot' && l.status !== 'CONVERTED').sort((x, y) => y.score - x.score).slice(0, 3 - Math.min(items.length, 2)).forEach(l => items.push(
      h('a.reco.mat-smoke', { href: 'clients.html?vue=prospects&lead=' + encodeURIComponent(l.id) }, h('div', F.prov('heuristic')), h('h3', { text: 'Relancer ' + leadName(l) }),
        h('p.ev', { text: 'Score de qualification ' + l.score + '/100 · ' + V.statusLabel(l.status) + ' · mis à jour ' + V.ago(l.updated_at) }))));
    if (!items.length) {
      const failed = !d.quotes.ok && !d.leads.ok;
      fill(host, failed ? err(d.quotes, 'Priorités') : F.state('empty', 'Rien d’urgent.', 'Aucun devis en attente d’approbation ni prospect chaud non converti.'));
      return;
    }
    fill(host, items);
  }

  function leadName(l) { return [l.first_name, l.last_name].filter(Boolean).join(' ') || l.company_name || 'Prospect'; }

  function renderRiver() {
    const host = $('river');
    if (!d.pipeline.ok) { $('pipeTotal').textContent = ''; fill(host, err(d.pipeline, 'Pipeline')); return; }
    const st = d.pipeline.data.stages || {};
    const segs = RIVER.map(([k, label]) => ({ k, label, count: (st[k] || {}).count || 0, cents: (st[k] || {}).total_cents || 0 }));
    const open = segs.filter(s => s.k !== 'CLOSED_WON').reduce((n, s) => n + s.cents, 0);
    $('pipeTotal').textContent = F.madShort(open) + ' MAD en cours';
    if (!segs.some(s => s.count)) { fill(host, F.state('empty', 'Aucune opportunité.', 'Créez une opportunité depuis la fiche d’un client pour alimenter le pipeline.')); return; }
    const track = h('div.river-track', { 'aria-hidden': 'true' });
    const weight = Math.max.apply(null, segs.map(s => s.cents).concat([1]));
    segs.forEach(s => { const seg = h('div.river-seg', { 'data-stage': s.k, text: String(s.count) }); seg.style.flex = String(Math.max(0.12, (s.cents || 0) / weight + (s.count ? 0.15 : 0.05))); track.appendChild(seg); });
    const legend = h('ul.river-legend', segs.map(s => h('li', h('span.muted', h('span.sw.river-seg', { 'data-stage': s.k }), s.label),
      h('strong', { text: F.madShort(s.cents) + ' MAD' }), h('span.muted', { text: s.count + ' opportunité' + (s.count > 1 ? 's' : '') }))));
    fill(host, [track, legend]);
  }

  function kpiCell(label, value, note, prov, delta) {
    return h('div', h('span.eyebrow', { text: label }), h('span.figure', { text: value }), delta || null, h('span.note', { text: note || '' }), prov);
  }
  function renderKpis() {
    const { a, b, p } = period(), cells = [];
    if (d.accounts.ok) { const acc = d.accounts.list, before = acc.filter(x => t(x.created_at) < a).length, nw = acc.length - before;
      cells.push(kpiCell('Clients', F.fmtInt(acc.length), nw ? '+' + nw + ' sur la période' : 'aucun nouveau sur la période', F.prov('observed'))); }
    else cells.push(kpiCell('Clients', '—', V.errorText(d.accounts), F.prov('observed')));
    if (d.pipeline.ok) { const st = d.pipeline.data.stages || {}, n = OPEN_STAGES.reduce((s, k) => s + ((st[k] || {}).count || 0), 0), v = OPEN_STAGES.reduce((s, k) => s + ((st[k] || {}).total_cents || 0), 0);
      cells.push(kpiCell('Opportunités ouvertes', F.fmtInt(n), F.madShort(v) + ' MAD en jeu', F.prov('observed'))); }
    else cells.push(kpiCell('Opportunités ouvertes', '—', V.errorText(d.pipeline), F.prov('observed')));
    if (d.quotes.ok) { const q = d.quotes.list, open = q.filter(x => OPEN_QUOTES.indexOf(x.status) !== -1).length;
      const cur = q.filter(x => inRange(x.created_at, a, b)).length, prev = q.filter(x => inRange(x.created_at, p, a)).length;
      cells.push(kpiCell('Devis en cours', F.fmtInt(open), cur + ' créé' + (cur > 1 ? 's' : '') + ' sur la période', F.prov('observed'), F.deltaBadge(cur, prev))); }
    else cells.push(kpiCell('Devis en cours', '—', V.errorText(d.quotes), F.prov('observed')));
    if (d.orders.ok) { const live = d.orders.list.filter(o => o.status !== 'CANCELLED'); const cur = live.filter(o => inRange(o.created_at, a, b)).length, prev = live.filter(o => inRange(o.created_at, p, a)).length;
      cells.push(kpiCell('Commandes', F.fmtInt(cur), 'sur la période (hors annulées)', F.prov('observed'), F.deltaBadge(cur, prev))); }
    else cells.push(kpiCell('Commandes', '—', V.errorText(d.orders), F.prov('observed')));
    fill($('kpis'), cells);
  }

  function renderActivity() {
    fill($('actProv'), F.prov('observed'));
    const names = new Map(d.accounts.list.map(x => [x.id, x.name])), items = [];
    if (d.accounts.ok) d.accounts.list.forEach(x => items.push({ t: x.created_at, icon: 'userPlus', title: 'Nouveau ' + (x.account_type === 'PROSPECT' ? 'prospect' : 'client'), sub: x.name, href: 'clients.html?compte=' + encodeURIComponent(x.id) }));
    if (d.orders.ok) d.orders.list.forEach(o => items.push({ t: o.created_at, icon: 'cart', title: 'Commande ' + V.statusLabel(o.status).toLowerCase(), sub: (o.order_number || '') + ' · ' + V.money(o.grand_total_cents, o.currency), href: 'orders.html' }));
    if (d.quotes.ok) d.quotes.list.forEach(q => items.push({ t: q.created_at, icon: 'doc', title: 'Devis ' + V.statusLabel(q.status).toLowerCase(), sub: (q.quote_number || '') + (names.get(q.account_id) ? ' · ' + names.get(q.account_id) : ''), href: 'quotes.html' }));
    items.sort((x, y) => t(y.t) - t(x.t));
    const host = $('activityFeed'); host.textContent = '';
    if (!items.length) { host.appendChild(h('li', F.state(d.accounts.ok || d.orders.ok ? 'empty' : 'error', 'Aucune activité récente.', ''))); return; }
    items.slice(0, 5).forEach(i => {
      const g = h('span.glyph', { 'aria-hidden': 'true' }); g.innerHTML = UI.icon(i.icon, 17); // static icon markup from the shell registry
      host.appendChild(h('li', g, h('div.grow', h('a.title', { href: i.href, text: i.title }), h('span.sub', { text: i.sub })), h('span.when', { text: V.ago(i.t) })));
    });
  }

  function renderTemperature() {
    fill($('tempProv'), F.prov('heuristic'));
    const host = $('tempScale');
    if (!d.leads.ok) { fill(host, err(d.leads, 'Prospects')); $('tempNote').textContent = ''; return; }
    const open = d.leads.list.filter(l => l.status !== 'CONVERTED');
    const counts = { hot: 0, warm: 0, cold: 0, unrated: 0, optout: 0 };
    open.forEach(l => { counts[F.tempOf(l)]++; });
    if (!open.length) { fill(host, F.state('empty', 'Aucun prospect ouvert.', 'Les prospects issus des appels et formulaires apparaîtront ici.')); $('tempNote').textContent = ''; return; }
    const max = Math.max.apply(null, Object.keys(counts).map(k => counts[k]).concat([1]));
    fill(host, h('div.temp-scale', ['hot', 'warm', 'cold', 'unrated', 'optout'].map(k => {
      const bar = h('span.bar-fill'); bar.style.width = (counts[k] / max * 100).toFixed(1) + '%';
      return h('div.temp-row', F.temp(k), h('span.bar-track', { 'aria-hidden': 'true' }, bar), h('span.num', { text: String(counts[k]) }));
    })));
    $('tempNote').textContent = 'Seuils par défaut du playbook : chaud ≥ ' + F.HOT_MIN + ', tiède ≥ ' + F.WARM_MIN + ' sur le score de qualification. Un prospect « Nouveau » n’est pas encore évalué.';
  }

  function renderTop() {
    const host = $('topClients');
    if (!d.orders.ok) { fill(host, err(d.orders, 'Commandes')); return; }
    const names = new Map(d.accounts.list.map(x => [x.id, x.name])), totals = new Map();
    d.orders.list.filter(o => o.status !== 'CANCELLED' && o.account_id).forEach(o => totals.set(o.account_id, (totals.get(o.account_id) || 0) + (o.grand_total_cents || 0)));
    const top = Array.from(totals.entries()).sort((x, y) => y[1] - x[1]).slice(0, 5);
    if (!top.length) { fill(host, F.state('empty', 'Aucune commande enregistrée.', '')); return; }
    host.textContent = '';
    F.bars(host, { caption: 'Montant commandé par client (hors annulations)', items: top.map(([id, c]) => ({ label: names.get(id) || 'Client', value: c, display: F.madShort(c) + ' MAD' })) });
    host.appendChild(h('p.muted.chart-note', F.prov('observed'), ' Total des commandes non annulées, toutes périodes.'));
  }

  function renderAll() { renderHeadline(); renderHero(); renderPriorities(); renderRiver(); renderKpis(); renderActivity(); renderTemperature(); renderTop(); }

  async function load() {
    const mayReadRevenue = window.SalesApi.can('analytics:read');
    const [sales, pipeline, accounts, leads, quotes, orders] = await Promise.all([
      mayReadRevenue ? V.getJson('/api/v1/analytics/sales?currency=MAD&days=365') : { ok: false, status: 403, data: null }, V.getJson('/api/v1/crm/pipeline'), V.getJson('/api/v1/crm/accounts?limit=500'),
      V.getJson('/api/v1/crm/leads?limit=500'), V.getJson('/api/v1/quotes?limit=500'), V.getJson('/api/v1/orders')]);
    sales.list = sales.ok ? V.list(sales.data, 'revenue_trend') : [];
    accounts.list = accounts.ok ? V.list(accounts.data) : [];
    leads.list = leads.ok ? V.list(leads.data) : [];
    quotes.list = quotes.ok ? V.list(quotes.data) : [];
    orders.list = orders.ok ? V.list(orders.data) : [];
    d = { sales, pipeline, accounts, leads, quotes, orders };
    renderAll();
    const m = window.SeliaMotion && window.SeliaMotion.active;
    if (m) m.reveal(document.querySelectorAll('#kpis > div, #priorities .reco'));
  }

  function mountOrb() {
    // Decorative brand orb: Home has no live voice session, so it stays in the idle state (one static frame, no loop).
    const host = $('homeOrb');
    if (!host || !window.SeliaSphereRenderer) return;
    const canvas = document.createElement('canvas'); host.appendChild(canvas);
    window.SeliaSphereRenderer.create(canvas, { state: 'idle', maxDpr: 1.5 });
  }

  function init() {
    $('revenueCard').hidden = !window.SalesApi.can('analytics:read');
    $('kpis').appendChild(F.state('loading', 'Chargement des indicateurs…', ''));
    $('periodSelect').addEventListener('change', () => { if (d) { renderHero(); renderKpis(); } });
    $('granularity').addEventListener('change', () => { if (d) renderChart(); });
    mountOrb();
    load();
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init); else init();
})();
