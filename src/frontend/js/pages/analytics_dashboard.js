/* Selia — Analyses (C08 executive / predictive composition, production data only).
 * Sources (tenant-scoped server-side):
 *   GET /api/v1/analytics/sales?days=365   revenue_trend[], conversion_funnel{stages[]}, rep_leaderboard[]  (Observé)
 *   GET /api/v1/analytics/forecast         Holt linear trend on the last 60 days, 80 % band, holdout backtest (Sortie de modèle)
 *   GET /api/v1/orders, /crm/accounts, /invoices                                                         (Observé)
 *   GET /api/v1/mlops/overview             champion model / drift, through the authenticated MLOps bridge (Sortie de modèle)
 * Honest gating: no trend without a previous value; no forecast drawn under MIN_HISTORY days of history;
 * every unavailable endpoint renders its own error state. Charts carry a hidden data table for screen readers. */
(function () {
  'use strict';
  const V = window.SalesViews, F = window.SeliaFX;
  const h = F.h, $ = (id) => document.getElementById(id);
  const DAY = 86400000, MIN_HISTORY = 14;
  const FUNNEL_FR = { 'Captured Leads': 'Prospects captés', 'Qualified Leads': 'Prospects qualifiés', 'Quotations Issued': 'Devis émis', 'Quotations Accepted': 'Devis acceptés', 'Closed Won Orders': 'Commandes gagnées' };
  let d = null;
  const fill = (host, nodes) => { host.textContent = ''; [].concat(nodes).forEach(n => n && host.appendChild(n)); };
  const err = (res, what) => F.state('error', what + ' indisponible', V.errorText(res));
  const t = (iso) => new Date(iso).getTime();
  const within = (iso, a, b) => { const x = t(iso); return x >= a && x < b; };
  const pct = (v) => (Math.round((v || 0) * 10) / 10).toLocaleString('fr-FR') + ' %';
  // win_rate_pct is bounded server-side (accepted / decided quotes, 0–100) and null when no quote is decided yet.
  // null must never read as "0 %": it renders as an em-dash with a spoken explanation.
  function winRateView(v) {
    if (typeof v !== 'number' || !Number.isFinite(v)) return { text: '—', label: 'Taux de gain non disponible : aucun devis décidé', note: 'aucun devis décidé' };
    return { text: pct(v), label: 'Taux de gain ' + pct(v), note: null };
  }
  window.SeliaAnalytics = Object.freeze({ winRateView, provenanceNote: (p) => provenanceNote(p) });

  function range() {
    const v = $('rangeSelect').value, now = Date.now();
    if (v === 'year') { const s = new Date(new Date().getFullYear(), 0, 1).getTime(); return { a: s, b: now + DAY, p: s - (now - s), label: 'depuis le 1er janvier' }; }
    const n = Number(v) * DAY; return { a: now - n, b: now + DAY, p: now - 2 * n, label: 'sur ' + v + ' jours' };
  }

  function stat(label, value, note, prov, delta) {
    return h('div', h('span.eyebrow', { text: label }), h('span.figure', { text: value }), delta || null, h('span.muted', { text: note }), prov);
  }

  function renderStats() {
    const { a, b, p, label } = range(), cells = [];
    if (d.sales.ok) {
      const sum = (x, y) => d.trend.filter(r => within(r.date, x, y)).reduce((n, r) => n + (r.net_revenue_cents || 0), 0);
      const cur = sum(a, b);
      cells.push(stat('CA net', F.madShort(cur) + ' MAD', label + ' · commandes payées', F.prov('observed'), F.deltaBadge(cur, p >= Date.now() - 365 * DAY ? sum(p, a) : 0)));
    } else cells.push(stat('CA net', '—', V.errorText(d.sales), F.prov('observed')));
    if (d.orders.ok) {
      const live = d.orders.list.filter(o => o.status !== 'CANCELLED'), cur = live.filter(o => within(o.created_at, a, b)).length, prev = live.filter(o => within(o.created_at, p, a)).length;
      cells.push(stat('Commandes', F.fmtInt(cur), label + ' · hors annulées', F.prov('observed'), F.deltaBadge(cur, prev)));
    } else cells.push(stat('Commandes', '—', V.errorText(d.orders), F.prov('observed')));
    // Quote acceptance (accepted / issued) is a bounded ratio of two counts from the same funnel; the win rate
    // (accepted / decided) is shown with the funnel, where its null state is explained.
    const acc = quoteAcceptance();
    if (acc) cells.push(stat('Acceptation des devis', pct(acc.rate), acc.accepted + ' accepté' + (acc.accepted > 1 ? 's' : '') + ' / ' + acc.issued + ' émis · toutes périodes', F.prov('observed')));
    else cells.push(stat('Acceptation des devis', '—', d.sales.ok ? 'aucun devis émis' : 'entonnoir indisponible', F.prov('observed')));
    if (d.invoices.ok) {
      const unpaid = d.invoices.list.filter(i => !i.paid_at && ['CANCELLED', 'VOID', 'VOIDED', 'CREDITED', 'DRAFT', 'PAID'].indexOf(String(i.status).toUpperCase()) === -1);
      cells.push(stat('Créances', F.madShort(unpaid.reduce((n, i) => n + (i.grand_total_cents || 0), 0)) + ' MAD', unpaid.length + ' facture' + (unpaid.length > 1 ? 's' : '') + ' à encaisser', F.prov('observed')));
    } else cells.push(stat('Créances', '—', V.errorText(d.invoices), F.prov('observed')));
    fill($('stats'), cells);
  }

  function renderForecast() {
    fill($('fcProv'), [F.prov('observed'), document.createTextNode(' '), F.prov('model')]);
    fill($('mdlProv'), F.prov('model'));
    const host = $('forecastChart'), card = $('modelCard');
    if (!d.sales.ok) { fill(host, err(d.sales, 'Historique')); fill(card, []); return; }
    // last 45 days of gross daily revenue (the series the forecast is fitted on), zero-filled
    const days = [], now = new Date(); now.setHours(0, 0, 0, 0);
    const byDate = new Map(d.trend.map(r => [String(r.date).slice(0, 10), r.gross_revenue_cents || 0]));
    for (let i = 44; i >= 0; i--) { const x = new Date(now.getTime() - i * DAY); const k = x.getFullYear() + '-' + String(x.getMonth() + 1).padStart(2, '0') + '-' + String(x.getDate()).padStart(2, '0'); days.push({ k, label: x.toLocaleDateString('fr-FR', { day: '2-digit', month: '2-digit' }), v: (byDate.get(k) || 0) / 100 }); }
    const fc = d.forecast.ok ? d.forecast.data : null;
    const history = fc ? (fc.sample_size_days || 0) : 0;
    // The model forecasts from the last day WITH sales, so its first points can fall on days already observed.
    // Only points after today are drawn: the past is shown as observed fact, never as a prediction.
    const today = days[days.length - 1].k;
    const ahead = fc ? (fc.forecast_points || []).filter(q => String(q.date).slice(0, 10) > today) : [];
    const usable = ahead.length && history >= MIN_HISTORY;
    const band = usable ? { mid: ahead.map(q => q.predicted_revenue_cents / 100), low: ahead.map(q => Math.max(0, q.lower_bound_cents / 100)), high: ahead.map(q => q.upper_bound_cents / 100),
      labels: ahead.map(q => new Date(String(q.date).slice(0, 10) + 'T00:00:00').toLocaleDateString('fr-FR', { day: '2-digit', month: '2-digit' })) } : null;
    host.textContent = '';
    if (!days.some(x => x.v) && !band) host.appendChild(F.state('empty', 'Aucune vente sur 45 jours.', 'Le graphique et la prévision apparaîtront avec les premières commandes payées.'));
    else {
      F.area(host, { values: days.map(x => x.v), labels: days.map(x => x.label), band: band, caption: 'Chiffre d’affaires brut journalier (45 jours) et prévision', unit: 'MAD', height: 210, every: 7, fmt: v => F.fmtInt(v) + ' MAD' });
      host.appendChild(h('ul.chart-legend', h('li', h('span.key', { 'aria-hidden': 'true' }), 'Observé (CA brut payé)'),
        band ? [h('li', h('span.key.key--dash', { 'aria-hidden': 'true' }), 'Prévision du modèle'), h('li', h('span.key.key--band', { 'aria-hidden': 'true' }), 'Intervalle 80 %')] : null));
    }
    if (!d.forecast.ok) host.appendChild(h('p.warning-band', { role: 'status', text: 'Prévision indisponible : ' + V.errorText(d.forecast) }));
    else if (!usable && history >= MIN_HISTORY) host.appendChild(h('p.warning-band', { role: 'status', text: 'Prévision non affichée : aucun point de prévision postérieur à aujourd’hui.' }));
    else if (!usable) host.appendChild(h('p.warning-band', { role: 'status', text: 'Prévision non affichée : ' + history + ' jour' + (history > 1 ? 's' : '') + ' d’historique de ventes, ' + MIN_HISTORY + ' requis pour un ajustement crédible.' }));
    // model card
    if (!fc) { fill(card, err(d.forecast, 'Modèle')); return; }
    const ho = fc.holdout_backtest || {}, fit = fc.in_sample_fit_metrics || fc.backtest_metrics || {};
    const rows = [['Modèle', fc.model_name || '—'], ['Historique', history + ' jour' + (history > 1 ? 's' : '') + ' avec ventes'], ['Horizon', (fc.forecast_points || []).length + ' jours, dont ' + ahead.length + ' à venir'],
      ['Erreur d’ajustement (MAPE)', fit.mape_pct != null ? pct(fit.mape_pct) : '—'],
      ['Test sur période réservée', ho.status === 'OK' ? (fc.is_superior_to_baseline ? 'meilleur que la moyenne mobile' : 'pas meilleur que la moyenne mobile') : 'non réalisé (' + (ho.status || 'historique insuffisant') + ')']];
    fill(card, [h('dl', rows.map(([k, v]) => [h('dt', { text: k }), h('dd', { text: v })])),
      h('p.warning-band', { text: 'Prévision indicative : jamais utilisée pour un prix, un stock ou un engagement client.' })]);
  }

  function quoteAcceptance() {
    const st = (d.sales.ok && d.funnel && d.funnel.stages) || [];
    const get = k => (st.find(x => x.stage === k) || {}).count || 0;
    const issued = get('Quotations Issued'), accepted = get('Quotations Accepted');
    return issued ? { issued, accepted, rate: accepted / issued * 100 } : null;
  }

  function renderFunnel() {
    fill($('funProv'), F.prov('observed'));
    const host = $('funnel');
    if (!d.sales.ok) { fill(host, err(d.sales, 'Entonnoir')); return; }
    const stages = (d.funnel && d.funnel.stages) || [];
    if (!stages.length || !stages[0].count) { fill(host, F.state('empty', 'Aucun prospect enregistré.', 'L’entonnoir se construit à partir des prospects, devis et commandes.')); return; }
    const max = Math.max.apply(null, stages.map(s => s.count).concat([1]));
    const list = h('div.funnel', { role: 'list', 'aria-label': 'Entonnoir de conversion' }, stages.map(s => {
      const bar = h('span.funnel-bar'); bar.style.width = Math.max(1, s.count / max * 100).toFixed(1) + '%';
      return h('div.funnel-row', { role: 'listitem' }, h('span', { text: FUNNEL_FR[s.stage] || s.stage }), h('span', { 'aria-hidden': 'true' }, bar), h('span.num', { text: F.fmtInt(s.count), title: pct(s.step_conversion_pct) + ' de l’étape précédente' }));
    }));
    fill(host, [list, F.srTable('Entonnoir de conversion', ['Étape', 'Nombre', 'Conversion depuis l’étape précédente'], stages.map(s => [FUNNEL_FR[s.stage] || s.stage, F.fmtInt(s.count), pct(s.step_conversion_pct)])),
      h('p.muted.chart-note', { text: 'Qualification ' + pct(d.funnel.qualification_rate_pct) + (quoteAcceptance() ? ' · acceptation des devis ' + pct(quoteAcceptance().rate) : '') + ' · toutes périodes. Les commandes comprennent aussi les ventes sans prospect enregistré.' }),
      winRateLine(d.funnel.win_rate_pct)]);
  }

  function winRateLine(v) {
    const w = winRateView(v);
    return h('p.muted.chart-note', 'Taux de gain (devis acceptés / devis décidés) : ',
      h('strong', { text: w.text, 'aria-hidden': 'true' }), h('span.visually-hidden', { text: w.label }), w.note ? h('span', { 'aria-hidden': 'true', text: ' · ' + w.note }) : null);
  }

  function renderMonthly() {
    fill($('monProv'), F.prov('observed'));
    const host = $('monthlyChart');
    if (!d.sales.ok) { fill(host, err(d.sales, 'Chiffre d’affaires')); return; }
    const now = new Date(), months = [];
    for (let i = 11; i >= 0; i--) { const m = new Date(now.getFullYear(), now.getMonth() - i, 1); months.push({ y: m.getFullYear(), m: m.getMonth(), v: 0, label: m.toLocaleDateString('fr-FR', { month: 'short' }).replace('.', '') }); }
    d.trend.forEach(r => { const x = new Date(r.date); const b = months.find(q => q.y === x.getFullYear() && q.m === x.getMonth()); if (b) b.v += r.net_revenue_cents || 0; });
    host.textContent = '';
    if (!months.some(q => q.v)) { host.appendChild(F.state('empty', 'Aucune vente payée sur 12 mois.', '')); return; }
    F.area(host, { values: months.map(q => q.v / 100), labels: months.map(q => q.label.charAt(0).toUpperCase() + q.label.slice(1)), caption: 'Chiffre d’affaires net mensuel (MAD)', unit: 'MAD', height: 170, every: 2, fmt: v => F.fmtInt(v) + ' MAD' });
  }

  function renderReps() {
    fill($('repProv'), F.prov('observed'));
    const host = $('reps');
    if (!d.sales.ok) { fill(host, err(d.sales, 'Classement')); return; }
    const reps = (d.sales.data.rep_leaderboard || []).filter(r => r.revenue_cents > 0).slice(0, 6);
    host.textContent = '';
    if (!reps.length) { host.appendChild(F.state('empty', 'Aucune vente attribuée à un commercial.', 'Le classement apparaît quand des commandes payées sont rattachées à un commercial.')); return; }
    F.bars(host, { caption: 'Chiffre d’affaires par commercial', items: reps.map(r => ({ label: r.rep_name || 'Commercial', value: r.revenue_cents, display: F.madShort(r.revenue_cents) + ' MAD · ' + r.orders_count + ' cmd' })) });
    host.appendChild(h('p.muted.chart-note', { text: 'Les devis préparés par l’agent IA sont des brouillons soumis à approbation ; aucune vente ne lui est attribuée.' }));
  }

  function renderClients() {
    fill($('cliProv'), F.prov('observed'));
    const host = $('clientBars');
    if (!d.orders.ok) { fill(host, err(d.orders, 'Commandes')); return; }
    const { a, b, label } = range(), by = new Map();
    d.orders.list.filter(o => o.status !== 'CANCELLED' && within(o.created_at, a, b)).forEach(o => by.set(o.account_id || '?', (by.get(o.account_id || '?') || 0) + (o.grand_total_cents || 0)));
    const top = Array.from(by.entries()).sort((x, y) => y[1] - x[1]).slice(0, 6);
    host.textContent = '';
    if (!top.length) { host.appendChild(F.state('empty', 'Aucune commande ' + label + '.', '')); return; }
    F.bars(host, { caption: 'Montant commandé par client ' + label, items: top.map(([id, c]) => ({ label: d.names.get(id) || 'Client', value: c, display: F.madShort(c) + ' MAD' })) });
  }

  function renderMlops() {
    fill($('mlProv'), F.prov('model'));
    const host = $('mlops'), r = d.mlops;
    if (!r.ok) {
      fill(host, F.state(r.status === 403 ? 'empty' : 'error', r.status === 403 ? 'Accès réservé.' : 'Service de modèles indisponible.',
        r.status === 403 ? 'Votre rôle ne permet pas de consulter les modèles prédictifs.' : 'Aucune prédiction n’est affichée tant que le pont MLOps ne répond pas. ' + V.errorText(r)));
      return;
    }
    const c = r.data.champion || {}, dr = r.data.drift_summary || {}, de = r.data.delayed_evaluation || {};
    fill(host, h('div.model-card', h('dl', [
      ['Modèle actif', c.version ? 'v' + c.version + (c.algorithm ? ' · ' + c.algorithm : '') : 'aucun'],
      ['ROC-AUC (test réservé)', c.test_roc_auc != null ? Number(c.test_roc_auc).toFixed(3) : '—'],
      ['Dérive des données', dr.overall_drift_alert ? 'alerte active' : (dr.custom_controls ? 'stable (PSI max ' + Number(dr.custom_controls.max_psi).toFixed(2) + ')' : '—')],
      ['Vérité terrain différée', de.accuracy != null ? pct(de.accuracy * 100) + ' sur ' + (de.labeled_count || 0) + ' cas' : 'en attente']
    ].map(([k, v]) => [h('dt', { text: k }), h('dd', { text: v })])), h('p.warning-band', { text: provenanceNote(r.data.provenance) })));
  }

  // C12: the banner follows the real backing source reported by the bridge (additive `provenance` field); a response
  // without it comes from the legacy synthetic champions.
  function provenanceNote(p) {
    if (p === 'tenant_historical') return 'Modèle entraîné sur l’historique de votre entreprise (test sur période réservée) : signal indicatif, jamais une décision ; effet réel sur la conversion non mesuré.';
    if (p === 'heuristic') return 'Aucun modèle entraîné sur vos données n’est promu : score heuristique transparent, pas une probabilité.';
    return 'Modèles entraînés sur des données synthétiques : signaux indicatifs, jamais une décision.';
  }

  function renderAll() { renderStats(); renderForecast(); renderFunnel(); renderMonthly(); renderReps(); renderClients(); renderMlops(); }

  async function load() {
    fill($('stats'), F.state('loading', 'Chargement des indicateurs…', ''));
    const [sales, forecast, orders, accounts, invoices, mlops] = await Promise.all([
      V.getJson('/api/v1/analytics/sales?currency=MAD&days=365'), V.getJson('/api/v1/analytics/forecast?currency=MAD&periods_ahead=14'),
      V.getJson('/api/v1/orders'), V.getJson('/api/v1/crm/accounts?limit=500'), V.getJson('/api/v1/invoices'), V.getJson('/api/v1/mlops/overview')]);
    orders.list = orders.ok ? V.list(orders.data) : [];
    invoices.list = invoices.ok ? V.list(invoices.data) : [];
    const acc = accounts.ok ? V.list(accounts.data) : [];
    d = { sales, forecast, orders, invoices, mlops, trend: sales.ok ? V.list(sales.data, 'revenue_trend') : [], funnel: sales.ok ? sales.data.conversion_funnel : null, names: new Map(acc.map(x => [x.id, x.name])) };
    renderAll();
  }

  function init() { $('rangeSelect').addEventListener('change', () => { if (d) { renderStats(); renderClients(); } }); load(); }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init); else init();
})();
