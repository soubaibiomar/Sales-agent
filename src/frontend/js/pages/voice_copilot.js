/* Selia — Copilote vocal manager (C08 studio composition). Questions go to POST /api/v1/voice/copilot/command;
 * sensitive actions return a preview and are only executed after a TOTP confirmation
 * (POST /api/v1/voice/copilot/confirm-action, verified server-side). Text via textContent.
 * Sphere state follows the real request lifecycle only:
 *   command request in flight -> thinking; response -> idle; refused/failed -> error;
 *   confirmed action request in flight -> executing; result -> idle; refused -> error. */
(function () {
  'use strict';
  const V = window.SalesViews, UI = window.SalesAI;
  const $ = (id) => document.getElementById(id);
  let pendingActionToken = null, busy = false;
  const sphereHost = $('copilotSphere');
  const sphere = (window.SeliaSphere && sphereHost) ? window.SeliaSphere.mount(sphereHost, { initial: 'idle', label: $('sphereLabel') }) : { set: () => {}, destroy: () => {} };

  function addMsg(type, text) {
    const li = document.createElement('li');
    li.className = type;
    if (type !== 'system') {
      const who = document.createElement('span'); who.className = 'who';
      who.textContent = type === 'copilot' ? 'Copilote Selia' : 'Vous';
      li.appendChild(who);
    }
    const bubble = document.createElement('div'); bubble.className = 'bubble'; bubble.textContent = text;
    li.appendChild(bubble);
    $('copilotFeed').appendChild(li);
    $('copilotFeed').scrollTop = $('copilotFeed').scrollHeight;
  }

  function addActionCard(preview) {
    const li = document.createElement('li'); li.className = 'action';
    const who = document.createElement('span'); who.className = 'who'; who.textContent = 'Action proposée';
    const bubble = document.createElement('div'); bubble.className = 'bubble';
    const title = document.createElement('strong'); title.textContent = 'Confirmation MFA requise';
    const summary = document.createElement('span'); summary.textContent = preview.summary || preview.action_type || '';
    const risk = document.createElement('span'); risk.className = 'who'; risk.textContent = ' · Risque : ' + (preview.risk_level || '—');
    bubble.append(title, summary, risk);
    li.append(who, bubble);
    $('copilotFeed').appendChild(li);
  }

  function setBusy(b) {
    busy = b;
    $('sendBtn').disabled = b;
    document.querySelectorAll('[data-query]').forEach(x => { x.disabled = b; });
  }

  async function send(text) {
    text = (text || $('commandInput').value).trim();
    if (!text || busy) return;
    addMsg('manager', text);
    $('commandInput').value = '';
    setBusy(true);
    sphere.set('thinking');
    const res = await V.getJson('/api/v1/voice/copilot/command', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ command_text: text }) });
    setBusy(false);
    if (!res.ok) {
      sphere.set('error', res.status === 403 ? 'Accès refusé' : 'Commande refusée');
      addMsg('system', res.status === 403 ? "Votre rôle n'a pas accès au copilote." : 'Commande refusée : ' + V.errorText(res));
      return;
    }
    sphere.set('idle');
    addMsg('copilot', res.data.insight_text || '');
    $('ctxLast').textContent = new Date().toLocaleTimeString('fr-FR', { hour: '2-digit', minute: '2-digit' });
    if (res.data.requires_confirmation && res.data.action_preview) {
      pendingActionToken = res.data.action_preview.action_token;
      addActionCard(res.data.action_preview);
      UI.openModal('mfaModal');
    }
  }

  async function confirm() {
    const code = $('mfaInput').value.trim();
    if (!pendingActionToken) return;
    if (!/^[0-9]{6}$/.test(code)) { addMsg('system', 'Saisissez le code à 6 chiffres pour confirmer.'); return; }
    $('mfaModal').hidden = true; $('mfaInput').value = '';
    sphere.set('executing');
    const res = await V.getJson('/api/v1/voice/copilot/confirm-action', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action_token: pendingActionToken, totp_code: code, confirmed: true }) });
    if (!res.ok) { sphere.set('error', 'Confirmation refusée'); addMsg('system', 'Confirmation refusée : ' + V.errorText(res)); return; }
    pendingActionToken = null;
    sphere.set('idle');
    addMsg('copilot', res.data.message || 'Action exécutée.');
  }

  function init() {
    $('commandForm').addEventListener('submit', (e) => { e.preventDefault(); send(); });
    document.querySelectorAll('[data-query]').forEach(b => b.addEventListener('click', () => send(b.getAttribute('data-query'))));
    $('confirmActionBtn').addEventListener('click', confirm);
    window.addEventListener('pagehide', () => sphere.destroy());
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init); else init();
})();
