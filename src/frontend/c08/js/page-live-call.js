/* Experience 03 — Live telephone workspace (synthetic call). Glass only on the active-call bar; customer data on solid surfaces. */
(function () {
  'use strict';
  var C = window.C08, D = window.C08Data, h = C.h;
  C.mount({ page: 'call', title: 'Appel en direct' });
  var main = document.getElementById('main');
  var P = D.prospects[0], ctx = D.context;

  main.appendChild(h('div.page-head', { 'data-reveal': '' },
    h('div', h('p.eyebrow', { text: 'Poste d’appel' }), h('h1.h-display', 'Appel avec ', h('em', { text: P.name }), '.'),
      h('p.lede', { text: 'Ligne SIP entrante · divulgation IA et enregistrement annoncés · identité vérifiée par code.' }))));

  // Active-call bar: smoked glass (contextual control surface)
  var orbHost = h('div.orb', { 'aria-hidden': 'true' }, h('canvas'));
  var timer = h('span.timer.num', { 'aria-label': 'Durée de l’appel', text: '06:42' });
  var muteBtn = h('button.btn.btn-ghost.btn-sm', { type: 'button', 'aria-pressed': 'false' }, C.icon('micOff'), 'Muet');
  var holdBtn = h('button.btn.btn-ghost.btn-sm', { type: 'button', 'aria-pressed': 'false' }, C.icon('pause'), 'Attente');
  var state = h('span', { role: 'status', 'aria-live': 'polite', text: 'L’agent IA écoute' });
  main.appendChild(h('section.call-bar.mat-smoke.is-thick', { 'aria-label': 'Appel en cours', 'data-reveal': '' },
    h('span.live-dot', { 'aria-hidden': 'true' }), orbHost,
    h('div', h('strong', { text: P.org }), h('div.muted', state)), timer,
    h('span.spacer'),
    muteBtn, holdBtn,
    h('button.btn.btn-accent.btn-sm', { type: 'button', id: 'takeover' }, C.icon('handoff'), 'Reprendre l’appel'),
    h('button.btn.btn-danger.btn-sm', { type: 'button', id: 'hangup' }, C.icon('end'), 'Raccrocher')));

  var grid = h('div.call-grid');
  main.appendChild(grid);

  // Left: identity + history (solid)
  grid.appendChild(h('section.panel.mat-solid.identity', { 'aria-labelledby': 'idTitle', 'data-reveal': '' },
    h('div', { class: 'id-row' }, h('span.avatar-lg', { 'aria-hidden': 'true', text: 'KB' }),
      h('div', h('h2.h-2#idTitle', { text: P.name }), h('div.muted', { text: P.org }), h('div', C.temp(P.temp)))),
    h('dl.kv',
      h('dt', { text: 'Vérification' }), h('dd', h('span.status.status--ok', { text: 'Code validé' })),
      h('dt', { text: 'Contact' }), h('dd', { text: P.consent }),
      h('dt', { text: 'Langue' }), h('dd', { text: 'Darija · Français' }),
      h('dt', { text: 'Secteur' }), h('dd', { text: P.sector + ' · ' + P.city }),
      h('dt', { text: 'Responsable' }), h('dd', { text: P.owner })),
    h('hr.rule'),
    h('h3.h-3', { text: 'Historique' }),
    h('ol.timeline',
      h('li', h('strong', { text: 'Aujourd’hui 09:12' }), h('div.muted', { text: 'Appel entrant en cours' })),
      h('li', h('strong', { text: '12/12' }), h('div.muted', { text: 'Fiche technique envoyée' })),
      h('li', h('strong', { text: '04/12' }), h('div.muted', { text: 'Premier contact via formulaire' })))));

  // Center: live transcript with inline signals (solid, readable)
  var tr = h('ol.transcript', { 'aria-label': 'Transcription de l’appel' }, D.transcript.map(function (t) {
    return h('li.' + t.who, h('span.who', { text: t.who === 'agent' ? 'Agent IA' : P.name + (t.lang ? ' · ' + t.lang : '') }), h('div.bubble', { text: t.text }),
      (t.tag || t.signal) ? h('div.signal-row', t.tag ? h('span.tag', { text: t.tag }) : null, t.signal ? h('span.tag', { text: 'Signal d’achat : ' + t.signal }) : null) : null);
  }));
  grid.appendChild(h('section.panel.mat-solid.call-main.light', { 'aria-labelledby': 'trTitle', 'data-reveal': '' },
    h('div.panel-head', h('h2.h-2#trTitle', { text: 'Transcription en direct' }), h('span.muted', { text: 'Darija ↔ Français' })), tr));

  // Right: needs, qualification evidence, recommendations, actions
  var q = h('div');
  ctx.qualification.forEach(function (row) {
    var bars = h('span.conf', { 'aria-label': 'Confiance ' + Math.round(row.conf * 100) + ' %' });
    for (var i = 0; i < 5; i++) bars.appendChild(h('i', { class: i < Math.round(row.conf * 5) ? 'on' : null }));
    // verbatim customer words render as a quotation; derived evidence (extraction, declaration) renders as a plain note
    var verbatim = /^«/.test(row.ev);
    var ev = verbatim ? h('q', { text: row.ev.replace(/^«\s*|\s*»$/g, '') }) : h('span.ev-note', { text: row.ev });
    q.appendChild(h('div.qual-row', h('strong', { text: row.k }), h('div', row.v, ev), bars));
  });
  grid.appendChild(h('aside.grid', { 'aria-label': 'Qualification et actions', 'data-reveal': '' },
    h('section.panel.mat-solid', { 'aria-labelledby': 'qTitle' }, h('div.panel-head', h('h2.h-2#qTitle', { text: 'Qualification' }), C.prov('heuristic')), q),
    h('section.panel.mat-solid', { 'aria-labelledby': 'sigTitle' },
      h('h2.h-2#sigTitle', { text: 'Besoins & objections' }),
      h('ul.list', h('li', h('div.grow', h('div.title', { text: 'Besoin : 2 fours avant le ramadan' }), h('div.sub', { text: 'signal d’achat daté' }))),
        h('li', h('div.grow', h('div.title', { text: 'Objection : prix vs concurrent' }), h('div.sub', { text: 'non résolue · stratégie valeur avant prix' }))))),
    h('section.panel.mat-solid', { 'aria-labelledby': 'actTitle' },
      h('h2.h-2#actTitle', { text: 'Recommandation' }),
      h('p', { text: ctx.nextAction }),
      h('div', { class: 'btn-row' },
        h('button.btn.btn-primary', { type: 'button', id: 'prepQuote' }, C.icon('doc'), 'Préparer un devis'),
        h('button.btn.btn-ghost', { type: 'button', id: 'handoff' }, C.icon('handoff'), 'Transférer')),
      h('p.muted', { text: 'Les prix et remises sont calculés par le service Devis ; une remise passe par l’approbation d’un manager.' }))));

  var orb = window.SeliaOrb ? SeliaOrb.create(orbHost.querySelector('canvas'), { maxDpr: 2 }) : null;
  if (orb) { orb.set('listening'); orb.useSimulatedLevel(true); }
  document.getElementById('prepQuote').addEventListener('click', function () { document.dispatchEvent(new CustomEvent('c08:quote')); });
  function toggle(btn, onText, offText) { btn.addEventListener('click', function () { var on = btn.getAttribute('aria-pressed') !== 'true'; btn.setAttribute('aria-pressed', on ? 'true' : 'false'); state.textContent = on ? onText : offText; if (orb) { orb.useSimulatedLevel(!on); orb.set(on ? 'idle' : 'listening'); } }); }
  toggle(muteBtn, 'Micro coupé', 'L’agent IA écoute');
  toggle(holdBtn, 'Appel en attente', 'L’agent IA écoute');
  ['takeover', 'handoff'].forEach(function (id) { document.getElementById(id).addEventListener('click', function () { if (orb) { orb.useSimulatedLevel(false); orb.set('handoff'); } state.textContent = 'Transfert vers un conseiller (simulation)'; }); });
  document.getElementById('hangup').addEventListener('click', function () { if (orb) { orb.useSimulatedLevel(false); orb.set('idle'); } state.textContent = 'Appel terminé — résumé post-appel en file'; });

  // timer ticks only while the simulated call is live
  var sec = 402, iv = setInterval(function () { sec++; timer.textContent = String(Math.floor(sec / 60)).padStart(2, '0') + ':' + String(sec % 60).padStart(2, '0'); }, 1000);
  window.addEventListener('pagehide', function () { clearInterval(iv); });
})();
