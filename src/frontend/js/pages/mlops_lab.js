(function () {
  'use strict';

  const els = {
    tenantBadge: document.getElementById('mlopsTenantBadge'),
    userBadge: document.getElementById('mlopsUserBadge'),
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

  function showBanner(msg, isError) {
    els.banner.textContent = msg;
    els.banner.className = 'mlops-banner show ' + (isError ? 'err' : 'ok');
  }

  function hydrateIdentity() {
    const sess = window.SalesApi && window.SalesApi.session ? window.SalesApi.session() : null;
    if (sess) {
      if (els.tenantBadge) els.tenantBadge.textContent = sess.tenant_id || '—';
      if (els.userBadge) els.userBadge.textContent = sess.email || sess.full_name || '—';
      if (els.histTag) els.histTag.textContent = sess.tenant_id || '—';
    }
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
    els.histTag.textContent = data.selia_tenant_id || data.tenant_id || '—';
    els.histBody.textContent = '';
    (data.recent_predictions || []).forEach(function (item) {
      const tr = document.createElement('tr');
      addCell(tr, item.prediction_id);
      addCell(tr, item.lead_id || '—');
      addCell(tr, item.feature_source);
      addCell(tr, 'v' + item.model_version);
      addCell(tr, item.probability != null ? Number(item.probability).toFixed(3) : (item.predicted_value != null ? Number(item.predicted_value).toFixed(2) : '—'));
      addCell(tr, Number(item.latency_ms).toFixed(1) + ' ms');
      addCell(tr, item.actual_label != null ? item.actual_label : (item.actual_value != null ? item.actual_value : 'En attente'));
      els.histBody.appendChild(tr);
    });
  }

  async function apiCall(path, options) {
    const res = await window.SalesApi.fetch('/api/v1/mlops' + path, options || {});
    let body = {};
    try {
      body = await res.json();
    } catch (_) {
      body = { detail: 'Réponse non JSON (HTTP ' + res.status + ')' };
    }
    return { res: res, body: body };
  }

  async function refreshOverview() {
    hydrateIdentity();
    try {
      const out = await apiCall('/overview', { method: 'GET' });
      if (!out.res.ok) {
        showBanner('Pont MLOps (' + out.res.status + '): ' + (out.body.detail || 'Erreur'), true);
        return;
      }
      renderKpis(out.body);
      renderExperiments(out.body);
      renderDriftAndDelayed(out.body);
      renderHistory(out.body);
      showBanner('Connecté via Selia RS256 — Tenant: ' + (out.body.selia_tenant_id || out.body.tenant_id), false);
    } catch (err) {
      showBanner('Impossible de joindre /api/v1/mlops/overview (' + err.message + ').', true);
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
    const out = await apiCall('/predict/lead', {
      method: 'POST',
      body: JSON.stringify(payload)
    });
    els.leadOut.textContent = JSON.stringify(out.body, null, 2);
    if (out.res.ok) refreshOverview();
  });

  els.btnFeast.addEventListener('click', async function () {
    const out = await apiCall('/predict/lead/by-id', {
      method: 'POST',
      body: JSON.stringify({ lead_id: 'LEAD-10000' })
    });
    els.leadOut.textContent = JSON.stringify(out.body, null, 2);
    if (out.res.ok) refreshOverview();
  });

  els.btnDrift.addEventListener('click', async function () {
    const out = await apiCall('/monitoring/drift/simulate', { method: 'POST' });
    if (out.res.ok) {
      showBanner('Simulation Drift terminée — Max PSI: ' + out.body.custom_controls.max_psi, false);
      refreshOverview();
    } else {
      showBanner('Simulation drift refusée (' + out.res.status + '): ' + (out.body.detail || 'Accès refusé'), true);
    }
  });

  document.querySelectorAll('.tool-pill[data-tool-port]').forEach(function (btn) {
    btn.addEventListener('click', function () {
      const port = btn.getAttribute('data-tool-port');
      const path = btn.getAttribute('data-tool-path') || '/';
      if (/^\d{2,5}$/.test(port || '')) {
        window.open('http://127.0.0.1:' + port + path, '_blank', 'noopener,noreferrer');
      }
    });
  });

  els.btnRefresh.addEventListener('click', refreshOverview);
  refreshOverview();
})();
