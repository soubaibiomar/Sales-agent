(function () {
  'use strict';

  const CAPTIONS = {
    idle: "En attente d'une session vocale ou d'un appel SIP authentifié.",
    listening: 'Capture audio active — détection VAD 16 kHz en cours.',
    transcribing: 'Transcription faster-whisper INT8 locale sur CPU.',
    thinking: 'Orchestration agent Qwen 3.5 4B + outils autoritatifs.',
    executing: 'Exécution vérifiée d\'un outil commercial (CRM / Stock / Devis).',
    speaking: 'Synthèse vocale incrémentale Piper (OutputGuard vérifié).',
    interrupted: 'Barge-in détecté — lecture obsolète annulée (300.9 ms).',
    handoff: 'Transfert humain PJSIP 1001 ↔ 1002 actif — IA mise en silence.',
    error: 'Dégradation contrôlée — bascule vers un conseiller humain.'
  };

  const sphere = document.getElementById('organicSphere');
  const core = document.getElementById('sphereCore');
  const ring1 = document.getElementById('sphereRing1');
  const ring2 = document.getElementById('sphereRing2');
  const pill = document.getElementById('sphereStatePill');
  const caption = document.getElementById('sphereCaption');
  const kpiPipeline = document.getElementById('kpiPipeline');
  const kpiSipLines = document.getElementById('kpiSipLines');
  const telBody = document.querySelector('#telephonyTable tbody');
  const telStatus = document.getElementById('telephonyStatus');

  const reducedMotion = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  let activeTimeline = null;

  function clearSphereTimeline() {
    if (activeTimeline && typeof activeTimeline.kill === 'function') {
      activeTimeline.kill();
      activeTimeline = null;
    }
  }

  function animateSphereState(st) {
    clearSphereTimeline();
    if (reducedMotion || !window.gsap || !core) return;
    const gsap = window.gsap;
    if (st === 'idle') {
      activeTimeline = gsap.timeline({ repeat: -1, yoyo: true })
        .to(core, { scale: 1.05, duration: 2.2, ease: 'sine.inOut' });
    } else if (st === 'listening' || st === 'speaking') {
      activeTimeline = gsap.timeline({ repeat: -1, yoyo: true })
        .to(core, { scale: st === 'speaking' ? 1.2 : 1.12, duration: 0.45, ease: 'sine.inOut' })
        .to(ring1, { scale: 1.24, opacity: 0.85, duration: 0.45, ease: 'sine.inOut' }, 0)
        .to(ring2, { scale: 1.32, opacity: 0.45, duration: 0.6, ease: 'sine.inOut' }, 0);
    } else if (st === 'thinking' || st === 'transcribing' || st === 'executing') {
      activeTimeline = gsap.timeline({ repeat: -1 })
        .to(ring1, { rotation: 360, duration: 2.4, ease: 'none' }, 0)
        .to(ring2, { rotation: -360, duration: 3.6, ease: 'none' }, 0);
    }
  }

  function setSphereState(st) {
    if (!sphere) return;
    sphere.setAttribute('data-state', st);
    if (pill) pill.textContent = st.toUpperCase() + ' · PREVIEW';
    if (caption) caption.textContent = CAPTIONS[st] || st;
    animateSphereState(st);
  }

  // Entrance animations via locally bundled GSAP 3.12.7 (respects prefers-reduced-motion)
  if (!reducedMotion && window.gsap) {
    window.gsap.from('#seliaRibbonLogo', { scale: 0.86, opacity: 0, duration: 0.55, ease: 'power3.out' });
    window.gsap.from('.js-reveal', { y: 14, opacity: 0, duration: 0.5, stagger: 0.07, ease: 'power2.out' });
  }
  setSphereState('idle');

  document.querySelectorAll('[data-sphere-state]').forEach(function (btn) {
    btn.addEventListener('click', function () {
      setSphereState(btn.getAttribute('data-sphere-state') || 'idle');
    });
  });

  document.querySelectorAll('[data-dir]').forEach(function (btn) {
    btn.addEventListener('click', function () {
      const dir = btn.getAttribute('data-dir') || 'direction-c';
      document.body.setAttribute('data-direction', dir);
      document.querySelectorAll('[data-dir]').forEach(function (b) {
        b.classList.toggle('dir-btn--active', b === btn);
      });
    });
  });

  function addCell(tr, val) {
    const td = document.createElement('td');
    td.textContent = String(val == null ? '—' : val);
    tr.appendChild(td);
  }

  async function syncLiveData() {
    if (!window.SalesApi || !window.SalesApi.fetch) return;
    try {
      const rTel = await window.SalesApi.fetch('/api/v1/telephony/configs', { method: 'GET' });
      if (rTel.ok) {
        const data = await rTel.json();
        const items = data.items || [];
        if (kpiSipLines) kpiSipLines.textContent = String(items.length);
        if (telBody) {
          telBody.textContent = '';
          items.forEach(function (it) {
            const tr = document.createElement('tr');
            addCell(tr, it.endpoint_name);
            addCell(tr, it.inbound_destination);
            addCell(tr, it.assigned_agent_role);
            addCell(tr, it.max_concurrent_calls + ' appels');
            addCell(tr, it.human_escalation_ext);
            addCell(tr, it.recording_retention_days + ' j');
            telBody.appendChild(tr);
          });
        }
        if (telStatus) telStatus.textContent = items.length + ' configuration(s) téléphonie chargée(s) depuis PostgreSQL.';
      } else if (telStatus) {
        telStatus.textContent = 'API Téléphonie (' + rTel.status + ') — authentification RS256 requise.';
      }

      const rAn = await window.SalesApi.fetch('/api/v1/analytics/overview', { method: 'GET' });
      if (rAn.ok && kpiPipeline) {
        const an = await rAn.json();
        const val = an.pipeline_value_mad != null ? Number(an.pipeline_value_mad).toLocaleString('fr-FR') + ' MAD' : '0 MAD';
        kpiPipeline.textContent = val;
      }
    } catch (err) {
      if (telStatus) telStatus.textContent = 'Aperçu isolé actif (API hors ligne : ' + err.message + ').';
    }
  }

  const btnRefresh = document.getElementById('btnStudioRefresh');
  if (btnRefresh) btnRefresh.addEventListener('click', syncLiveData);
  window.addEventListener('beforeunload', clearSphereTimeline);
  syncLiveData();
})();
