/* Selia — Devis: live quotes with status chips, KPIs, conversion rate and a detail drawer (server figures only). */
(function () {
  'use strict';
  const V = window.SalesViews, L = window.SeliaList, P = window.SeliaPrecision;
  const OPEN = ['DRAFT', 'PRICED', 'PENDING_APPROVAL', 'APPROVED', 'ISSUED', 'SENT'];
  const WAITING = ['PENDING_APPROVAL', 'ISSUED', 'SENT'];

  function open(q, names) {
    const cur = q.currency, items = q.items || [];
    const approve = q.status === 'PENDING_APPROVAL' && window.SalesApi.can('quotes:approve');
    P.openDrawer({
      title: 'Devis ' + q.quote_number,
      sub: (names.get(q.account_id) || 'Client non renseigné') + ' · version ' + q.version + ' · valable jusqu’au ' + V.date(q.valid_until),
      body: '<div class="px-pills">' + V.pill(q.status) + '</div>' +
        (q.requires_approval && q.approval_reason ? '<p class="px-note">Approbation requise : ' + V.esc(q.approval_reason) + '</p>' : '') +
        '<section><h3>Articles (' + items.length + ')</h3>' + (items.length ? P.lines(items.map(i =>
          [i.name_snapshot, V.money(i.total_cents, cur), i.quantity + ' × ' + V.money(i.unit_price_cents, cur) + ' HT' + (Number(i.discount_percent) ? ' · remise ' + Number(i.discount_percent).toLocaleString('fr-FR') + ' %' : '')]))
          : '<p class="px-note">Ce brouillon ne contient encore aucun article.</p>') + '</section>' +
        '<section><h3>Montants</h3>' + P.lines([['Sous-total HT', V.money(q.subtotal_cents, cur)], ['Remise', V.money(q.discount_total_cents, cur)],
          ['TVA', V.money(q.tax_total_cents, cur)], ['Total TTC', V.money(q.grand_total_cents, cur), '', true]]) + '</section>' +
        (approve ? '<a class="btn btn-primary" href="approvals.html">Traiter la demande d’approbation</a>' : '')
    });
  }

  function init() {
    P.gate(document.getElementById('btnNew'), 'quotes:create', 'Votre rôle ne permet pas de créer un devis.');
    L.mount({
      url: '/api/v1/quotes?limit=500', cols: 6, dateField: 'created_at', noun: 'devis', empty: 'Aucun devis pour le moment.',
      chips: [['all', 'Tous', null], ['draft', 'En préparation', ['DRAFT', 'PRICED', 'APPROVED']], ['waiting', 'En attente', WAITING], ['accepted', 'Acceptés', ['ACCEPTED']],
              ['rejected', 'Refusés', ['REJECTED']], ['expired', 'Expirés', ['EXPIRED']]],
      search: (q, names) => [q.quote_number, names.get(q.account_id)].join(' '),
      kpis: (rows) => {
        const n = (st) => rows.filter(q => st.indexOf(q.status) !== -1).length;
        const decided = n(['ACCEPTED', 'REJECTED', 'EXPIRED']);
        const rate = decided ? Math.round(100 * n(['ACCEPTED']) / decided) + ' %' : '—';
        return L.kpi('doc', '', 'Devis actifs', n(OPEN)) + L.kpi('chat', 'terra', 'En attente', n(WAITING), n(['PENDING_APPROVAL']) + ' à approuver') +
          L.kpi('target', '', 'Acceptés', n(['ACCEPTED'])) + L.kpi('chart', 'sand', 'Taux de conversion', rate, decided ? 'sur ' + decided + ' devis clôturés' : 'aucun devis clôturé');
      },
      row: (q, names) => '<tr data-open="' + V.esc(q.id) + '"><td data-label=""><button type="button" class="row-open">' + V.esc(q.quote_number) + '</button></td>' +
        '<td data-label="Client">' + V.esc(names.get(q.account_id) || '—') + '</td>' +
        '<td data-label="Montant TTC" class="num">' + V.esc(V.money(q.grand_total_cents, q.currency)) + '</td>' +
        '<td data-label="Date">' + V.esc(V.date(q.created_at)) + '</td><td data-label="Échéance">' + V.esc(V.date(q.valid_until)) + '</td>' +
        '<td data-label="Statut">' + V.pill(q.status) + '</td></tr>',
      onOpen: open
    });
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init); else init();
})();
