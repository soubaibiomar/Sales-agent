/* Selia — Clients / CRM (C08 CRM & Sales Pipeline composition, production data only).
 * Sources (tenant + role enforced server-side on every call; nothing cached client-side between visits):
 *   GET  /api/v1/crm/accounts       directory          GET /api/v1/crm/leads          prospects (status, score)
 *   GET  /api/v1/crm/opportunities  per-account deals  GET /api/v1/crm/pipeline       board by stage
 *   GET  /api/v1/orders, /quotes    per-account totals
 *   GET  /api/v1/sales-intel/leads/{id}/next-actions   on explicit request only (rule-based recommendations;
 *        the server records them on the lead; nothing is executed)
 *   POST /api/v1/crm/accounts       account creation (existing form; 403 reported, never bypassed)
 * Temperature = lead qualification score banded with the default playbook thresholds (SeliaFX.tempOf);
 * a NEW lead is "Non évalué". Badges carry a glyph and a text label, never colour alone.
 * Deep links: ?q= (command palette search), ?vue=prospects|pipeline, ?compte=<id>, ?lead=<id>, #nouveau. */
(function () {
  'use strict';
  const V = window.SalesViews, F = window.SeliaFX, UI = window.SalesAI;
  const h = F.h, $ = (id) => document.getElementById(id);
  const PAGE = 10;
  const STAGES = [['DISCOVERY', 'Prospection'], ['QUALIFICATION', 'Qualification'], ['PROPOSAL', 'Proposition'], ['NEGOTIATION', 'Négociation'], ['CLOSED_WON', 'Gagnées']];
  const ACTION_FR = { SCHEDULE_FOLLOW_UP: 'Planifier une relance', PREPARE_QUOTE: 'Préparer un devis', REQUEST_MISSING_INFORMATION: 'Compléter les informations',
    RECOMMEND_ALTERNATIVE: 'Proposer une alternative', ESCALATE_DISCOUNT_REVIEW: 'Soumettre la remise à approbation', TRANSFER_TO_HUMAN: 'Confier à un conseiller',
    UPDATE_OPPORTUNITY: 'Mettre à jour l’opportunité', NO_ACTION: 'Aucune action' };
  let view = 'accounts', page = 1, selected = null;
  const D = { accounts: [], leads: [], opps: [], orders: [], quotes: [], pipeline: null, res: {} };

  const fill = (host, nodes) => { host.textContent = ''; [].concat(nodes).forEach(n => n && host.appendChild(n)); };
  const norm = (v) => String(v || '').normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase();
  const leadName = (l) => [l.first_name, l.last_name].filter(Boolean).join(' ') || l.company_name || 'Prospect';
  const statusOf = (s) => { const t = { ok: 'ok', warn: 'warn', danger: 'bad', info: 'info' }; const m = (V.pill(s).match(/pill-(\w+)/) || [])[1]; return h('span.status.status--' + (t[m] || 'neutral'), { text: V.statusLabel(s) }); };

  // ---------------------------------------------------------------- facets per view
  function setFacet() {
    const sel = $('facet'), opts = view === 'accounts' ? [['all', 'Tous les comptes'], ['CUSTOMER', 'Clients'], ['PROSPECT', 'Comptes prospects'], ['INACTIVE', 'Inactifs']]
      : view === 'leads' ? [['all', 'Toutes températures'], ['hot', 'Chauds'], ['warm', 'Tièdes'], ['cold', 'Froids'], ['unrated', 'Non évalués'], ['optout', 'Disqualifiés']]
      : [['open', 'Étapes ouvertes et gagnées']];
    fill(sel, opts.map(([v, l]) => h('option', { value: v, text: l })));
    sel.disabled = view === 'pipeline';
    $('clientSearch').placeholder = view === 'leads' ? 'Rechercher un prospect, une société…' : view === 'pipeline' ? 'Rechercher une opportunité…' : 'Rechercher par nom, secteur, ville…';
  }

  function rows() {
    const q = norm($('clientSearch').value.trim()), f = $('facet').value;
    if (view === 'accounts') return D.accounts.filter(a => (f === 'all' || (f === 'INACTIVE' ? !a.is_active : a.account_type === f && a.is_active)) &&
      (!q || [a.name, a.industry, a.billing_address, a.phone].some(v => norm(v).indexOf(q) !== -1)));
    return D.leads.filter(l => (f === 'all' || F.tempOf(l) === f) && (!q || [leadName(l), l.company_name, l.email, l.phone, l.source].some(v => norm(v).indexOf(q) !== -1)));
  }

  // ---------------------------------------------------------------- table
  function render() {
    $('splitView').hidden = view === 'pipeline';
    $('kanban').hidden = view !== 'pipeline';
    $('clientCount').textContent = D.res.accounts && D.res.accounts.ok ? F.fmtInt(D.accounts.length) + ' comptes · ' + F.fmtInt(D.leads.length) + ' prospects' : 'données indisponibles';
    if (view === 'pipeline') { renderKanban(); return; }
    const res = view === 'accounts' ? D.res.accounts : D.res.leads;
    const head = $('crmHead'), body = $('crmRows');
    $('tableCaption').textContent = view === 'accounts' ? 'Comptes clients' : 'Prospects et température';
    fill(head, h('tr', (view === 'accounts'
      ? [['Compte'], ['Secteur', 'c-hide'], ['Ville', 'c-hide'], ['Commandé (MAD)', 'num'], ['Opport.', 'num c-hide'], ['Statut'], ['Activité', 'c-hide']]
      : [['Prospect'], ['Température'], ['Score', 'c-hide'], ['Statut', 'c-hide'], ['Source', 'c-hide'], ['Mis à jour', 'c-hide']])
      .map(([t, c]) => h('th', { scope: 'col', class: c || '', text: t }))));
    if (!res || !res.ok) { fill(body, h('tr', h('td', { colspan: 7 }, F.state('error', (view === 'accounts' ? 'Comptes' : 'Prospects') + ' indisponibles', res ? V.errorText(res) : '')))); fill($('pager'), []); return; }
    const all = rows(), pages = Math.max(1, Math.ceil(all.length / PAGE));
    page = Math.min(page, pages);
    if (!all.length) {
      const none = (view === 'accounts' ? D.accounts : D.leads).length === 0;
      fill(body, h('tr', h('td', { colspan: 7 }, F.state('empty', none ? (view === 'accounts' ? 'Aucun compte pour le moment.' : 'Aucun prospect pour le moment.') : 'Aucun résultat.',
        none ? (view === 'accounts' ? 'Créez votre premier client avec « Nouveau client ».' : 'Les prospects issus des appels et formulaires apparaîtront ici.') : 'Modifiez la recherche ou le filtre.'))));
      fill($('pager'), []); return;
    }
    fill(body, all.slice((page - 1) * PAGE, page * PAGE).map(view === 'accounts' ? accountRow : leadRow));
    renderPager(all.length, pages);
  }

  function rowShell(id, kind, cells, label) {
    const tr = h('tr', { 'data-id': id, 'data-kind': kind, 'aria-current': selected && selected.id === id ? 'true' : 'false' }, cells);
    tr.addEventListener('click', (e) => { if (!e.target.closest('button')) select(kind, id); });
    const btn = tr.querySelector('.rowlink'); if (btn) { btn.setAttribute('aria-label', 'Ouvrir la fiche de ' + label); btn.addEventListener('click', () => select(kind, id)); }
    return tr;
  }
  function accountRow(a) {
    const total = D.totals.get(a.id) || 0, openOpps = D.opps.filter(o => o.account_id === a.id && OPEN(o.stage)).length;
    return rowShell(a.id, 'account', [
      h('td', h('span.ent', h('span.avatar' + (a.account_type === 'CUSTOMER' ? '.avatar--dark' : ''), { 'aria-hidden': 'true', text: F.initials(a.name) }),
        h('span', h('button.rowlink', { type: 'button', text: a.name }), h('span.sub', { text: a.phone || a.industry || '—' })))),
      h('td.c-hide', { text: a.industry || '—' }), h('td.c-hide', { text: a.billing_address || '—' }),
      h('td.num', { text: D.res.orders.ok ? (total ? F.mad(total) : '—') : 'n/d' }), h('td.num.c-hide', { text: D.res.opps.ok ? String(openOpps) : 'n/d' }),
      h('td', !a.is_active ? h('span.status.status--neutral', { text: 'Inactif' }) : a.account_type === 'PROSPECT' ? h('span.status.status--warn', { text: 'Prospect' }) : h('span.status.status--ok', { text: 'Client' })),
      h('td.c-hide', { text: V.ago(a.updated_at || a.created_at) })], a.name);
  }
  function leadRow(l) {
    const bar = h('i'); bar.style.width = Math.max(0, Math.min(100, l.score || 0)) + '%';
    return rowShell(l.id, 'lead', [
      h('td', h('span.ent', h('span.avatar', { 'aria-hidden': 'true', text: F.initials(leadName(l)) }),
        h('span', h('button.rowlink', { type: 'button', text: leadName(l) }), h('span.sub', { text: l.company_name && leadName(l) !== l.company_name ? l.company_name : (l.email || l.phone || '—') })))),
      h('td', F.temp(F.tempOf(l))), h('td.c-hide', h('span.score', h('span.score-bar', { 'aria-hidden': 'true' }, bar), String(l.score))),
      h('td.c-hide', statusOf(l.status)), h('td.c-hide', { text: l.source || '—' }), h('td.c-hide', { text: V.ago(l.updated_at) })], leadName(l));
  }
  const OPEN = (s) => ['DISCOVERY', 'QUALIFICATION', 'PROPOSAL', 'NEGOTIATION'].indexOf(s) !== -1;

  function renderPager(total, pages) {
    const from = (page - 1) * PAGE + 1, to = Math.min(total, page * PAGE);
    const btn = (p, label, extra) => h('button', Object.assign({ type: 'button', 'data-page': p, text: label }, extra || {}));
    const btns = [btn(page - 1, '‹', { 'aria-label': 'Page précédente', disabled: page <= 1 })];
    for (let p = 1; p <= pages; p++) {
      if (pages > 7 && p > 1 && p < pages && Math.abs(p - page) > 1) { if (p === 2 || p === pages - 1) btns.push(h('button', { type: 'button', disabled: true, text: '…', 'aria-hidden': 'true' })); continue; }
      btns.push(btn(p, String(p), p === page ? { 'aria-current': 'page' } : null));
    }
    btns.push(btn(page + 1, '›', { 'aria-label': 'Page suivante', disabled: page >= pages }));
    fill($('pager'), [h('span', { text: from + '–' + to + ' sur ' + total }), h('span.btns', btns)]);
  }

  // ---------------------------------------------------------------- pipeline board
  function renderKanban() {
    const host = $('kanban');
    if (!D.pipeline || !D.pipeline.ok) { fill(host, F.state('error', 'Pipeline indisponible', D.pipeline ? V.errorText(D.pipeline) : '')); return; }
    const st = D.pipeline.data.stages || {}, names = new Map(D.accounts.map(a => [a.id, a.name])), q = norm($('clientSearch').value.trim());
    fill(host, STAGES.map(([k, label]) => {
      const list = ((st[k] || {}).opportunities || []).filter(o => !q || norm(o.title).indexOf(q) !== -1 || norm(names.get(o.account_id)).indexOf(q) !== -1);
      return h('div.kan-col', { role: 'region', 'aria-label': label },
        h('h3', h('span', { text: label }), h('span.muted.num', { text: list.length + ' · ' + F.madShort((st[k] || {}).total_cents || 0) + ' MAD' })),
        list.length ? list.map(o => h('article.kan-card.mat-solid', h('strong', { text: o.title }), h('span.muted', { text: names.get(o.account_id) || 'Compte' }),
          h('span.num', { text: V.money(o.amount_cents, o.currency) + ' · ' + o.probability_percent + ' %' }), h('span', F.prov('observed')))) : h('p.muted', { text: 'Aucune opportunité.' }));
    }));
  }

  // ---------------------------------------------------------------- profile
  function select(kind, id) {
    selected = { kind, id };
    document.querySelectorAll('#crmRows tr[data-id]').forEach(tr => tr.setAttribute('aria-current', tr.getAttribute('data-id') === id ? 'true' : 'false'));
    if (kind === 'account') renderAccount(D.accounts.find(a => a.id === id)); else renderLead(D.leads.find(l => l.id === id));
    if (window.matchMedia('(max-width: 1100px)').matches) $('profile').scrollIntoView({ block: 'start', behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' });
  }

  function profileHead(avatar, title, badges) {
    const close = h('button.btn.btn-outline.btn-sm.close', { type: 'button', text: 'Fermer', 'aria-label': 'Fermer la fiche' });
    close.addEventListener('click', clearProfile);
    return h('div.profile-head', h('div.id-row', avatar, h('div', h('p.eyebrow', { text: 'Fiche' }), h('h2.h-2#profileTitle', { text: title })), close), h('div.btn-row', badges));
  }
  function clearProfile() {
    selected = null;
    document.querySelectorAll('#crmRows tr[aria-current="true"]').forEach(tr => tr.setAttribute('aria-current', 'false'));
    fill($('profile'), [h('div.profile-head', h('p.eyebrow', { text: 'Fiche' }), h('h2.h-2#profileTitle', { text: 'Aucune sélection' })),
      h('div.profile-body', F.state('empty', '', 'Sélectionnez une ligne pour afficher la fiche, les opportunités et les liens commerciaux.'))]);
  }

  function renderAccount(a) {
    if (!a) return;
    const opps = D.opps.filter(o => o.account_id === a.id), orders = D.orders.filter(o => o.account_id === a.id && o.status !== 'CANCELLED'), quotes = D.quotes.filter(q => q.account_id === a.id);
    const kv = [['Type', a.account_type === 'CUSTOMER' ? 'Client' : 'Prospect'], ['Secteur', a.industry], ['Téléphone', a.phone], ['ICE', a.tax_identifier], ['Adresse', a.billing_address], ['Site', a.website], ['Créé', V.date(a.created_at)]]
      .filter(([, v]) => v);
    const oppList = !D.res.opps.ok ? F.state('error', 'Opportunités indisponibles', V.errorText(D.res.opps))
      : opps.length ? h('ul.list', opps.slice(0, 6).map(o => h('li', h('div.grow', h('span.title', { text: o.title }), h('span.sub', { text: V.money(o.amount_cents, o.currency) + ' · probabilité ' + o.probability_percent + ' %' })), statusOf(o.stage))))
      : h('p.muted', { text: 'Aucune opportunité pour ce compte.' });
    fill($('profile'), [
      profileHead(h('span.avatar-lg', { 'aria-hidden': 'true', text: F.initials(a.name) }), a.name,
        [a.is_active ? h('span.status.status--' + (a.account_type === 'CUSTOMER' ? 'ok' : 'warn'), { text: a.account_type === 'CUSTOMER' ? 'Client actif' : 'Prospect' }) : h('span.status.status--neutral', { text: 'Inactif' }), F.prov('observed')]),
      h('div.profile-body',
        h('dl.kv', kv.map(([k, v]) => [h('dt', { text: k }), h('dd', { text: v })])),
        h('section', h('h3.eyebrow', { text: 'Activité commerciale' }), h('dl.kv',
          h('dt', { text: 'Commandé' }), h('dd', { text: D.res.orders.ok ? V.money(orders.reduce((n, o) => n + (o.grand_total_cents || 0), 0), 'MAD') + ' · ' + orders.length + ' commande' + (orders.length > 1 ? 's' : '') : 'indisponible' }),
          h('dt', { text: 'Devis' }), h('dd', { text: D.res.quotes.ok ? quotes.length + ' (' + quotes.filter(q => q.status === 'PENDING_APPROVAL').length + ' en approbation)' : 'indisponible' }))),
        h('section', h('h3.eyebrow', { text: 'Opportunités' }), oppList),
        h('section', h('h3.eyebrow', { text: 'Liens commerciaux' }), h('div.btn-row',
          h('a.btn.btn-primary.btn-sm', { href: 'quote_builder.html', text: 'Créer un devis' }), h('a.btn.btn-outline.btn-sm', { href: 'quotes.html', text: 'Devis' }),
          h('a.btn.btn-outline.btn-sm', { href: 'orders.html', text: 'Commandes' }), h('a.btn.btn-outline.btn-sm', { href: 'pipeline.html', text: 'Opportunités' })),
          h('p.muted.chart-note', { text: 'Devis, remises et commandes passent par leurs services et approbations ; cette fiche ne modifie rien.' })))
    ]);
  }

  function renderLead(l) {
    if (!l) return;
    const kind = F.tempOf(l);
    const kv = [['Société', l.company_name], ['E-mail', l.email], ['Téléphone', l.phone], ['Source', l.source], ['Statut', V.statusLabel(l.status)], ['Score', l.score + ' / 100'], ['Mis à jour', V.ago(l.updated_at)]].filter(([, v]) => v);
    const recoHost = h('div');
    const btn = h('button.btn.btn-outline.btn-sm', { type: 'button', text: 'Calculer les prochaines actions' });
    btn.addEventListener('click', () => loadNextActions(l, recoHost, btn));
    fill($('profile'), [
      profileHead(h('span.avatar-lg', { 'aria-hidden': 'true', text: F.initials(leadName(l)) }), leadName(l), [F.temp(kind), F.prov('heuristic')]),
      h('div.profile-body',
        h('dl.kv', kv.map(([k, v]) => [h('dt', { text: k }), h('dd', { text: v })])),
        h('p.muted.chart-note', { text: kind === 'unrated' ? 'Prospect nouveau : aucune conversation analysée, température non évaluée.'
          : 'Température = score de qualification avec les seuils par défaut (chaud ≥ ' + F.HOT_MIN + ', tiède ≥ ' + F.WARM_MIN + ').' }),
        l.notes ? h('section', h('h3.eyebrow', { text: 'Notes' }), h('p', { text: l.notes })) : null,
        h('section', h('h3.eyebrow', { text: 'Meilleures prochaines actions' }), h('p.muted.chart-note', { text: 'Recommandations à base de règles, enregistrées sur la fiche ; aucune n’est exécutée.' }), btn, recoHost))
    ]);
  }

  async function loadNextActions(l, host, btn) {
    btn.disabled = true; fill(host, F.state('loading', 'Calcul en cours…', ''));
    const res = await V.getJson('/api/v1/sales-intel/leads/' + encodeURIComponent(l.id) + '/next-actions');
    btn.disabled = false;
    if (!res.ok) { fill(host, F.state('error', 'Recommandations indisponibles', res.status === 403 ? 'Votre rôle ne permet pas de lire ces recommandations.' : V.errorText(res))); return; }
    const recs = (res.data.recommendations || []).slice(0, 4);
    const sig = res.data.predictive_signals || {}, lead = sig.lead_score;
    fill(host, [
      recs.length ? h('ul.list', recs.map(r => h('li', h('div.grow', h('span.title', { text: ACTION_FR[r.action] || r.action }), h('span.sub', { text: r.explanation || '', lang: 'en', title: r.explanation || '' })),
        h('span.status.status--neutral', { text: 'Priorité ' + r.priority })))) : h('p.muted', { text: 'Aucune recommandation.' }),
      lead ? h('p.muted.chart-note', F.prov('model'), ' ', lead.unavailable ? 'Score prédictif indisponible (' + (lead.reason || 'service MLOps non joignable') + ').'
        : 'Probabilité de gain estimée : ' + Math.round((lead.win_probability || 0) * 100) + ' % (modèle ' + (lead.model_version || '?') + ', entraîné sur données synthétiques).') : null
    ]);
  }

  // ---------------------------------------------------------------- load + create
  async function load() {
    const [acc, leads, opps, pipe, ord, quo] = await Promise.all([V.getJson('/api/v1/crm/accounts?limit=500'), V.getJson('/api/v1/crm/leads?limit=500'),
      V.getJson('/api/v1/crm/opportunities?limit=500'), V.getJson('/api/v1/crm/pipeline'), V.getJson('/api/v1/orders'), V.getJson('/api/v1/quotes?limit=500')]);
    D.res = { accounts: acc, leads, opps, orders: ord, quotes: quo };
    D.accounts = acc.ok ? V.list(acc.data).sort((a, b) => String(a.name).localeCompare(String(b.name), 'fr')) : [];
    D.leads = leads.ok ? V.list(leads.data).sort((a, b) => (F.tempOf(a) === 'unrated') - (F.tempOf(b) === 'unrated') || (b.score || 0) - (a.score || 0)) : [];
    D.opps = opps.ok ? V.list(opps.data) : [];
    D.orders = ord.ok ? V.list(ord.data) : [];
    D.quotes = quo.ok ? V.list(quo.data) : [];
    D.pipeline = pipe;
    D.totals = new Map();
    D.orders.filter(o => o.status !== 'CANCELLED' && o.account_id).forEach(o => D.totals.set(o.account_id, (D.totals.get(o.account_id) || 0) + (o.grand_total_cents || 0)));
    render();
    const p = new URLSearchParams(location.search);
    if (p.get('compte') && D.accounts.some(a => a.id === p.get('compte'))) select('account', p.get('compte'));
    if (p.get('lead') && D.leads.some(l => l.id === p.get('lead'))) select('lead', p.get('lead'));
    const m = window.SeliaMotion && window.SeliaMotion.active;
    if (m) m.reveal(document.querySelectorAll('#crmRows tr'));
  }

  async function create(e) {
    e.preventDefault();
    const err = $('clientFormError'), name = $('cName').value.trim();
    if (!name) { err.textContent = 'Le nom du client est obligatoire.'; $('cName').focus(); return; }
    const submit = e.target.querySelector('[type=submit]');
    submit.disabled = true; err.textContent = '';
    const res = await V.getJson('/api/v1/crm/accounts', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name: name, account_type: $('cType').value, industry: $('cIndustry').value.trim() || null,
        phone: $('cPhone').value.trim() || null, tax_identifier: $('cTax').value.trim() || null, billing_address: $('cCity').value.trim() || null })
    });
    submit.disabled = false;
    if (!res.ok) { err.textContent = res.status === 403 ? 'Votre rôle ne permet pas de créer un client.' : 'Création impossible : ' + V.errorText(res); return; }
    $('clientModal').hidden = true; e.target.reset();
    UI.showToast('Client « ' + name + ' » créé.');
    load();
  }

  function setView(v) {
    view = v; page = 1;
    document.querySelectorAll('[data-view]').forEach(b => b.setAttribute('aria-pressed', String(b.getAttribute('data-view') === v)));
    setFacet(); clearProfile(); render();
  }

  function init() {
    const p = new URLSearchParams(location.search);
    if (p.get('q')) $('clientSearch').value = p.get('q');
    const v = p.get('vue') === 'prospects' || p.get('lead') ? 'leads' : p.get('vue') === 'pipeline' ? 'pipeline' : 'accounts';
    view = v;
    document.querySelectorAll('[data-view]').forEach(b => { b.setAttribute('aria-pressed', String(b.getAttribute('data-view') === v)); b.addEventListener('click', () => setView(b.getAttribute('data-view'))); });
    setFacet();
    $('clientSearch').addEventListener('input', () => { page = 1; render(); });
    $('facet').addEventListener('change', () => { page = 1; render(); });
    $('pager').addEventListener('click', (e) => { const b = e.target.closest('[data-page]'); if (b && !b.disabled) { page = Number(b.getAttribute('data-page')); render(); } });
    $('btnNewClient').addEventListener('click', () => UI.openModal('clientModal'));
    $('clientForm').addEventListener('submit', create);
    if (location.hash === '#nouveau') UI.openModal('clientModal');
    window.addEventListener('hashchange', () => { if (location.hash === '#nouveau') UI.openModal('clientModal'); });
    load();
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init); else init();
})();
