/* Selia — precision helpers for commercial pages (C16, Phase A). Pairs with css/selia_precision.css.
 *   lock(el, reason) / unlock(el)       action shown but refused: focusable, explained on hover, focus and press
 *   gate(el, permission, reason)        lock() unless SalesApi.can(permission); the server still decides
 *   lockAttrs(reason)                   same thing as attributes, for buttons built as HTML
 *   openDrawer({title, sub, body})      one floating detail panel (dialog, focus trap, Escape); returns {set, close}
 *   lines([[label, value, small, total]]), timeline(history)   escaped markup for amounts and recorded events
 *   optimistic({apply, call, commit, rollback})   show the result at once, undo it when the server refuses */
(function (root) {
  'use strict';
  const doc = root.document, V = root.SalesViews;
  const say = (text) => { if (root.SalesAI && root.SalesAI.showToast) root.SalesAI.showToast(text); };

  /* ---- locked actions ---- */
  const lockAttrs = (reason) => ' aria-disabled="true" data-lock="' + V.esc(reason) + '" title="' + V.esc(reason) + '"';
  function lock(el, reason) {
    if (!el) return;
    el.setAttribute('aria-disabled', 'true'); el.setAttribute('data-lock', reason); el.setAttribute('title', reason);
  }
  function unlock(el) { if (el) ['aria-disabled', 'data-lock', 'title'].forEach(a => el.removeAttribute(a)); }
  function gate(el, permission, reason) {
    const ok = root.SalesApi.can(permission);
    if (ok) unlock(el); else lock(el, reason || 'Votre rôle ne permet pas cette action.');
    return ok;
  }
  // Capture phase: a locked control never reaches the page's own handlers, a link or a form submit.
  doc.addEventListener('click', (e) => {
    const el = e.target && e.target.closest && e.target.closest('[data-lock]');
    if (!el) return;
    e.preventDefault(); e.stopImmediatePropagation();
    say(el.getAttribute('data-lock'));
  }, true);

  /* ---- drawer ---- */
  let scrim = null, lastFocus = null, token = 0;
  function build() {
    scrim = doc.createElement('div');
    scrim.className = 'px-scrim'; scrim.hidden = true;
    scrim.innerHTML = '<section class="px-drawer mat-frost is-thick" role="dialog" aria-modal="true" aria-labelledby="pxDrawerTitle" tabindex="-1">' +
      '<header class="px-drawer-head"><div><h2 id="pxDrawerTitle"></h2><span class="cell-sub" id="pxDrawerSub"></span></div>' +
      '<button type="button" class="px-drawer-close" aria-label="Fermer">✕</button></header><div class="px-drawer-body" id="pxDrawerBody"></div></section>';
    doc.body.appendChild(scrim);
    scrim.addEventListener('click', (e) => { if (e.target === scrim || (e.target.closest && e.target.closest('.px-drawer-close'))) closeDrawer(); });
    doc.addEventListener('keydown', (e) => {
      if (scrim.hidden) return;
      if (e.key === 'Escape') { closeDrawer(); return; }
      if (e.key !== 'Tab') return;
      const items = scrim.querySelectorAll('button, a[href], input, select, textarea');
      if (!items.length) return;
      const first = items[0], last = items[items.length - 1];
      if (e.shiftKey && (doc.activeElement === first || doc.activeElement === scrim.querySelector('.px-drawer'))) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && doc.activeElement === last) { e.preventDefault(); first.focus(); }
    });
  }
  function closeDrawer() {
    if (!scrim || scrim.hidden) return;
    scrim.hidden = true; token++;
    if (lastFocus && lastFocus.focus) lastFocus.focus();
  }
  function openDrawer(o) {
    if (!scrim) build();
    if (scrim.hidden) lastFocus = doc.activeElement;
    const mine = ++token;
    doc.getElementById('pxDrawerTitle').textContent = o.title;
    doc.getElementById('pxDrawerSub').textContent = o.sub || '';
    doc.getElementById('pxDrawerBody').innerHTML = o.body || '';
    scrim.hidden = false;
    const panel = scrim.querySelector('.px-drawer');
    if (panel.focus) panel.focus();
    doc.dispatchEvent(new root.CustomEvent('selia:drawer-open', { detail: { drawer: panel } }));
    // `set` is ignored once this drawer was closed or replaced, so a slow answer never lands in another record.
    return { set: (id, html) => { if (mine === token) { const el = doc.getElementById(id); if (el) el.innerHTML = html; } }, close: closeDrawer };
  }

  /* ---- markup ---- */
  function lines(rows) {
    return '<dl class="px-lines">' + rows.map(([label, value, small, total]) => '<div' + (total ? ' class="is-total"' : '') + '><dt>' + V.esc(label) +
      (small ? '<small>' + V.esc(small) + '</small>' : '') + '</dt><dd>' + V.esc(value) + '</dd></div>').join('') + '</dl>';
  }
  const EVENTS = { ORDER_CREATED: 'Commande créée', ORDER_CREATED_FROM_QUOTE: 'Commande créée à partir du devis', ORDER_PAID: 'Paiement reçu' };
  function when(iso) {
    const d = new Date(iso);
    return isNaN(d.getTime()) ? '—' : d.toLocaleString('fr-FR', { day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit' });
  }
  /** history = GET /api/v1/orders/{id}/history. Only recorded events are drawn; a gap is stated, never filled in. */
  function timeline(history) {
    const events = history.events || [];
    const items = events.map(e => {
      const money = e.amount_cents != null ? ' · ' + V.money(e.amount_cents, history.currency) : '';
      const title = e.event_type === 'REFUND_PROCESSED' ? 'Remboursement effectué' + money
        : EVENTS[e.event_type] || (e.to_status ? V.statusLabel(e.to_status) : e.event_type);
      const move = e.from_status && e.to_status ? V.statusLabel(e.from_status) + ' → ' + V.statusLabel(e.to_status) : (EVENTS[e.event_type] && e.to_status ? V.statusLabel(e.to_status) : '');
      return '<li><strong>' + V.esc(title) + '</strong><span class="meta"><time datetime="' + V.esc(e.occurred_at) + '">' + V.esc(when(e.occurred_at)) + '</time> · ' +
        V.esc(e.actor_name || 'Automatique ou compte supprimé') + (move ? ' · ' + V.esc(move) : '') + '</span>' + (e.reason ? '<p class="why">' + V.esc(e.reason) + '</p>' : '') + '</li>';
    }).join('');
    const gap = history.complete ? '' : '<p class="px-note">' + (events.length ? 'Historique partiel : certaines étapes n’ont pas été enregistrées.' : 'Aucune étape enregistrée pour cette commande.') +
      ' Statut actuel : ' + V.esc(V.statusLabel(history.current_status)) + '.</p>';
    return (items ? '<ol class="px-timeline">' + items + '</ol>' : '') + gap;
  }

  async function optimistic(o) {
    o.apply();
    let res;
    try { res = await o.call(); } catch (e) { res = { ok: false, status: 0, data: null }; }
    if (res.ok) { if (o.commit) o.commit(res.data); } else o.rollback(res);
    return res;
  }

  root.SeliaPrecision = { lock, unlock, gate, lockAttrs, openDrawer, closeDrawer, lines, timeline, when, optimistic };
})(window);
