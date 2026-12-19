/* Experience 02 — AI Voice Studio. The sphere states here are SIMULATED for design review and are labelled so.
   Production wiring map (documented in the implementation report): mic capture → listening, ASR partials →
   transcribing, model turn → thinking, tool call → executing, TTS playback → speaking, barge-in → interrupted,
   handoff event → handoff, socket error → error. */
(function () {
  'use strict';
  var C = window.C08, D = window.C08Data, h = C.h;
  C.mount({ page: 'voice', title: 'Studio vocal', dark: true });
  var main = document.getElementById('main');
  var reduce = C.reducedMotion();

  main.appendChild(h('div.page-head', { 'data-reveal': '' },
    h('div', h('p.eyebrow', { text: 'Studio vocal IA' }), h('h1.h-display', 'Une voix, ', h('em', { text: 'deux rôles' }), '.'),
      h('p.lede', { text: 'Agent vocal client avec divulgation IA et vérification, ou copilote manager authentifié par MFA. Les actions sensibles exigent une confirmation à l’écran.' }))));

  var modeHost = h('div.seg.mat-smoke', { 'aria-label': 'Mode vocal' });
  main.appendChild(h('div', { class: 'mode-row', 'data-reveal': '' }, modeHost));

  var grid = h('div.studio-grid');
  main.appendChild(grid);

  // Left: conversation context
  var ctx = D.context;
  var left = h('section.ctx-panel.mat-smoke', { 'aria-labelledby': 'ctxTitle', 'data-reveal': '' },
    h('h2.h-2#ctxTitle', { text: 'Contexte de conversation' }), h('hr.rule'),
    h('dl',
      h('div', h('dt', { text: 'Langue détectée' }), h('dd', { text: ctx.language })),
      h('div', h('dt', { text: 'Stratégie commerciale' }), h('dd', { text: ctx.strategy })),
      h('div', h('dt', { text: 'Intention client' }), h('dd', { text: ctx.intent })),
      h('div', h('dt', { text: 'Objections détectées' }), h('dd', ctx.objections.map(function (o) { return h('span.tag', { text: o }); }))),
      h('div', h('dt', { text: 'Prochaine action suggérée' }), h('dd', { text: ctx.nextAction }), h('dd', C.prov('heuristic')))));
  grid.appendChild(left);

  // Center: sphere stage + floating liquid control dock
  var orbHost = h('div.orb', { 'aria-hidden': 'true' }, h('canvas'));
  var chip = h('span.state-chip.mat-smoke', { role: 'status', 'aria-live': 'polite', text: 'Prêt' });
  var meter = h('div.level-meter', { 'aria-hidden': 'true' }, [0, 1, 2, 3, 4, 5, 6, 7].map(function () { return h('i'); }));
  var micBtn = h('button.ctl.is-primary.flex-press', { type: 'button', 'aria-pressed': 'false', 'aria-label': 'Démarrer l’écoute' }, C.icon('mic'));
  var bargeBtn = h('button.ctl.flex-press', { type: 'button', 'aria-label': 'Interrompre la réponse' }, C.icon('pause'));
  var handBtn = h('button.ctl.flex-press', { type: 'button', 'aria-label': 'Transférer vers un conseiller' }, C.icon('handoff'));
  var volBtn = h('button.ctl.flex-press', { type: 'button', 'aria-pressed': 'true', 'aria-label': 'Sortie audio active' }, C.icon('volume'));
  var endBtn = h('button.ctl.is-danger.flex-press', { type: 'button', 'aria-label': 'Terminer la session' }, C.icon('end'));
  var stage = h('section.studio-stage', { 'aria-label': 'Sphère IA et commandes', 'data-reveal': '' },
    orbHost, h('div.studio-label', chip),
    h('div.control-dock.mat-liquid.is-dark', { role: 'toolbar', 'aria-label': 'Commandes de session' }, volBtn, bargeBtn, micBtn, handBtn, endBtn),
    meter);
  grid.appendChild(stage);

  // Right: live transcript (smoked glass AI panel)
  var tList = h('ol.transcript', { 'aria-live': 'polite', 'aria-label': 'Transcription en direct' });
  grid.appendChild(h('section.ctx-panel.mat-smoke', { 'aria-labelledby': 'trTitle', 'data-reveal': '' },
    h('div.panel-head', h('h2.h-2#trTitle', { text: 'Transcription en direct' })), tList));

  // State lab: the nine states, explicitly simulated
  var stateBtns = h('div.state-grid', { role: 'group', 'aria-label': 'États de la sphère (simulation)' });
  main.appendChild(h('section.ctx-panel.mat-smoke', { 'aria-labelledby': 'labTitle', 'data-reveal': '', class: 'state-lab' },
    h('div.panel-head', h('h2.h-2#labTitle', { text: 'États de la sphère' }), h('span.sim-badge', { text: 'États simulés' })),
    h('p.muted', { text: 'Ces boutons forcent un état pour la revue visuelle. En production, seuls les événements réels de la session vocale changent l’état.' }),
    stateBtns));

  var orb = window.SeliaOrb ? SeliaOrb.create(orbHost.querySelector('canvas'), { onState: function (s, label) { chip.textContent = label; chip.setAttribute('data-state', s); syncBtns(s); } }) : null;
  SeliaOrb.STATES.forEach(function (s) {
    stateBtns.appendChild(h('button', { type: 'button', 'aria-pressed': 'false', 'data-state': s, text: SeliaOrb.LABELS[s], onclick: function () { stopScript(); setLevelSource(s); orb.set(s); } }));
  });
  function syncBtns(s) { Array.prototype.forEach.call(stateBtns.children, function (b) { b.setAttribute('aria-pressed', b.getAttribute('data-state') === s ? 'true' : 'false'); }); }
  function setLevelSource(s) { orb.useSimulatedLevel(s === 'listening' || s === 'speaking'); }
  orb.set('idle');

  // level meter mirrors the (simulated) level the sphere receives
  var meterRaf = 0;
  function meterLoop(t) {
    var bars = meter.children, src = orb.levelSource;
    for (var i = 0; i < bars.length; i++) {
      var v = src === 'none' ? 0 : Math.max(0, Math.sin(t / 110 + i * 0.9) * Math.sin(t / 420 + i)) * (src === 'none' ? 0 : 1);
      bars[i].style.height = (3 + v * 18).toFixed(1) + 'px';
    }
    meterRaf = reduce ? 0 : requestAnimationFrame(meterLoop);
  }
  if (!reduce) meterRaf = requestAnimationFrame(meterLoop);

  // Scripted simulated turn: listening → transcribing → thinking → executing → speaking → listening
  var timers = [], turn = 0;
  function stopScript() { timers.forEach(clearTimeout); timers = []; micBtn.setAttribute('aria-pressed', 'false'); }
  function say(item) {
    var li = h('li.' + item.who, h('span.who', { text: item.who === 'agent' ? 'Selia (IA)' : 'Client' + (item.lang ? ' · ' + item.lang : '') }), h('div.bubble', { text: item.text }),
      item.tag ? h('span.note', { text: item.tag + (item.signal ? ' · ' + item.signal : '') }) : null);
    tList.appendChild(li); tList.scrollTop = tList.scrollHeight;
    if (window.gsap && !reduce) gsap.from(li, { opacity: 0, y: 8, duration: .3, ease: 'power2.out' });
  }
  say(D.transcript[0]);
  function runTurn() {
    stopScript(); micBtn.setAttribute('aria-pressed', 'true');
    var c = D.transcript[1 + (turn % 2) * 2], a = D.transcript[2 + (turn % 2) * 2]; turn++;
    var seq = [['listening', 0], ['transcribing', 2200], ['thinking', 3300], ['executing', 4600], ['speaking', 5600], ['listening', 9200]];
    seq.forEach(function (st) {
      timers.push(setTimeout(function () {
        setLevelSource(st[0]); orb.set(st[0]);
        if (st[0] === 'transcribing' && c) say(c);
        if (st[0] === 'speaking' && a) say(a);
      }, st[1]));
    });
    timers.push(setTimeout(function () { micBtn.setAttribute('aria-pressed', 'false'); }, 9300));
  }
  micBtn.addEventListener('click', function () { if (micBtn.getAttribute('aria-pressed') === 'true') { stopScript(); orb.useSimulatedLevel(false); orb.set('idle'); } else runTurn(); });
  bargeBtn.addEventListener('click', function () { stopScript(); orb.useSimulatedLevel(false); orb.set('interrupted'); });
  handBtn.addEventListener('click', function () { stopScript(); orb.useSimulatedLevel(false); orb.set('handoff'); });
  endBtn.addEventListener('click', function () { stopScript(); orb.useSimulatedLevel(false); orb.set('idle'); });
  volBtn.addEventListener('click', function () { var on = volBtn.getAttribute('aria-pressed') !== 'true'; volBtn.setAttribute('aria-pressed', on ? 'true' : 'false'); volBtn.setAttribute('aria-label', on ? 'Sortie audio active' : 'Sortie audio coupée'); });

  C.segmented(modeHost, [{ label: 'Agent vocal client', value: 'customer' }, { label: 'Copilote manager', value: 'manager' }], function (v) {
    document.getElementById('ctxTitle').textContent = v === 'manager' ? 'Contexte du copilote (MFA active)' : 'Contexte de conversation';
    stopScript(); orb.useSimulatedLevel(false); orb.set('idle');
  });

  window.addEventListener('pagehide', function () { stopScript(); if (meterRaf) cancelAnimationFrame(meterRaf); });
  window.__c08Orb = orb; // exposed for performance measurement in the preview only
})();
