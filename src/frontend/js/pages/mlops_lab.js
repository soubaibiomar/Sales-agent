(function () {
  'use strict';

  const els = {
    apiUrl: document.getElementById('mlopsApiUrl'),
    tenant: document.getElementById('mlopsTenant'),
    apiKey: document.getElementById('mlopsApiKey'),
    btnRefresh: document.getElementById('btnRefreshOverview'),
    banner: document.getElementById('mlopsBanner'),
    kpis: document.getElementById('mlopsKpis'),
    leadForm: document.getElementById('leadScoreForm'),
    btnFeast: document.getElementById('btnFeastPredict'),
    leadOut: document.getElementById('leadScoreOutput'),
    expBody: document.querySelector('#experimentsTable tbody'),
    submodels: document.getElementById('submodelsBox'),
    driftBox: document.getElementById('driftMetricsBox'),
    delayedBox: document.getElementById('delayedEvalBox'),
    btnDrift: document.getElementById('btnSimDrift'),
    histBody: document.querySelector('#historyTable tbody'),
    histTag: document.getElementById('historyTenantTag')
  };

  const savedKey = sessionStorage.getItem('selia_mlops_key');
  if (savedKey && els.apiKey) els.apiKey.value = savedKey;

  function showBanner(msg, isError) {
    els.banner.textContent = msg;
    els.banner.className = 'mlops-banner show ' + (isError ? 'err' : 'ok');
  }

  function headers() {
    const key = (els.apiKey.value || '').trim();
    if (key) sessionStorage.setItem('selia_mlops_key', key);
    return {
      'Content-Type': 'application/json',
      'X-API-Key': key,
      'X-Tenant-ID': els.tenant.value
    };
  }

  function baseUrl() {
    return (els.apiUrl.value || 'http://127.0.0.1:8090').replace(/\/+$/, '');
  }

  function addCell(tr, text) {
    const td = document.createElement('td');
    td.textContent = String(text == null ? '—' : text);
    tr.appendChild(td);
  }

  function renderKpis(data) {
    els.kpis.textContent = '';
    const champ = data.champion || {};
    const drift = data.drift_summary || {};
    const delayed = data.delayed_evaluation || {};
    const cards = [
      {
        label: 'Modèle Champion Actif',
        val: champ.version ? 'v' + champ.version : 'N/A',
        sub: champ.algorithm || 'Non chargé'
      },
      {
        label: 'Test ROC-AUC (Held-out)',
        val: champ.test_roc_auc != null ? Number(champ.test_roc_auc).toFixed(4) : 'N/A',
        sub: 'Val ROC-AUC: ' + (champ.val_roc_auc != null ? Number(champ.val_roc_auc).toFixed(4) : 'N/A')
      },
      {
        label: 'Drift Statistique (Max PSI)',
        val: drift.custom_controls ? Number(drift.custom_controls.max_psi).toFixed(2) : 'N/A',
        sub: drift.overall_drift_alert ? 'ALERTE DRIFT ACTIVE' : 'Distribution stable'
      },
      {
        label: 'Vérité Terrain Différée',
        val: delayed.accuracy != null ? (Number(delayed.accuracy) * 100).toFixed(1) + '%' : 'En attente',
        sub: 'Échantillons labellisés: ' + (delayed.labeled_count || 0)
      }
    ];
    cards.forEach(function (c) {
      const box = document.createElement('div');
      box.className = 'mlops-kpi';
      const l = document.createElement('div');
      l.className = 'mlops-kpi-label';
      l.textContent = c.label;
      const v = document.createElement('div');
      v.className = 'mlops-kpi-value';
      v.textContent = c.val;
      const s = document.createElement('div');
      s.className = 'mlops-kpi-sub';
      s.textContent = c.sub;
      box.append(l, v, s);
      els.kpis.appendChild(box);
    });
  }

  function renderExperiments(data) {
    els.expBody.textContent = '';
    const rows = (data.training_summary && data.training_summary.comparison) || [];
    rows.forEach(function (r) {
      const tr = document.createElement('tr');
      addCell(tr, r.algorithm);
      addCell(tr, r.val_roc_auc);
      addCell(tr, r.val_f1);
      addCell(tr, r.val_brier);
      els.expBody.appendChild(tr);
    });

    els.submodels.textContent = '';
    const fc = data.forecasting_summary;
    if (fc) {
      const box = document.createElement('div');
      box.className = 'mlops-metrics-box';
      box.textContent = 'Prévision Ventes (' + fc.winner_algorithm + ', split chronologique): Test MAE = ' +
        fc.winner_test_metrics.test_mae + ' MAD (SYNTHETIC)';
      els.submodels.appendChild(box);
    }
    const ch = data.churn_summary;
    if (ch) {
      const box = document.createElement('div');
      box.className = 'mlops-metrics-box';
      box.textContent = 'Churn Client (' + ch.winner_algorithm + ', fenêtre 90j/30j): Test ROC-AUC = ' +
        ch.winner_test_metrics.test_roc_auc + ' (SYNTHETIC)';
      els.submodels.appendChild(box);
    }
  }

  function renderDriftAndDelayed(data) {
    const d = data.drift_summary;
    if (d && d.evidently) {
      els.driftBox.textContent = 'Evidently: ' + d.evidently.number_of_drifted_columns + '/' +
        d.evidently.number_of_columns + ' colonnes en drift | Max PSI: ' +
        d.custom_controls.max_psi + ' | Alerte: ' + (d.overall_drift_alert ? 'OUI' : 'NON');
    } else {
      els.driftBox.textContent = 'Aucun rapport de drift généré.';
    }

    const del = data.delayed_evaluation || {};
    els.delayedBox.textContent = 'Évaluation différée (' + (del.status || 'N/A') + '): ' +
      (del.labeled_count || 0) + ' prédictions labellisées | Accuracy: ' +
      (del.accuracy != null ? del.accuracy : 'N/A') + ' | F1: ' +
      (del.f1 != null ? del.f1 : 'N/A');
  }

  function renderHistory(data) {
    els.histTag.textContent = data.tenant_id || els.tenant.value;
    els.histBody.textContent = '';
    (data.recent_predictions || []).forEach(function (item) {
      const tr = document.createElement('tr');
      addCell(tr, item.prediction_id);
      addCell(tr, item.lead_id || '—');
      addCell(tr, item.feature_source);
      addCell(tr, 'v' + item.model_version);
      addCell(tr, Number(item.probability).toFixed(3));
      addCell(tr, Number(item.latency_ms).toFixed(1) + ' ms');
      addCell(tr, item.actual_label != null ? item.actual_label : 'En attente');
      els.histBody.appendChild(tr);
    });
  }

  async function refreshOverview() {
    try {
      const res = await fetch(baseUrl() + '/overview', { headers: headers() });
      const body = await res.json();
      if (!res.ok) {
        showBanner('API MLOps (' + res.status + '): ' + (body.detail || 'Erreur'), true);
        return;
      }
      renderKpis(body);
      renderExperiments(body);
      renderDriftAndDelayed(body);
      renderHistory(body);
      showBanner('Connecté à Selia MLOps API (' + baseUrl() + ') — Tenant: ' + body.tenant_id, false);
    } catch (err) {
      showBanner('Impossible de joindre ' + baseUrl() + ' (' + err.message + '). Vérifiez la stack Docker/Uvicorn.', true);
    }
  }

  els.leadForm.addEventListener('submit', async function (e) {
    e.preventDefault();
    const payload = {
      lead_id: 'UI-' + Date.now(),
      estimated_amount_mad: Number(document.getElementById('fAmount').value),
      discount_pct: Number(document.getElementById('fDiscount').value),
      interactions_count: Number(document.getElementById('fInteractions').value),
      response_time_hours: Number(document.getElementById('fResponse').value),
      days_in_stage: Number(document.getElementById('fDays').value),
      account_tenure_months: Number(document.getElementById('fTenure').value),
      has_voice_contact: document.getElementById('fChannel').value === 'voice' ? 1 : 0,
      channel: document.getElementById('fChannel').value,
      segment: document.getElementById('fSegment').value,
      region: 'casablanca'
    };
    const res = await fetch(baseUrl() + '/predict', {
      method: 'POST',
      headers: headers(),
      body: JSON.stringify(payload)
    });
    const body = await res.json();
    els.leadOut.textContent = JSON.stringify(body, null, 2);
    if (res.ok) refreshOverview();
  });

  els.btnFeast.addEventListener('click', async function () {
    const res = await fetch(baseUrl() + '/predict/by-lead', {
      method: 'POST',
      headers: headers(),
      body: JSON.stringify({ lead_id: 'LEAD-10000' })
    });
    const body = await res.json();
    els.leadOut.textContent = JSON.stringify(body, null, 2);
    if (res.ok) refreshOverview();
  });

  els.btnDrift.addEventListener('click', async function () {
    const res = await fetch(baseUrl() + '/monitoring/drift/simulate', {
      method: 'POST',
      headers: headers()
    });
    const body = await res.json();
    if (res.ok) {
      showBanner('Simulation Drift terminée — Max PSI: ' + body.custom_controls.max_psi, false);
      refreshOverview();
    } else {
      showBanner('Erreur simulation drift: ' + (body.detail || res.status), true);
    }
  });

  els.btnRefresh.addEventListener('click', refreshOverview);
  els.tenant.addEventListener('change', refreshOverview);

  refreshOverview();
})();
