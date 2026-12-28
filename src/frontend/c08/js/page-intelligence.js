/* Experience 05 — Predictive intelligence. Every block states whether it is observed data, a heuristic score or a
   model output, and the model card states that nothing here is commercially validated. */
(function () {
  'use strict';
  var C = window.C08, D = window.C08Data, h = C.h, S = D.scoring;
  C.mount({ page: 'intel', title: 'Analyses' });
  var main = document.getElementById('main');

  main.appendChild(h('div.page-head', { 'data-reveal': '' },
    h('div', h('p.eyebrow', { text: 'Intelligence prédictive' }), h('h1.h-display', 'Ce que les modèles ', h('em', { text: 'suggèrent' }), ', et pourquoi.'),
      h('p.lede', { text: 'Les prévisions et scores aident à prioriser ; ils ne remplacent ni les chiffres observés ni la décision commerciale.' }))));

  main.appendChild(h('div.legend-prov.mat-frost', { role: 'note', 'aria-label': 'Légende de provenance', 'data-reveal': '' },
    h('strong', { text: 'Provenance :' }), C.prov('observed'), C.prov('heuristic'), C.prov('model'),
    h('span.muted', { text: 'Chaque bloc porte sa provenance.' })));

  var g = h('div.intel'); main.appendChild(g);

  // Forecast (model output, band)
  var fc = h('section.panel.mat-solid.span-8', { 'aria-labelledby': 'fcTitle', 'data-reveal': '' },
    h('div.panel-head', h('h2.h-2#fcTitle', { text: 'Prévision des ventes — 3 mois' }), h('div', C.prov('observed'), ' ', C.prov('model'))));
  C08Charts.area(fc, { values: D.revenue.values.slice(6), labels: D.revenue.months.slice(6), band: { mid: D.forecast.mid, low: D.forecast.low, high: D.forecast.high, labels: D.forecast.months }, caption: 'Ventes observées (6 mois) et prévision de modèle (3 mois), synthétiques', unit: 'MAD', height: 220 });
  fc.appendChild(h('p.muted', { text: 'Intervalle à 80 % issu du modèle ; aucun backtest sur données réelles n’a encore été réalisé.' }));
  g.appendChild(fc);

  // Model card
  g.appendChild(h('section.panel.mat-solid.span-4.model-card', { 'aria-labelledby': 'mcTitle', 'data-reveal': '' },
    h('div.panel-head', h('h2.h-2#mcTitle', { text: 'Fiche du modèle' }), C.prov('model')),
    h('dl', h('dt', { text: 'Modèle' }), h('dd', { text: S.model.name + ' ' + S.model.version }), h('dt', { text: 'Entraînement' }), h('dd', { text: S.model.trained }),
      h('dt', { text: 'Variables' }), h('dd', { text: S.model.features + ' (CRM, appels, devis)' }), h('dt', { text: 'Calibration' }), h('dd', { text: S.model.calibration })),
    h('hr.rule'),
    h('p.warning-band', { text: 'Ne pas présenter ces sorties comme des performances commerciales : validation sur données réelles requise.' })));

  // Lead score distribution + explanation
  var hist = h('div.histo', { 'aria-hidden': 'true' });
  var mx = Math.max.apply(null, S.distribution);
  S.distribution.forEach(function (v, i) { var b = h('i', { class: i >= 7 ? 'hot' : null }); b.style.height = (v / mx * 100) + '%'; hist.appendChild(b); });
  g.appendChild(h('section.panel.mat-solid.span-6', { 'aria-labelledby': 'lsTitle', 'data-reveal': '' },
    h('div.panel-head', h('h2.h-2#lsTitle', { text: 'Distribution des scores de prospects' }), C.prov('heuristic')),
    hist, h('div.histo-axis', { 'aria-hidden': 'true' }, h('span', { text: '0' }), h('span', { text: '50' }), h('span', { text: '100' })),
    C08Charts.srTable('Nombre de prospects par tranche de score', ['Tranche', 'Prospects'], S.distribution.map(function (v, i) { return [(i * 10) + '–' + (i * 10 + 9), String(v)]; })),
    h('p.muted', { text: 'Les tranches ≥ 70 (marquées) correspondent à la classification « chaud ». Seuil heuristique, non calibré.' })));

  var ex = h('section.panel.mat-solid.span-6', { 'aria-labelledby': 'exTitle', 'data-reveal': '' },
    h('div.panel-head', h('h2.h-2#exTitle', { text: 'Ce qui pèse dans le score du modèle — Boulangerie Atlas' }), C.prov('model')));
  C08Charts.bars(ex, { caption: 'Contributions des variables au score', signed: true, items: S.explain.map(function (e) { return { label: e.f, value: e.w, display: (e.w > 0 ? '+' : '−') + Math.abs(e.w).toFixed(2).replace('.', ',') }; }) });
  ex.appendChild(h('p.muted', { text: 'Barres pleines : contribution positive. Barres hachurées : contribution négative.' }));
  g.appendChild(ex);

  // Funnel (observed)
  var fmax = S.funnel[0].n;
  g.appendChild(h('section.panel.mat-solid.span-4', { 'aria-labelledby': 'fnTitle', 'data-reveal': '' },
    h('div.panel-head', h('h2.h-2#fnTitle', { text: 'Conversion' }), C.prov('observed')),
    h('div.funnel', S.funnel.map(function (f) { var b = h('span.funnel-bar'); b.style.width = (f.n / fmax * 100) + '%'; return h('div.funnel-row', h('span', { text: f.s }), h('span', { 'aria-hidden': 'true' }, b), h('strong.num', { text: String(f.n) })); })),
    h('p.muted', { text: 'Un devis accepté n’est pas une vente : 7 devis acceptés, aucune vente confirmée.' })));

  // Churn (model)
  g.appendChild(h('section.panel.mat-solid.span-4', { 'aria-labelledby': 'chTitle', 'data-reveal': '' },
    h('div.panel-head', h('h2.h-2#chTitle', { text: 'Risque d’attrition' }), C.prov('model')),
    h('ul.list', S.churn.map(function (c) {
      var lvl = c.risk >= .6 ? ['Élevé', 'status--bad'] : c.risk >= .4 ? ['Moyen', 'status--warn'] : ['Faible', 'status--ok'];
      return h('li', h('div.grow', h('div.title', { text: c.org }), h('div.sub', { text: c.why })), h('span.status.' + lvl[1], { text: lvl[0] }));
    })),
    h('p.muted', { text: 'Niveaux indicatifs ; aucune probabilité calibrée n’est affichée.' })));

  // Best next action (heuristic, with evidence)
  g.appendChild(h('section.panel.mat-solid.span-4', { 'aria-labelledby': 'bnaTitle', 'data-reveal': '' },
    h('div.panel-head', h('h2.h-2#bnaTitle', { text: 'Meilleure prochaine action' }), C.prov('heuristic')),
    h('ul.list', D.recommendations.map(function (r) { return h('li', h('div.grow', h('div.title', { text: r.action }), h('div.sub', { text: r.target + ' — ' + r.why }))); })),
    h('p.muted', { text: 'Recommandations : rien n’est exécuté automatiquement.' })));
})();
