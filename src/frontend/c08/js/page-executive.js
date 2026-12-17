/* Experience 01 — Executive commercial workspace (synthetic design-review data). */
(function () {
  'use strict';
  var C = window.C08, D = window.C08Data, h = C.h;
  C.mount({ page: 'executive', title: 'Accueil' });
  var main = document.getElementById('main');
  var fmt = function (n) { return n.toLocaleString('fr-FR'); };

  main.appendChild(h('div.page-head', { 'data-reveal': '' },
    h('div', h('p.eyebrow', { text: 'Mardi 17 décembre · Direction commerciale' }),
      h('h1.h-display', 'Le pipeline qualifié ', h('em', { text: 'progresse' }), ', deux décisions attendent.'),
      h('p.lede', { text: 'Synthèse de l’activité commerciale : chiffres observés, scores heuristiques et sorties de modèle sont signalés séparément.' }))));

  var grid = h('div.exec');
  main.appendChild(grid);

  // Hero revenue — one hero figure, not a card mosaic
  var hero = h('section.exec-hero.mat-solid', { 'aria-labelledby': 'revTitle', 'data-reveal': '' },
    h('div.row',
      h('div', h('h2.eyebrow#revTitle', { text: D.revenue.label }),
        h('p.figure.num', { style: null }, fmt(D.revenue.total), h('span.unit', { text: 'k MAD' })),
        h('p.muted', h('span.delta', { text: '+' + String(D.revenue.deltaPct).replace('.', ',') + ' % vs N-1' }), ' ', 'sur 12 mois glissants')),
      h('div', C.prov('observed'), ' ', C.prov('model'))));
  C08Charts.area(hero, { values: D.revenue.values, labels: D.revenue.months, band: { mid: D.forecast.mid, low: D.forecast.low, high: D.forecast.high, labels: D.forecast.months }, caption: 'Chiffre d’affaires mensuel et prévision sur 3 mois', unit: 'MAD', every: 2, height: 210 });
  hero.appendChild(h('p.muted', { text: 'Ligne pleine : facturé. Pointillés et bande : prévision de modèle (intervalle 80 %), non validée commercialement.', class: 'chart-note' }));
  grid.appendChild(hero);

  // AI recommendations — the one dark AI surface on this page
  var ai = h('aside.exec-ai.on-dark', { 'aria-labelledby': 'aiTitle', 'data-reveal': '' });
  var orbHost = h('div.orb', { 'aria-hidden': 'true' }, h('canvas'));
  ai.appendChild(h('div', { class: 'ai-head' }, orbHost));
  ai.appendChild(h('p.eyebrow', { text: 'Meilleure prochaine action' }));
  ai.appendChild(h('h2.h-2#aiTitle', { text: 'Trois recommandations, aucune exécutée' }));
  ai.appendChild(h('p.muted', { text: 'Une recommandation n’est jamais une action : chaque exécution passe par le service métier et, si nécessaire, une approbation.' }));
  D.recommendations.forEach(function (r) {
    ai.appendChild(h('article.reco.mat-smoke',
      h('div', C.prov(r.kind)), h('h3', { text: r.action + ' — ' + r.target }), h('p.muted', { text: r.why }), h('p.ev', { text: r.evidence })));
  });
  ai.appendChild(h('div', { class: 'reco-actions' }, h('a.btn.btn-accent', { href: 'intelligence.html' }, 'Voir les explications', C.icon('arrow'))));
  grid.appendChild(ai);
  if (window.SeliaOrb) { var orb = SeliaOrb.create(orbHost.querySelector('canvas'), { maxDpr: 1.25 }); orb.set('idle'); }

  // Pipeline river
  var total = D.pipeline.reduce(function (a, s) { return a + s.value; }, 0);
  var river = h('section.river.mat-solid', { 'aria-labelledby': 'pipeTitle', 'data-reveal': '' },
    h('div.panel-head', h('h2.h-2#pipeTitle', { text: 'Pipeline par étape' }), h('span.muted.num', { text: fmt(total) + ' k MAD en cours' })));
  var track = h('div.river-track', { 'aria-hidden': 'true' });
  D.pipeline.forEach(function (s) { var seg = h('div.river-seg', { text: String(s.count) }); seg.style.flex = String(s.value); track.appendChild(seg); });
  river.appendChild(track);
  river.appendChild(h('ul.river-legend.list-reset', { role: 'list' }, D.pipeline.map(function (s) { return h('li', h('span.muted', { text: s.stage }), h('strong.num', { text: fmt(s.value) + ' k' }), h('span.muted', { text: s.count + ' opportunités' })); })));
  grid.appendChild(river);

  // KPI strip — compact, solid, provenance-tagged
  grid.appendChild(h('section.kpi-strip.mat-solid', { 'aria-label': 'Indicateurs clés', 'data-reveal': '' },
    D.kpis.map(function (k) { return h('div', h('span.eyebrow', { text: k.label }), h('span.figure.num', { text: k.value }), h('span.muted', { text: k.note }), h('span', C.prov(k.prov))); })));

  // Bottom: calls, temperature, follow-ups
  var bottom = h('div.exec-bottom');
  grid.appendChild(bottom);
  bottom.appendChild(h('section.panel.mat-solid', { 'aria-labelledby': 'callsTitle', 'data-reveal': '' },
    h('div.panel-head', h('h2.h-2#callsTitle', { text: 'Appels récents' }), h('a.btn.btn-ghost.btn-sm', { href: 'live-call.html', text: 'Poste d’appel' })),
    h('ul.list', D.calls.map(function (c) {
      return h('li', h('span.avatar', { 'aria-hidden': 'true', text: c.who.split(' ').map(function (w) { return w[0]; }).join('') }),
        h('div.grow', h('div.title', { text: c.who + ' · ' + c.org }), h('div.sub', { text: c.when + ' · ' + c.dur + ' · ' + c.lang + ' · ' + c.outcome })), C.temp(c.temp));
    }))));
  var tScale = h('div.temp-scale');
  var tmax = Math.max.apply(null, Object.keys(D.temperature).map(function (k) { return D.temperature[k]; }));
  ['hot', 'warm', 'cold', 'nurture', 'optout'].forEach(function (k) {
    var fill = h('span.bar-fill'); fill.style.width = (D.temperature[k] / tmax * 100) + '%';
    tScale.appendChild(h('div.temp-row', C.temp(k), h('span.bar-track', { 'aria-hidden': 'true' }, fill), h('span.num', { text: String(D.temperature[k]) })));
  });
  bottom.appendChild(h('section.panel.mat-solid', { 'aria-labelledby': 'tempTitle', 'data-reveal': '' },
    h('div.panel-head', h('h2.h-2#tempTitle', { text: 'Classification des prospects' }), C.prov('heuristic')), tScale,
    h('p.muted', { text: 'La permission de contact est indépendante de la qualification : un prospect opposé garde son historique, sans suivi.' })));
  bottom.appendChild(h('section.panel.mat-solid', { 'aria-labelledby': 'fuTitle', 'data-reveal': '' },
    h('div.panel-head', h('h2.h-2#fuTitle', { text: 'Suivis' })),
    h('ul.list', D.followups.map(function (f) {
      return h('li', h('div.grow', h('div.title', { text: f.what }), h('div.sub', { text: f.who + ' · ' + f.due })), h('span.status.' + (f.allowed ? 'status--ok' : 'status--bad'), { text: f.allowed ? 'Autorisé' : 'Bloqué' }));
    }))));
  bottom.appendChild(h('section.panel.mat-solid', { 'aria-labelledby': 'perfTitle', 'data-reveal': '', class: 'perf-panel' },
    h('div.panel-head', h('h2.h-2#perfTitle', { text: 'Performance commerciale (30 j)' }), C.prov('observed')),
    (function () { var host = h('div'); C08Charts.bars(host, { caption: 'Devis émis par commercial', items: D.reps.map(function (r) { return { label: r.name, value: r.quotes, display: r.quotes + ' devis' }; }) }); return host; })(),
    h('p.muted', { text: 'Les devis préparés par l’agent IA sont des brouillons soumis à approbation ; aucune vente ne lui est attribuée.' })));
})();
