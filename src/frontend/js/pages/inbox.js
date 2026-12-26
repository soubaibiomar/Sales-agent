/* Selia — Conversations: inbox (list, timeline, reply), human takeover and release, and an on-demand AI copilot
 * brief. Suggestions are drafts that are only sent when the agent clicks "Envoyer" (AGENTS.md invariant 2).
 * Takeover and release show at once and are undone if the server refuses. All text is escaped. */
(function () {
  'use strict';
  const V = window.SalesViews, UI = window.SalesAI, P = window.SeliaPrecision;
  const $ = (id) => document.getElementById(id);
  const CHANNEL = { WHATSAPP: 'WhatsApp', WEB_CHAT: 'Web', WEBCHAT: 'Web', WEB: 'Web', EMAIL: 'E-mail', VOICE: 'Téléphone', VOICE_SIP: 'Téléphone', SIP: 'Téléphone', SMS: 'SMS' };
  const SENT = { POSITIVE: ['Positif', 'ok'], NEUTRAL: ['Neutre', 'neutral'], NEGATIVE: ['Négatif', 'danger'], MIXED: ['Mitigé', 'warn'] };
  const AUTHOR = { AI_BOT: 'Assistant IA', AGENT: 'Agent', SYSTEM: 'Selia' };
  const HINT = '<p class="cell-sub">Générez une suggestion à partir de l’historique de la conversation.</p>';
  let convs = [], current = null, suggestion = '', busy = false;

  const channel = (c) => CHANNEL[c.channel_type] || c.channel_type;
  const nameOf = (c) => c.contact_name || c.channel_identifier || 'Contact';
  const url = (c, action) => '/api/v1/inbox/conversations/' + encodeURIComponent(c.id) + '/' + action;
  const post = (body) => ({ method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}) });

  function renderList() {
    const ch = $('channelFilter').value, st = $('statusFilter').value;
    const rows = convs.filter(c => (!ch || channel(c) === ch) && (!st || c.status === st));
    const waiting = convs.filter(c => c.status === 'HUMAN_PENDING').length;
    $('convCount').textContent = '(' + rows.length + ')';
    $('waitCount').textContent = waiting ? waiting + (waiting > 1 ? ' conversations attendent' : ' conversation attend') + ' un agent' : 'Aucune conversation n’attend un agent';
    $('convList').innerHTML = rows.length ? rows.map(c => '<li><button type="button" class="conv" data-conv="' + V.esc(c.id) + '" aria-current="' + (!!current && current.id === c.id) + '">' +
        '<span class="avatar-initials ' + V.tone(c.id) + '">' + V.esc(V.initials(nameOf(c))) + '</span>' +
        '<span class="conv-main"><span class="name">' + V.esc(nameOf(c)) + '</span><span class="chan">' + V.esc(channel(c)) + ' · ' + V.esc(V.statusLabel(c.status)) + '</span></span>' +
        '<span class="time">' + V.esc(V.ago(c.last_message_at)) + '</span>' + (c.unread_count ? '<span class="unread" role="img" aria-label="Non lu"></span>' : '') + '</button></li>').join('')
      : '<li class="data-state">' + (convs.length ? 'Aucune conversation pour ce filtre.' : 'Aucune conversation.') + '</li>';
  }

  /** Who answers the customer now, and the one action that changes it. */
  function renderHead() {
    const c = current, human = c.status === 'HUMAN_ACTIVE';
    const lock = !window.SalesApi.can('conversations:handoff') ? 'Votre rôle ne permet pas de prendre ou de rendre une conversation.' : c.status === 'CLOSED' ? 'Cette conversation est fermée.' : '';
    $('threadHead').innerHTML = '<span class="avatar-initials ' + V.tone(c.id) + '">' + V.esc(V.initials(nameOf(c))) + '</span><span class="feed-main"><strong>' + V.esc(nameOf(c)) +
      '</strong><span>' + V.esc(channel(c)) + ' · depuis le ' + V.esc(V.date(c.created_at)) + '</span></span>' +
      '<span class="thread-status">' + V.pill(c.status) + '</span>' +
      '<button type="button" class="btn btn-sm ' + (human ? 'btn-outline' : 'btn-primary') + '" data-control="' + (human ? 'release' : 'handoff') + '"' + (lock ? P.lockAttrs(lock) : '') + (busy ? ' disabled' : '') + '>' +
      (human ? 'Rendre à l’assistant IA' : 'Prendre la main') + '</button>';
    const mayWrite = window.SalesApi.can('conversations:write'), closed = c.status === 'CLOSED';
    $('replyInput').disabled = !mayWrite || closed; $('sendBtn').disabled = !mayWrite || closed;
    $('composerHint').textContent = !mayWrite ? 'Votre rôle permet de lire les conversations, pas d’y répondre.' : closed ? 'Cette conversation est fermée.'
      : human ? 'L’assistant IA est en pause : vous répondez seul à ce client.' : 'L’assistant IA peut aussi répondre. Prenez la main pour répondre seul.';
  }

  async function loadList() {
    const res = await V.getJson('/api/v1/inbox/conversations?limit=200');
    $('inboxGrid').hidden = res.status === 403; $('inboxFilters').hidden = res.status === 403;
    $('inboxDenied').innerHTML = res.status === 403 ? V.restrictedHtml() : '';
    if (res.status === 403) return;
    if (!res.ok) { $('convList').innerHTML = '<li class="data-state data-state--error" role="alert">' + V.esc(V.errorText(res)) + '</li>'; return; }
    convs = V.list(res.data, 'conversations');
    const kept = current && convs.find(c => c.id === current.id);
    current = kept || null;
    renderList();
    if (kept) renderHead(); else if (convs.length) select(convs[0].id);
  }

  function message(m) {
    const inbound = m.sender_type === 'CUSTOMER' || m.sender_type === 'CONTACT', sys = m.sender_type === 'SYSTEM';
    let text = m.content_redacted || m.content;
    if (sys && m.event_type === 'HANDOFF') text = 'Un agent a pris la main. L’assistant IA est en pause.';
    if (sys && m.event_type === 'STATUS_CHANGE') text = 'Conversation rendue à l’assistant IA.';
    return '<div class="bubble ' + (sys ? 'sys' : inbound ? 'in' : 'out') + (m.sender_type === 'AI_BOT' ? ' ai' : '') + '">' + V.esc(text) +
      '<time>' + (AUTHOR[m.sender_type] && !sys ? AUTHOR[m.sender_type] + ' · ' : '') + V.esc(new Date(m.created_at).toLocaleString('fr-FR', { hour: '2-digit', minute: '2-digit', day: '2-digit', month: '2-digit' })) + '</time></div>';
  }

  async function loadTimeline(c) {
    const box = $('messages');
    const res = await V.getJson(url(c, 'timeline'));
    if (current !== c) return; // another conversation was opened meanwhile
    if (!res.ok) { box.innerHTML = res.status === 403 ? V.restrictedHtml() : '<p class="data-state data-state--error" role="alert">' + V.esc(V.errorText(res)) + '</p>'; return; }
    const msgs = V.list(res.data, 'messages');
    box.innerHTML = msgs.length ? msgs.map(message).join('') : '<p class="data-state">Aucun message.</p>';
    box.scrollTop = box.scrollHeight;
  }

  function select(id, byUser) {
    const next = convs.find(c => c.id === id);
    if (!next) return null;
    current = next; suggestion = '';
    renderList(); renderHead();
    $('aiSuggestion').innerHTML = HINT;
    $('aiGenerate').disabled = false;
    P.gate($('aiGenerate'), 'ai:copilot', 'Votre rôle n’a pas accès à l’assistant.');
    $('aiUse').disabled = true; $('aiSentiment').textContent = '—'; $('aiObjections').textContent = '—'; $('aiSummary').textContent = '—';
    $('messages').innerHTML = '<p class="data-state" role="status">Chargement…</p>';
    if (byUser && window.matchMedia && window.matchMedia('(max-width: 760px)').matches) $('threadHead').scrollIntoView({ block: 'center' });
    return loadTimeline(next);
  }

  const CONTROL = {
    handoff: { next: { status: 'HUMAN_ACTIVE', is_ai_silenced: true }, body: { reason: 'Reprise depuis la boîte de réception' }, done: 'Vous avez pris la main. L’assistant IA est en pause.', failed: 'Prise en main impossible : ' },
    release: { next: { status: 'BOT_ACTIVE', is_ai_silenced: false, assigned_user_id: null }, body: {}, done: 'Conversation rendue à l’assistant IA.', failed: 'La conversation reste avec vous : ' }
  };
  async function changeControl(action) {
    const c = current, step = CONTROL[action];
    if (!c || busy) return null;
    const before = { status: c.status, is_ai_silenced: c.is_ai_silenced, assigned_user_id: c.assigned_user_id, version: c.version };
    const show = () => { renderList(); if (current === c) renderHead(); };
    busy = true;
    const res = await P.optimistic({
      apply: () => { Object.assign(c, step.next); show(); },
      call: () => V.getJson(url(c, action), post(step.body)),
      commit: (d) => { busy = false; Object.assign(c, { status: d.conversation_status, version: d.version, is_ai_silenced: d.is_ai_silenced }); show(); UI.showToast(step.done); },
      rollback: (r) => { busy = false; Object.assign(c, before); show(); UI.showToast(step.failed + V.actionError(r)); }
    });
    if (res.ok && current === c) await loadTimeline(c);
    return res;
  }

  async function send(e) {
    e.preventDefault();
    const text = $('replyInput').value.trim(), c = current;
    if (!text || !c || $('sendBtn').disabled) return;
    $('sendBtn').disabled = true;
    const res = await V.getJson(url(c, 'reply'), post({ content: text }));
    if (current === c) renderHead(); // restores the button state for this conversation
    if (!res.ok) { UI.showToast('Envoi impossible : ' + V.actionError(res)); return; }
    c.unread_count = 0; c.version = res.data.version; c.last_message_at = res.data.created_at;
    renderList();
    if (current !== c) return;
    $('replyInput').value = '';
    await loadTimeline(c);
  }

  async function generate() {
    const c = current;
    if (!c) return;
    const btn = $('aiGenerate');
    btn.disabled = true;
    $('aiSuggestion').innerHTML = '<p class="cell-sub" role="status">Analyse de la conversation…</p>';
    const transcript = Array.from($('messages').querySelectorAll('.bubble')).slice(-8).map(b => b.firstChild ? b.firstChild.textContent : '').join('\n');
    const res = await V.getJson('/api/v1/agents/copilot/brief', post({ conversation_id: c.id, customer_id: c.contact_id || c.id, transcript_snippet: transcript.slice(0, 4000) }));
    if (current !== c) return;
    btn.disabled = false;
    if (!res.ok) {
      $('aiSuggestion').innerHTML = '<p class="data-state data-state--error" role="alert">' + V.esc(res.status === 403 ? 'Votre rôle n’a pas accès à l’assistant.' : V.errorText(res)) + '</p>';
      return;
    }
    const b = res.data || {};
    suggestion = (b.suggested_replies || [])[0] || '';
    $('aiSuggestion').textContent = suggestion || 'Aucune suggestion pour cette conversation.';
    $('aiUse').disabled = !suggestion || $('replyInput').disabled;
    const s = SENT[String(b.sentiment || '').toUpperCase()];
    $('aiSentiment').innerHTML = s ? V.pill(s[0], s[1]) : V.esc(b.sentiment || '—');
    $('aiObjections').textContent = (b.key_objections || []).length ? b.key_objections.join(' · ') : 'Aucune';
    $('aiSummary').textContent = b.customer_summary || '—';
  }

  function init() {
    $('convList').addEventListener('click', (e) => { const b = e.target.closest('[data-conv]'); if (b) select(b.getAttribute('data-conv'), true); });
    $('threadHead').addEventListener('click', (e) => { const b = e.target.closest('[data-control]'); if (b && !b.disabled) changeControl(b.getAttribute('data-control')); });
    $('channelFilter').addEventListener('change', renderList);
    $('statusFilter').addEventListener('change', renderList);
    $('btnRefresh').addEventListener('click', loadList);
    $('composer').addEventListener('submit', send);
    $('replyInput').addEventListener('keydown', (e) => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) send(e); });
    $('aiGenerate').addEventListener('click', generate);
    $('aiUse').addEventListener('click', () => { $('replyInput').value = suggestion; $('replyInput').focus(); });
    loadList();
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init); else init();
})();
