/* Selia — Approbations: the two queues that need a second person.
 *   Quotes   GET /api/v1/approvals/pending         POST /api/v1/approvals/{id}/decide          (quotes:approve)
 *   Refunds  GET /api/v1/payments/refunds          POST /api/v1/payments/refunds/{id}/approve  (refunds:approve)
 * The server enforces the role, the four-eyes rule and the TOTP code; this page only explains them. Both quote decisions
 * need the code (a refusal too). There is no route to refuse a refund, so that action is shown as unavailable. */
(function () {
  'use strict';
  const V = window.SalesViews, L = window.SeliaList, P = window.SeliaPrecision, UI = window.SalesAI;
  const $ = (id) => document.getElementById(id);
  const OWN = 'Vous êtes à l’origine de cette demande : une autre personne doit la valider.';
  const NO_REFUSAL = 'Le refus d’un remboursement n’est pas encore disponible dans Selia. Laissez la demande en attente et prévenez le demandeur.';
  const STALE = { 409: 'Cette demande a déjà été traitée ou le devis a changé. Fermez cette fenêtre : la liste est à jour.' };
  const OPEN_REFUNDS = ['REQUESTED', 'SUBMITTING'];
  let pending = [], quotes = new Map(), names = new Map(), refunds = [], current = null, view = 'open';
  let quotesRes = { ok: false, status: 0 }, refundsRes = { ok: false, status: 0 };

  const failure = (res) => '<tr><td colspan="6" class="data-state">' + (res.status === 403 ? V.restrictedHtml()
    : '<p class="data-state data-state--error" role="alert">' + V.esc(V.errorText(res)) + '</p>') + '</td></tr>';
  const lockIf = (reason) => (reason ? P.lockAttrs(reason) : '');
  const isMine = (a) => { const me = window.SalesApi.user(); return !!me && me.id === a.requested_by_user_id; };

  function renderKpis() {
    const denied = '<small>Accès restreint</small>', cells = [];
    if (quotesRes.ok) {
      const total = V.sumMad(pending.map(a => quotes.get(a.quote_id)).filter(Boolean), 'grand_total_cents');
      const oldest = pending.map(a => a.requested_at).sort()[0];
      cells.push(L.kpi('target', 'terra', 'Devis à valider', pending.length, pending.length ? 'le plus ancien : ' + V.ago(oldest).toLowerCase() : 'rien en attente'),
        L.kpi('chart', 'sand', 'Montant des devis', V.esc(V.amount(total.cents)) + '<small>MAD</small>', total.note));
    } else cells.push(L.kpi('target', 'terra', 'Devis à valider', quotesRes.status === 403 ? denied : '—'));
    if (refundsRes.ok) {
      const open = refunds.filter(r => OPEN_REFUNDS.indexOf(r.status) !== -1), total = V.sumMad(open, 'amount_cents');
      cells.push(L.kpi('doc', '', 'Remboursements à valider', open.length, 'dont ' + open.filter(r => r.is_own_request).length + ' à votre demande'),
        L.kpi('chart', 'sand', 'Montant à rembourser', V.esc(V.amount(total.cents)) + '<small>MAD</small>', total.note));
    } else cells.push(L.kpi('doc', '', 'Remboursements à valider', refundsRes.status === 403 ? denied : '—'));
    $('kpis').innerHTML = cells.join('');
  }

  function renderQuotes() {
    if (!quotesRes.ok) { $('quoteRows').innerHTML = failure(quotesRes); return; }
    if (!pending.length) { V.rowState($('quoteRows'), 6, 'empty', 'Aucun devis en attente. Tous sont dans vos seuils.'); return; }
    $('quoteRows').innerHTML = pending.map(a => {
      const q = quotes.get(a.quote_id) || {}, mine = isMine(a) ? OWN : '';
      return '<tr><td data-label=""><span class="cell-block"><strong>' + V.esc(q.quote_number || 'Devis') + '</strong><span class="cell-sub">' + V.esc(names.get(q.account_id) || 'Client non renseigné') + ' · version ' + V.esc(a.quote_version) + '</span></span></td>' +
        '<td data-label="Motif" class="why-cell">' + V.esc(reasonText(q.approval_reason)) + '</td>' +
        '<td data-label="Marge" class="num">' + (q.margin_percent != null ? V.esc(Number(q.margin_percent).toLocaleString('fr-FR')) + ' %' : '—') + '</td>' +
        '<td data-label="Montant TTC" class="num"><strong>' + V.esc(q.grand_total_cents != null ? V.money(q.grand_total_cents, q.currency) : '—') + '</strong></td>' +
        '<td data-label="Demandé">' + V.esc(V.ago(a.requested_at)) + '</td>' +
        '<td data-label="" class="act-cell"><span class="row-actions"><button type="button" class="btn btn-outline btn-sm" data-reject="' + V.esc(a.id) + '"' + lockIf(mine) + '>Refuser</button>' +
        '<button type="button" class="btn btn-primary btn-sm" data-approve="' + V.esc(a.id) + '"' + lockIf(mine) + '>Approuver</button></span></td></tr>';
    }).join('');
  }

  function renderRefunds() {
    const open = refunds.filter(r => OPEN_REFUNDS.indexOf(r.status) !== -1);
    $('refundChips').hidden = !refundsRes.ok;
    if (!refundsRes.ok) { $('refundRows').innerHTML = failure(refundsRes); return; }
    $('refundChips').innerHTML = [['open', 'À valider', open.length], ['all', 'Toutes', refunds.length]].map(([k, label, n]) =>
      '<button type="button" class="chip" data-view="' + k + '" aria-pressed="' + (view === k) + '">' + label + ' (' + n + ')</button>').join('');
    const rows = view === 'open' ? open : refunds;
    if (!rows.length) { V.rowState($('refundRows'), 6, 'empty', view === 'open' ? 'Aucun remboursement à valider.' : 'Aucune demande de remboursement.'); return; }
    $('refundRows').innerHTML = rows.map(r => {
      const waiting = OPEN_REFUNDS.indexOf(r.status) !== -1;
      const lock = r.can_approve ? '' : r.is_own_request ? OWN : 'Cette demande ne peut plus être validée.';
      return '<tr><td data-label=""><span class="cell-block"><a class="row-open" href="orders.html?commande=' + encodeURIComponent(r.order_id) + '">' + V.esc(r.order_number || 'Commande') + '</a>' +
        '<span class="cell-sub">Commande de ' + V.esc(V.money(r.order_total_cents, r.currency)) + '</span></span></td>' +
        '<td data-label="Motif" class="why-cell">' + V.esc(r.reason || 'Non précisé') + '</td>' +
        '<td data-label="Demandé"><span class="cell-block">' + V.esc(r.requested_by_name || 'Auteur inconnu') + '<span class="cell-sub">' + V.esc(V.ago(r.created_at)) + '</span></span></td>' +
        '<td data-label="Montant" class="num"><strong>' + V.esc(V.money(r.amount_cents, r.currency)) + '</strong></td>' +
        '<td data-label="Statut">' + V.pill(r.status) + '</td>' +
        '<td data-label="" class="act-cell">' + (waiting ? '<span class="row-actions"><button type="button" class="btn btn-outline btn-sm"' + P.lockAttrs(NO_REFUSAL) + '>Refuser</button>' +
          '<button type="button" class="btn btn-primary btn-sm" data-refund="' + V.esc(r.id) + '"' + lockIf(lock) + '>Approuver</button></span>'
          : '<span class="cell-sub">' + V.esc(r.approved_by_name ? 'Validé par ' + r.approved_by_name : '—') + '</span>') + '</td></tr>';
    }).join('');
  }

  async function loadQuotes() {
    const [ap, qs, acc] = await Promise.all([V.getJson('/api/v1/approvals/pending'), V.getJson('/api/v1/quotes?limit=500'), V.getJson('/api/v1/crm/accounts?limit=500')]);
    quotesRes = ap; pending = ap.ok ? V.list(ap.data) : [];
    quotes = new Map((qs.ok ? V.list(qs.data) : []).map(q => [q.id, q]));
    names = new Map((acc.ok ? V.list(acc.data) : []).map(a => [a.id, a.name]));
    renderQuotes(); renderKpis();
  }
  async function loadRefunds() {
    refundsRes = await V.getJson('/api/v1/payments/refunds?limit=200');
    refunds = refundsRes.ok ? V.list(refundsRes.data) : [];
    renderRefunds(); renderKpis();
  }

  /** The pricing service writes its reasons in English (domains/pricing/service.py); anything unknown is shown as is. */
  const reasonText = (text) => String(text || 'Non précisé').split('; ').map(r => r
    .replace(/^Line '(.+)' discount \(([-\d.]+)%\) exceeds standard rep limit \(([\d.]+)%\)$/, (m, sku, a, b) => sku + ' : remise de ' + pct(a) + ' au-dessus de la limite commerciale (' + pct(b) + ')')
    .replace(/^Line '(.+)' margin \(([-\d.]+)%\) breaches product margin floor \(([\d.]+)%\)$/, (m, sku, a, b) => sku + ' : marge de ' + pct(a) + ' sous le minimum du produit (' + pct(b) + ')')).join(' ; ');
  const pct = (n) => Number(n).toLocaleString('fr-FR') + ' %';

  /* ---- decisions ---- */
  function openForm(name, meta) {
    const form = $(name + 'Form'), me = window.SalesApi.user();
    form.querySelector('.form-error').textContent = '';
    form.querySelector('[data-meta]').textContent = meta;
    // A session signed in with a second factor already satisfies the server; the code is asked again only if it says so.
    form.querySelector('[data-mfa]').hidden = !!(me && me.mfaVerified);
    UI.openModal(name + 'Modal');
  }
  /** The code to send: a string, '' when the session is already verified, or null when it is missing or malformed. */
  function code(form) {
    if (form.querySelector('[data-mfa]').hidden) return '';
    const value = form.querySelector('[data-mfa] input').value.trim();
    if (/^[0-9]{6}$/.test(value)) return value;
    form.querySelector('.form-error').textContent = 'Saisissez le code à 6 chiffres.';
    return null;
  }
  async function send(form, url, payload, message, reload) {
    const done = await L.submitForm(form, url, payload, message, reload, 'POST', STALE);
    if (done) return;
    form.querySelector('[data-mfa]').hidden = false; // refused: let the user supply a fresh code
    if (/déjà été traitée/.test(form.querySelector('.form-error').textContent)) reload();
  }

  function init() {
    $('quoteRows').addEventListener('click', (e) => {
      const a = e.target.closest('[data-approve]'), r = e.target.closest('[data-reject]');
      if (!a && !r) return;
      current = pending.find(p => p.id === (a || r).getAttribute(a ? 'data-approve' : 'data-reject'));
      if (!current) return;
      const q = quotes.get(current.quote_id) || {};
      openForm(a ? 'approve' : 'reject', (q.quote_number || 'Devis') + (q.grand_total_cents != null ? ' — ' + V.money(q.grand_total_cents, q.currency) : ''));
    });
    $('refundRows').addEventListener('click', (e) => {
      const b = e.target.closest('[data-refund]');
      current = b && refunds.find(r => r.id === b.getAttribute('data-refund'));
      if (current) openForm('refund', V.money(current.amount_cents, current.currency) + ' — commande ' + (current.order_number || ''));
    });
    $('refundChips').addEventListener('click', (e) => { const b = e.target.closest('[data-view]'); if (b) { view = b.getAttribute('data-view'); renderRefunds(); } });

    const decideUrl = () => '/api/v1/approvals/' + encodeURIComponent(current.id) + '/decide';
    $('approveForm').addEventListener('submit', (e) => {
      e.preventDefault();
      const mfa = code(e.target);
      if (mfa !== null) send(e.target, decideUrl(), { decision: 'APPROVED', mfa_code: mfa || null }, 'Devis approuvé.', loadQuotes);
    });
    $('rejectForm').addEventListener('submit', (e) => {
      e.preventDefault();
      const reason = $('rejectReason').value.trim();
      if (!reason) { e.target.querySelector('.form-error').textContent = 'Le motif est obligatoire.'; return; }
      const mfa = code(e.target);
      if (mfa !== null) send(e.target, decideUrl(), { decision: 'REJECTED', reason: reason, mfa_code: mfa || null }, 'Devis refusé.', loadQuotes);
    });
    $('refundForm').addEventListener('submit', (e) => {
      e.preventDefault();
      const mfa = code(e.target);
      if (mfa !== null) send(e.target, '/api/v1/payments/refunds/' + encodeURIComponent(current.id) + '/approve', { mfa_code: mfa || null },
        (r) => r.status === 'COMPLETED' ? 'Remboursement effectué.' : 'Demande validée. Statut du remboursement : ' + V.statusLabel(r.status).toLowerCase() + '.', loadRefunds);
    });
    loadQuotes(); loadRefunds();
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init); else init();
})();
