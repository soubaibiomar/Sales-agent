/* C08/C09 preview hub: the five experiences, the material system and the sphere lab (simulated + real microphone). */
(function () {
  'use strict';
  var C = window.C08, h = C.h;
  C.mount({ page: 'hub', title: 'Aperçus' });
  var main = document.getElementById('main');

  var heroOrb = h('div.orb', { 'aria-hidden': 'true' }, h('canvas'));
  main.appendChild(h('section.hub-hero.on-dark', { 'aria-labelledby': 'hubTitle', 'data-reveal': '' },
    h('div', h('p.eyebrow', { text: 'Selia · C08/C09 · revue de conception' }),
      h('h1.h-display#hubTitle', 'Un système d’exploitation commercial, ', h('em', { text: 'premium et sobre' }), '.'),
      h('p.lede', { text: 'Cinq expériences isolées pour approbation. Rien ici ne remplace les écrans de production.' })),
    heroOrb));
  var o1 = SeliaOrb.create(heroOrb.querySelector('canvas'), { maxDpr: 1.5 }); o1.set('idle');

  var cards = [
    ['01', 'executive.html', 'Direction commerciale', 'Chiffre, pipeline, classification, recommandations.'],
    ['02', 'voice-studio.html', 'Studio vocal IA', 'Sphère organique, agent client et copilote manager.'],
    ['03', 'live-call.html', 'Appel en direct', 'Transcription, signaux, qualification, transfert.'],
    ['04', 'crm.html', 'Clients & pipeline', 'Annuaire dense, fiche, température, permission de contact.'],
    ['05', 'intelligence.html', 'Intelligence prédictive', 'Prévision, scores, attrition, provenance explicite.']
  ];
  main.appendChild(h('h2.h-2', { text: 'Expériences', 'data-reveal': '' }));
  main.appendChild(h('nav.hub-cards', { 'aria-label': 'Expériences' }, cards.map(function (c) {
    return h('a.hub-card.mat-solid', { href: c[1], 'data-reveal': '' }, h('span.n', { text: c[0] }), h('strong.h-2', { text: c[2] }), h('span.muted', { text: c[3] }));
  })));

  // Material system specimen over a busy backdrop, so translucency is visible
  main.appendChild(h('h2.h-2#materials', { text: 'Système de matériaux', 'data-reveal': '', tabindex: '-1' }));
  main.appendChild(h('p.lede', { text: 'Le verre est réservé à la couche de contrôle (navigation, barres d’outils, actions flottantes). Les données restent sur des surfaces pleines.', 'data-reveal': '' }));
  main.appendChild(h('div.mat-demo', { 'data-reveal': '' },
    h('div.mat-frost', h('span.eyebrow', { text: 'A · Verre dépoli clair' }), h('span', { text: 'Navigation, barres d’outils, notifications' })),
    h('div.mat-smoke.is-thick', h('span.eyebrow', { text: 'B · Verre fumé' }), h('span', { text: 'Espace IA, voix, contrôles sombres' })),
    h('div.mat-liquid', h('span.eyebrow', { text: 'C · Verre liquide' }), h('span', { text: 'Action principale, popovers' })),
    h('div.mat-solid', h('span.eyebrow', { text: 'D · Surface pleine' }), h('span', { text: 'Tableaux, montants, formulaires' }))));
  main.appendChild(h('p.muted', { text: 'E · Adaptatif : la barre supérieure s’épaissit quand le contenu défile dessous ; tous les verres basculent en surfaces opaques avec « réduire la transparence », « contraste élevé », les couleurs forcées ou sans backdrop-filter.', 'data-reveal': '' }));

  // Sphere lab
  var labOrb = h('div.orb', { 'aria-hidden': 'true' }, h('canvas'));
  var chip = h('span.state-chip.mat-smoke', { role: 'status', 'aria-live': 'polite', text: 'Prêt' });
  var btns = h('div.state-grid', { role: 'group', 'aria-label': 'États (simulation)' });
  var perf = h('p.lab-perf', { 'aria-live': 'off', text: 'Mesure : —' });
  var micBtn = h('button.btn.btn-ghost.btn-sm', { type: 'button', 'aria-pressed': 'false' }, C.icon('mic'), 'Utiliser mon micro (local)');
  var simBtn = h('button.btn.btn-ghost.btn-sm', { type: 'button', 'aria-pressed': 'false' }, 'Niveau audio de démonstration');
  main.appendChild(h('h2.h-2#sphere-lab', { text: 'Laboratoire de la sphère', 'data-reveal': '', tabindex: '-1' }));
  main.appendChild(h('section.lab.on-dark', { 'aria-labelledby': 'sphere-lab', 'data-reveal': '' }, labOrb,
    h('div', h('p', chip, ' ', h('span.sim-badge', { text: 'États simulés' })),
      h('p.muted', { text: 'WebGL sans dépendance : sphère déformée, réfraction d’un champ lumineux Carbon/Lime, reflets, bandes internes. Rendu à la demande ; ralenti à ~15 i/s au repos, arrêté hors écran.' }),
      btns, h('div.btn-row', micBtn, simBtn), perf)));
  var lab = SeliaOrb.create(labOrb.querySelector('canvas'), { onState: function (s, l) { chip.textContent = l; chip.setAttribute('data-state', s); Array.prototype.forEach.call(btns.children, function (b) { b.setAttribute('aria-pressed', b.getAttribute('data-state') === s ? 'true' : 'false'); }); } });
  SeliaOrb.STATES.forEach(function (s) { btns.appendChild(h('button', { type: 'button', 'data-state': s, 'aria-pressed': 'false', text: SeliaOrb.LABELS[s], onclick: function () { lab.set(s); } })); });
  lab.set('idle');
  micBtn.addEventListener('click', function () {
    if (micBtn.getAttribute('aria-pressed') === 'true') { lab.stopMicrophone(); micBtn.setAttribute('aria-pressed', 'false'); return; }
    lab.useMicrophone().then(function () { micBtn.setAttribute('aria-pressed', 'true'); simBtn.setAttribute('aria-pressed', 'false'); lab.set('listening'); })
      .catch(function () { perf.textContent = 'Micro indisponible ou refusé — aucune donnée audio n’a été capturée.'; });
  });
  simBtn.addEventListener('click', function () { var on = simBtn.getAttribute('aria-pressed') !== 'true'; lab.useSimulatedLevel(on); simBtn.setAttribute('aria-pressed', on ? 'true' : 'false'); micBtn.setAttribute('aria-pressed', 'false'); });
  var iv = setInterval(function () { var s = lab.stats(); perf.textContent = 'Mesure : WebGL ' + (s.webgl ? 'oui' : 'non (repli CSS)') + ' · images ' + s.drawn + ' · intervalle moyen ' + s.avgMs + ' ms · p95 ' + s.p95Ms + ' ms · ' + (s.running ? 'rendu actif' : 'à l’arrêt') + ' · source audio : ' + lab.levelSource; }, 1000);
  window.addEventListener('pagehide', function () { clearInterval(iv); });
  window.__c08Orb = lab;
})();
