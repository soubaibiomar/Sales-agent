/* Selia — MLOps & Intelligence Prédictive: overview, lead score and drift simulation through the authenticated
 * bridge (/api/v1/mlops). Every figure comes from the service; without an answer the page says why and shows none. */
(function () {
  'use strict';
  const V = window.SalesViews, L = window.SeliaList;
  const $ = (id) => document.getElementById(id);
  const num = (v, digits) => (v == null || isNaN(Number(v)) ? '—' : Number(v).toLocaleString('fr-FR', { minimumFractionDigits: digits, maximumFractionDigits: digits }));

  function showBanner(text, isError) {
    $('mlopsBanner').textContent = text;
    $('mlopsBanner').className = 'mlops-banner ' + (isError ? 'err' : 'ok');
    $('mlopsBanner').hidden = !text;
  }

  /** A refusal can be the role or the missing second factor; an outage means the ML stack is not running. */
  function reason(res) {
    if (res.status === 503 || res.status === 502 || res.status === 504) return 'Le service prédictif n’est pas démarré ou n’est pas configuré pour votre organisation (erreur ' + res.status + ').';
    return V.actionError(res);
  }

  function renderKpis(d) {
    const champ = d.champion || {}, drift = d.drift_summary || {}, late = d.delayed_evaluation || {};
    $('mlopsKpis').innerHTML =
      L.kpi('sparkle', '', 'Modèle en service', V.esc(champ.version ? 'v' + champ.version : '—'), champ.algorithm || 'Aucun modèle chargé') +
      L.kpi('target', '', 'ROC-AUC (test)', V.esc(num(champ.test_roc_auc, 4)), 'Validation : ' + num(champ.val_roc_auc, 4)) +
      L.kpi('chart', 'sand', 'Dérive (PSI max.)', V.esc(num((drift.custom_controls || {}).max_psi, 2)), !drift.custom_controls ? 'Aucun rapport' : drift.overall_drift_alert ? 'Alerte de dérive' : 'Distribution stable') +
      L.kpi('doc', 'terra', 'Exactitude constatée', late.accuracy != null ? V.esc(num(late.accuracy * 100, 1)) + '<small>%</small>' : '—', (late.labeled_count || 0) + ' résultat(s) connu(s)');
  }

  function renderModels(d) {
    const rows = (d.training_summary && d.training_summary.comparison) || [];
    if (!rows.length) V.rowState($('experimentRows'), 4, 'empty', 'Aucune comparaison enregistrée.');
    else $('experimentRows').innerHTML = rows.map(r => '<tr><td data-label=""><strong>' + V.esc(r.algorithm) + '</strong></td><td data-label="ROC-AUC (validation)" class="num">' + V.esc(num(r.val_roc_auc, 4)) + '</td>' +
      '<td data-label="F1 (validation)" class="num">' + V.esc(num(r.val_f1, 4)) + '</td><td data-label="Brier (validation)" class="num">' + V.esc(num(r.val_brier, 4)) + '</td></tr>').join('');
    const fc = d.forecasting_summary, ch = d.churn_summary, notes = [];
    if (fc) notes.push('Prévision des ventes (' + fc.winner_algorithm + ') : erreur moyenne de ' + num((fc.winner_test_metrics || {}).test_mae, 0) + ' MAD sur le jeu de test, données synthétiques.');
    if (ch) notes.push('Départ des clients (' + ch.winner_algorithm + ') : ROC-AUC de ' + num((ch.winner_test_metrics || {}).test_roc_auc, 4) + ' sur le jeu de test, données synthétiques.');
    $('submodelsBox').innerHTML = notes.map(n => '<p class="px-note">' + V.esc(n) + '</p>').join('');
  }

  function renderDrift(d) {
    const drift = d.drift_summary, late = d.delayed_evaluation || {};
    $('driftMetricsBox').textContent = drift && drift.evidently
      ? drift.evidently.number_of_drifted_columns + ' colonne(s) en dérive sur ' + drift.evidently.number_of_columns + ' (Evidently). PSI maximal : ' + num((drift.custom_controls || {}).max_psi, 2) + '. ' + (drift.overall_drift_alert ? 'Alerte active.' : 'Pas d’alerte.')
      : 'Aucun rapport de dérive.';
    $('delayedEvalBox').textContent = late.labeled_count
      ? late.labeled_count + ' prédiction(s) comparée(s) au résultat réel. Exactitude : ' + num(late.accuracy, 3) + '. F1 : ' + num(late.f1, 3) + '.'
      : 'Aucune prédiction n’a encore de résultat réel.';
  }

  function renderHistory(d) {
    const rows = d.recent_predictions || [];
    if (!rows.length) { V.rowState($('historyRows'), 7, 'empty', 'Aucune prédiction pour votre organisation.'); return; }
    $('historyRows').innerHTML = rows.map(r => '<tr><td data-label=""><code>' + V.esc(String(r.prediction_id || '—').slice(0, 12)) + '</code></td><td data-label="Lead">' + V.esc(r.lead_id || '—') + '</td>' +
      '<td data-label="Source">' + V.esc(r.feature_source || '—') + '</td><td data-label="Version">' + V.esc(r.model_version ? 'v' + r.model_version : '—') + '</td>' +
      '<td data-label="Résultat" class="num">' + V.esc(r.probability != null ? num(r.probability, 3) : num(r.predicted_value, 2)) + '</td><td data-label="Latence" class="num">' + V.esc(num(r.latency_ms, 1)) + ' ms</td>' +
      '<td data-label="Résultat réel">' + V.esc(r.actual_label != null ? r.actual_label : r.actual_value != null ? r.actual_value : 'En attente') + '</td></tr>').join('');
  }

  const call = (path, body) => V.getJson('/api/v1/mlops' + path, body === undefined ? undefined
    : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });

  async function refresh() {
    const user = window.SalesApi.user() || {};
    $('mlopsTenantBadge').textContent = $('historyTenantTag').textContent = user.tenantId || '—';
    $('mlopsUserBadge').textContent = user.email || user.fullName || '—';
    const res = await call('/overview');
    document.querySelectorAll('[data-panel]').forEach(p => { p.hidden = !res.ok; });
    if (!res.ok) {
      $('mlopsKpis').innerHTML = res.status === 403 ? V.restrictedHtml() : '<p class="data-state data-state--error" role="alert">' + V.esc(reason(res)) + '</p>';
      return;
    }
    renderKpis(res.data); renderModels(res.data); renderDrift(res.data); renderHistory(res.data);
  }

  async function score(path, body) {
    $('leadScoreOutput').textContent = 'Calcul en cours…';
    const res = await call(path, body);
    $('leadScoreOutput').textContent = res.ok ? JSON.stringify(res.data, null, 2) : reason(res);
    if (res.ok) refresh();
  }

  function init() {
    window.SeliaPrecision.gate($('btnSimDrift'), 'ai:manage');
    $('leadScoreForm').addEventListener('submit', (e) => {
      e.preventDefault();
      const n = (id) => Number($(id).value);
      score('/predict/lead', { lead_id: 'UI-' + Date.now(), estimated_amount_mad: n('fAmount'), discount_pct: n('fDiscount'), interactions_count: n('fInteractions'),
        response_time_hours: n('fResponse'), days_in_stage: n('fDays'), account_tenure_months: n('fTenure'), has_voice_contact: $('fChannel').value === 'voice' ? 1 : 0,
        channel: $('fChannel').value, segment: $('fSegment').value, region: 'casablanca' });
    });
    $('btnFeastPredict').addEventListener('click', () => score('/predict/lead/by-id', { lead_id: 'LEAD-10000' }));
    $('btnSimDrift').addEventListener('click', async () => {
      const res = await V.getJson('/api/v1/mlops/monitoring/drift/simulate', { method: 'POST' });
      showBanner(res.ok ? 'Simulation terminée. PSI maximal : ' + num(((res.data || {}).custom_controls || {}).max_psi, 2) + '.' : reason(res), !res.ok);
      if (res.ok) refresh();
    });
    document.querySelectorAll('[data-tool-port]').forEach(b => b.addEventListener('click', () => {
      window.open('http://127.0.0.1:' + b.getAttribute('data-tool-port') + (b.getAttribute('data-tool-path') || '/'), '_blank', 'noopener,noreferrer');
    }));
    $('btnRefreshOverview').addEventListener('click', refresh);
    refresh();
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init); else init();
})();
