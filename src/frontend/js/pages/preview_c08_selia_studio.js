(function () {
  'use strict';

  const STATES = ['idle', 'listening', 'transcribing', 'thinking', 'speaking', 'interrupted', 'handoff'];
  const CAPTIONS = {
    idle: "En attente d'une session vocale ou d'un appel SIP authentifié.",
    listening: 'Capture audio active — détection VAD 16 kHz en cours.',
    transcribing: 'Transcription faster-whisper INT8 locale sur CPU.',
    thinking: 'Orchestration agent Qwen 3.5 4B + outils autoritatifs.',
    speaking: 'Synthèse vocale incrémentale Piper (OutputGuard vérifié).',
    interrupted: 'Barge-in détecté — lecture obsolète annulée (< 301 ms).',
    handoff: 'Transfert humain PJSIP actif — IA mise en silence.'
  };

  const sphere = document.getElementById('organicSphere');
  const pill = document.getElementById('sphereStatePill');
  const caption = document.getElementById('sphereCaption');
  const kpiPipeline = document.getElementById('kpiPipeline');
  const kpiSipLines = document.getElementById('kpiSipLines');
  const telBody = document.querySelector('#telephonyTable tbody');
  const telStatus = document.getElementById('telephonyStatus');
  let stateIdx = 0;

  function setSphereState(st) {
    if (!sphere) return;
    sphere.setAttribute('data-state', st);
    if (pill) pill.textContent = st.toUpperCase();
    if (caption) caption.textContent = CAPTIONS[st] || st;
  }

  document.querySelectorAll('[data-sphere-state]').forEach(function (btn) {
    btn.addEventListener('click', function () {
      setSphereState(btn.getAttribute('data-sphere-state') || 'idle');
    });
  });

  const btnCycle = document.getElementById('btnCycleSphere');
  if (btnCycle) {
    btnCycle.addEventListener('click', function () {
      stateIdx = (stateIdx + 1) % STATES.length;
      setSphereState(STATES[stateIdx]);
    });
  }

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
        telStatus.textContent = 'API Téléphonie (' + rTel.status + ') — authentification requise.';
      }

      const rAn = await window.SalesApi.fetch('/api/v1/analytics/overview', { method: 'GET' });
      if (rAn.ok && kpiPipeline) {
        const an = await rAn.json();
        const val = an.pipeline_value_mad != null ? Number(an.pipeline_value_mad).toLocaleString('fr-FR') + ' MAD' : '0 MAD';
        kpiPipeline.textContent = val;
      }
    } catch (err) {
      if (telStatus) telStatus.textContent = 'Aperçu isolé actif (backend non connecté: ' + err.message + ').';
    }
  }

  const btnRefresh = document.getElementById('btnStudioRefresh');
  if (btnRefresh) btnRefresh.addEventListener('click', syncLiveData);
  syncLiveData();
})();
