/* Experience 04 — CRM directory, prospect profile and opportunity pipeline (synthetic). Dense data on solid surfaces. */
(function () {
  'use strict';
  var C = window.C08, D = window.C08Data, h = C.h;
  C.mount({ page: 'crm', title: 'Clients' });
  var main = document.getElementById('main');

  main.appendChild(h('div.page-head', { 'data-reveal': '' },
    h('div', h('p.eyebrow', { text: 'Clients & pipeline' }), h('h1.h-display', h('span.num', { text: String(D.prospects.length) }), ' prospects, ', h('em', { text: 'deux chauds' }), ' à traiter.'),
      h('p.lede', { text: 'La température résume la qualification ; la permission de contact et l’étape commerciale restent des champs indépendants.' }))));

  var viewHost = h('div.seg.mat-frost');
  var search = h('input', { type: 'search', 'aria-label': 'Filtrer les prospects', placeholder: 'Filtrer par nom, entreprise, ville…' });
  var filters = h('div.seg.mat-frost', { 'aria-label': 'Température' });
  main.appendChild(h('div.crm-tools.mat-frost.adaptive', { role: 'search', 'data-reveal': '' }, viewHost, search, filters));

  // table view
  var tbody = h('tbody');
  var table = h('table.dense', { 'aria-label': 'Prospects' },
    h('thead', h('tr', ['Prospect', 'Température', 'Score', 'Étape', 'Responsable', 'Dernier contact', 'Contact'].map(function (c, i) {
      return h('th', { scope: 'col', class: ['', '', '', 'c-stage', 'c-owner', 'c-last', ''][i] || null, text: c });
    }))), tbody);
  var profile = h('aside.profile.mat-solid', { 'aria-live': 'polite', 'aria-label': 'Fiche prospect' });
  var split = h('div.crm-split', { 'data-reveal': '' }, h('div.table-wrap.mat-solid', table), profile);
  main.appendChild(split);

  // kanban view
  var kanban = h('div.kanban', { hidden: true, 'aria-label': 'Pipeline par étape' });
  main.appendChild(kanban);

  var tempFilter = 'all', selected = D.prospects[0].id;
  function rows() {
    var q = search.value.trim().toLowerCase();
    return D.prospects.filter(function (p) {
      return (tempFilter === 'all' || p.temp === tempFilter) && (!q || (p.name + ' ' + p.org + ' ' + p.city + ' ' + p.sector).toLowerCase().indexOf(q) !== -1);
    });
  }
  function scoreCell(p) {
    var bar = h('i'); bar.style.width = p.score + '%';
    return h('span.score', h('span.num', { text: String(p.score) }), h('span.score-bar', { 'aria-hidden': 'true' }, bar));
  }
  function renderTable() {
    while (tbody.firstChild) tbody.removeChild(tbody.firstChild);
    var list = rows();
    if (!list.length) tbody.appendChild(h('tr', h('td', { colspan: '7', text: 'Aucun prospect ne correspond au filtre.' })));
    list.forEach(function (p) {
      var tr = h('tr', { tabindex: '0', 'aria-current': p.id === selected ? 'true' : null, 'data-id': p.id },
        h('td', h('div.org', { text: p.org }), h('div.sub', { text: p.name + ' · ' + p.city })),
        h('td', C.temp(p.temp)), h('td', scoreCell(p)),
        h('td.c-stage', { text: p.stage }), h('td.c-owner', { text: p.owner }), h('td.c-last', { text: p.last }),
        h('td', h('span.status.' + (p.consent === 'Opposition' ? 'status--bad' : 'status--ok'), { text: p.consent })));
      var pick = function () { selected = p.id; renderTable(); renderProfile(); };
      tr.addEventListener('click', pick);
      tr.addEventListener('keydown', function (e) { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); pick(); var r = tbody.querySelector('[data-id="' + p.id + '"]'); if (r) r.focus(); } });
      tbody.appendChild(tr);
    });
  }
  function renderProfile() {
    var p = D.prospects.filter(function (x) { return x.id === selected; })[0];
    while (profile.firstChild) profile.removeChild(profile.firstChild);
    var blocked = p.consent === 'Opposition';
    profile.appendChild(h('div.profile-head',
      h('p.eyebrow', { text: p.id + ' · ' + p.sector }), h('h2.h-2', { text: p.org }), h('p.muted', { text: p.name + ' · ' + p.city }),
      h('div.signal-row', C.temp(p.temp), h('span.tag', { text: p.stage }), h('span.tag.num', { text: p.value + ' k MAD estimés' }))));
    var body = h('div.profile-body');
    body.appendChild(h('section', h('h3.h-3', { text: 'Preuves de qualification' }),
      h('ul.list', [['Besoin', 'Exprimé lors de l’appel', 'observed'], ['Score', p.score + ' / 100 — score heuristique non calibré', 'heuristic']].map(function (r) {
        return h('li', h('div.grow', h('div.title', { text: r[0] }), h('div.sub', { text: r[1] })), C.prov(r[2]));
      }))));
    body.appendChild(h('section', h('h3.h-3', { text: 'Permission de contact' }),
      h('p', h('span.status.' + (blocked ? 'status--bad' : 'status--ok'), { text: p.consent })),
      h('p.muted', { text: blocked ? 'Suivi bloqué immédiatement. La qualification et l’intention d’achat établies restent consultables.' : 'Suivi autorisé dans le cadre du consentement enregistré.' })));
    body.appendChild(h('section', h('h3.h-3', { text: 'Historique' }),
      h('ol.timeline', h('li', h('strong', { text: p.last }), h('div.muted', { text: 'Dernière interaction' })), h('li', h('strong', { text: 'Devis Q-2026-014' }), h('div.muted', { text: 'Brouillon · approbation manager requise' })))));
    body.appendChild(h('section', h('h3.h-3', { text: 'Tâches' }),
      h('ul.list', h('li', h('div.grow', h('div.title', { text: blocked ? 'Aucune tâche de suivi possible' : 'Rappeler après envoi du devis' }), h('div.sub', { text: blocked ? 'Opposition au contact' : 'Échéance 19/12' }))))));
    body.appendChild(h('div', { class: 'btn-row' },
      h('button.btn.btn-primary', { type: 'button', disabled: blocked ? true : null, onclick: function () { document.dispatchEvent(new CustomEvent('c08:quote')); } }, C.icon('doc'), 'Préparer un devis'),
      h('a.btn.btn-ghost', { href: 'live-call.html' }, C.icon('phone'), 'Ouvrir l’appel')));
    profile.appendChild(body);
    if (window.gsap && !C.reducedMotion()) gsap.from(profile.children, { opacity: 0, y: 6, duration: .25, stagger: .04 });
  }
  function renderKanban() {
    while (kanban.firstChild) kanban.removeChild(kanban.firstChild);
    ['Découverte', 'Qualification', 'Proposition', 'Négociation', 'Gagné'].forEach(function (stage) {
      var items = rows().filter(function (p) { return p.stage === stage; });
      kanban.appendChild(h('section.kan-col', { 'aria-label': stage },
        h('h3', h('span', { text: stage }), h('span.muted.num', { text: String(items.length) })),
        items.length ? items.map(function (p) {
          return h('article.kan-card.mat-solid', h('strong', { text: p.org }), h('span.muted', { text: p.name }), h('div.signal-row', C.temp(p.temp), h('span.tag.num', { text: p.value + ' k MAD' })));
        }) : h('p.muted', { text: 'Aucune opportunité' })));
    });
  }

  C.segmented(viewHost, [{ label: 'Annuaire', value: 'table' }, { label: 'Pipeline', value: 'kanban' }], function (v) {
    split.hidden = v !== 'table'; kanban.hidden = v !== 'kanban'; if (v === 'kanban') renderKanban();
  });
  C.segmented(filters, [{ label: 'Tous', value: 'all' }, { label: 'Chauds', value: 'hot' }, { label: 'Tièdes', value: 'warm' }, { label: 'Froids', value: 'cold' }], function (v) {
    tempFilter = v; renderTable(); if (!kanban.hidden) renderKanban();
  });
  search.addEventListener('input', function () { renderTable(); if (!kanban.hidden) renderKanban(); });
  renderTable(); renderProfile();
})();
