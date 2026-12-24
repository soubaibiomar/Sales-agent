/* Selia — Commandes: live sales orders, and a detail drawer with the lines and the recorded status history
 * (GET /api/v1/orders/{id}/history). Opens directly on ?commande=<id>. */
(function () {
  'use strict';
  const V = window.SalesViews, L = window.SeliaList, P = window.SeliaPrecision;
  // Statuses of the order state machine (domains/orders/service.py).
  const UNPAID = ['DRAFT', 'PENDING_PAYMENT', 'PAYMENT_AUTHORIZED'], RUNNING = ['PAID', 'PROCESSING', 'PARTIALLY_FULFILLED'], DONE = ['FULFILLED'];
  const PAY = { PAID: ['Payée', 'ok'], PARTIALLY_PAID: ['Payée partiellement', 'warn'], UNPAID: ['Non payée', 'neutral'],
    REFUNDED: ['Remboursée', 'info'], PARTIALLY_REFUNDED: ['Remb. partiel', 'info'] };
  const payPill = (o) => { const p = PAY[String(o.payment_status || '').toUpperCase()]; return p ? V.pill(p[0], p[1]) : V.pill(o.payment_status); };

  async function open(o, names) {
    const cur = o.currency, items = o.items || [];
    const drawer = P.openDrawer({
      title: 'Commande ' + o.order_number,
      sub: (names.get(o.account_id) || 'Client non renseigné') + ' · créée le ' + V.date(o.created_at),
      body: '<div class="px-pills">' + V.pill(o.status) + payPill(o) + '</div>' +
        '<section><h3>Articles (' + items.length + ')</h3>' + (items.length ? P.lines(items.map(i =>
          [i.name, V.money(i.total_cents, cur), i.quantity + ' × ' + V.money(i.unit_price_cents, cur) + ' HT · ' + i.sku])) : '<p class="px-note">Aucune ligne enregistrée.</p>') + '</section>' +
        '<section><h3>Montants</h3>' + P.lines([['Sous-total HT', V.money(o.subtotal_cents, cur)], ['Remise', V.money(o.discount_total_cents, cur)],
          ['TVA', V.money(o.tax_total_cents, cur)], ['Total TTC', V.money(o.grand_total_cents, cur), '', true]]) + '</section>' +
        '<section aria-live="polite"><h3>Historique des statuts</h3><div id="orderHistory"><p class="cell-sub" role="status">Chargement de l’historique…</p></div></section>'
    });
    const res = await V.getJson('/api/v1/orders/' + encodeURIComponent(o.id) + '/history');
    drawer.set('orderHistory', res.ok ? P.timeline(res.data) : res.status === 403 ? V.restrictedHtml()
      : '<p class="data-state data-state--error" role="alert">' + V.esc(V.errorText(res)) + '</p>');
  }

  function init() {
    let wanted = new URLSearchParams(window.location.search).get('commande');
    P.gate(document.getElementById('btnNew'), 'quotes:create', 'Votre rôle ne permet pas de créer un devis, point de départ d’une commande.');
    L.mount({
      url: '/api/v1/orders', cols: 6, dateField: 'created_at', noun: 'commandes', empty: 'Aucune commande. Elles apparaissent dès qu’un devis est accepté.',
      chips: [['all', 'Toutes', null], ['unpaid', 'À payer', UNPAID], ['run', 'En traitement', RUNNING], ['done', 'Livrées', DONE],
              ['refund', 'Remboursées', ['REFUNDED']], ['cancel', 'Annulées', ['CANCELLED']]],
      search: (o, names) => [o.order_number, names.get(o.account_id)].join(' '),
      kpis: (rows) => {
        const live = rows.filter(o => o.status !== 'CANCELLED'), total = V.sumMad(live, 'grand_total_cents');
        const n = (st) => rows.filter(o => st.indexOf(o.status) !== -1).length;
        return L.kpi('cart', '', 'Commandes', rows.length) +
          L.kpi('chart', 'sand', 'Montant TTC', V.esc(V.amount(total.cents)) + '<small>MAD</small>', total.note || 'hors annulées') +
          L.kpi('cart', 'terra', 'En traitement', n(RUNNING), n(UNPAID) + ' à payer') + L.kpi('target', '', 'Livrées', n(DONE));
      },
      row: (o, names) => '<tr data-open="' + V.esc(o.id) + '"><td data-label=""><button type="button" class="row-open">' + V.esc(o.order_number) + '</button></td>' +
        '<td data-label="Client">' + V.esc(names.get(o.account_id) || '—') + '</td>' +
        '<td data-label="Montant TTC" class="num">' + V.esc(V.money(o.grand_total_cents, o.currency)) + '</td>' +
        '<td data-label="Date">' + V.esc(V.date(o.created_at)) + '</td>' +
        '<td data-label="Paiement">' + payPill(o) + '</td><td data-label="Statut">' + V.pill(o.status) + '</td></tr>',
      onOpen: open,
      onLoaded: (ctx, items) => { const o = wanted && items.find(i => i.id === wanted); wanted = null; if (o) open(o, ctx.names); }
    });
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init); else init();
})();
