/* Customer voice agent console (F-15 / F-20), C08 studio composition.
 * An authenticated session (SalesApi), a WebSocket stream bound to the signed session token, real microphone
 * capture (AudioWorklet -> PCM16 16 kHz frames), playback of the synthesized WAV reply, and caller OTP over the
 * stream. All text is rendered with textContent.
 *
 * The AI sphere (js/ai_sphere.js + js/sphere_renderer.js) is set ONLY from these real events:
 *   POST /voice/sessions in flight .......... connecting
 *   legal notice audio 'playing' ............ speaking       (the microphone opens only once it has ended)
 *   socket open, microphone granted ......... listening      (sphereReady)
 *   socket open, microphone blocked ......... idle "Micro indisponible : saisie texte"
 *   VAD_SPEECH_START (server) ............... listening "Le client parle…"
 *   VAD_SPEECH_STOP (server) ................ transcribing   (audio turn: server ASR + reply until TURN_COMPLETED)
 *   TEXT_TURN sent .......................... thinking       (typed turn: no ASR, reasoning until TURN_COMPLETED)
 *   TURN_COMPLETED .......................... listening / idle (sphereReady), then speaking once audio plays
 *   audio element 'playing' / 'ended' ....... speaking / back to sphereReady
 *                                             (also sent to the server as PLAYBACK_STARTED / PLAYBACK_ENDED: it can
 *                                             only hear an interruption while it knows that a reply is playing)
 *   BARGE_IN_TRIGGERED / _CONFIRMED ......... interrupted
 *   POST /handoff accepted .................. handoff
 *   socket 'error' / unexpected 'close' / ERROR frame ... error
 *   session ended by the user ............... offline
 * The level meter and the sphere's audio reactivity read the RMS of an AnalyserNode on the granted microphone
 * stream (nothing simulated). The executing state is never used here: the customer stream emits no tool events. */
(function () {
  'use strict';

  var $ = function (id) { return document.getElementById(id); };
  var micBtn = $('micBtn'), sessionStatus = $('sessionStatus');
  var feed = $('conversationFeed');
  var meter = $('levelMeter'), meterBars = meter ? meter.children : [], levelCaption = $('levelCaption');
  var sphereHost = $('agentSphere');
  var sphere = (window.SeliaSphere && sphereHost)
    ? window.SeliaSphere.mount(sphereHost, { initial: 'offline', label: $('sphereLabel'), onLevel: showLevel })
    : { set: function () {}, setLevelSource: function () {}, destroy: function () {} };
  var bargeInBtn = $('bargeInBtn'), handoffBtn = $('handoffBtn'), muteBtn = $('muteBtn');
  var verifyOtpBtn = $('verifyOtpBtn'), requestOtpBtn = $('requestOtpBtn'), otpInput = $('otpInput');
  var verificationStatus = $('verificationStatus');
  var textForm = $('textTurnForm'), textInput = $('textTurnInput'), textBtn = $('textTurnBtn');

  var session = null;      // {session_id, session_token}
  var ws = null;
  var audio = null;        // {ctx, stream, node, source, analyser}
  var player = null;       // HTMLAudioElement currently playing
  var playerUrl = null;
  var muted = false, turns = 0;
  var noticeOver = function () {};  // resolves the wait for the spoken legal notice
  var liveHintEl = null;            // ephemeral status/interim cue row (removed on turn completion or barge-in)

  function clearLiveHint() {
    if (!liveHintEl) { return; }
    if (typeof liveHintEl.remove === 'function') { liveHintEl.remove(); }
    else if (liveHintEl.parentNode && typeof liveHintEl.parentNode.removeChild === 'function') {
      liveHintEl.parentNode.removeChild(liveHintEl);
    }
    liveHintEl = null;
  }

  function setLiveHint(text) {
    if (!text) { clearLiveHint(); return; }
    if (!liveHintEl) {
      var li = document.createElement('li');
      li.className = 'system live-hint';
      var bubble = document.createElement('div');
      bubble.className = 'bubble';
      li.appendChild(bubble);
      feed.appendChild(li);
      liveHintEl = li;
    }
    var target = (liveHintEl.children && liveHintEl.children[0]) ? liveHintEl.children[0] : liveHintEl;
    target.textContent = text;
    feed.scrollTop = feed.scrollHeight;
  }

  function addMessage(type, text) {
    var li = document.createElement('li');
    li.className = type;
    if (type !== 'system') {
      var who = document.createElement('span');
      who.className = 'who';
      who.textContent = type === 'agent' ? 'Selia (IA)' : 'Client';
      li.appendChild(who);
    }
    var bubble = document.createElement('div');
    bubble.className = 'bubble';
    bubble.textContent = text;
    li.appendChild(bubble);
    feed.appendChild(li);
    feed.scrollTop = feed.scrollHeight;
  }

  function setStatus(kind, text) {
    sessionStatus.className = 'status status--' + (kind === 'active' ? 'ok' : kind === 'error' ? 'bad' : 'neutral');
    sessionStatus.textContent = text;
  }

  function setLive(live) {
    micBtn.setAttribute('aria-pressed', live ? 'true' : 'false');
    micBtn.setAttribute('aria-label', live ? 'Terminer la session vocale' : 'Démarrer la session vocale');
    setTalk(live);
    $('ctxSession').textContent = live && session ? 'Ouverte · ' + String(session.session_id).slice(0, 8) : 'Aucune session ouverte';
  }

  function setTalk(on) {
    [bargeInBtn, handoffBtn, requestOtpBtn, textInput, textBtn].forEach(function (el) { if (el) { el.disabled = !on; } });
  }

  // Real microphone level (0..1) per drawn sphere frame: a VU meter, bar i lit when the level passes i/8.
  function showLevel(level) {
    for (var i = 0; i < meterBars.length; i++) { meterBars[i].classList.toggle('on', level * meterBars.length > i + 0.25); }
  }

  // "En écoute" only while the microphone really streams; a text-only session waits for typed turns.
  function sphereReady() {
    if (audio) { sphere.set('listening'); } else { sphere.set('idle', 'Micro indisponible : saisie texte'); }
  }

  function sessionHeaders() {
    return { 'Content-Type': 'application/json', 'X-Voice-Session-Token': session.session_token };
  }

  function stopPlayback() {
    if (player) { player.pause(); player = null; }
    if (playerUrl) { URL.revokeObjectURL(playerUrl); playerUrl = null; }
  }

  // isNotice: the legal notice, spoken before the microphone opens, so it is not a reply that can be interrupted.
  function playWav(b64, isNotice) {
    stopPlayback();
    try {
      var bin = atob(b64);
      var bytes = new Uint8Array(bin.length);
      for (var i = 0; i < bin.length; i++) { bytes[i] = bin.charCodeAt(i); }
      playerUrl = URL.createObjectURL(new Blob([bytes], { type: 'audio/wav' }));
      player = new Audio(playerUrl);
      player.muted = muted;
      var thisPlayer = player;
      player.addEventListener('playing', function () {
        if (!session || player !== thisPlayer) { return; }
        if (isNotice) { sphere.set('speaking', 'Annonce légale'); return; }
        setStatus('active', 'SELIA parle');
        sphere.set('speaking', muted ? 'SELIA parle (son coupé)' : 'SELIA parle');
        send({ type: 'PLAYBACK_STARTED' });
      });
      player.addEventListener('ended', function () {
        if (player !== thisPlayer) { return; }
        stopPlayback();
        if (isNotice) { noticeOver(); return; }
        send({ type: 'PLAYBACK_ENDED' });
        if (session) {
          setStatus('active', audio ? 'Écoute' : 'Saisie texte');
          sphereReady();
        }
      });
      // Autoplay blocked or malformed audio: the text is already shown, nothing is speaking.
      player.play().catch(function () { if (isNotice) { noticeOver(); } });
    } catch (e) { if (isNotice) { noticeOver(); } }
  }

  function send(obj) {
    if (ws && ws.readyState === WebSocket.OPEN) { ws.send(JSON.stringify(obj)); return true; }
    return false;
  }

  var LANG = { 'fr-FR': 'Français', 'ar-MA': 'Arabe (Maroc)', 'ary-Arab': 'Darija (arabe)', 'ary-Latn': 'Darija (latin)', 'en-US': 'Anglais' };

  function onServerMessage(evt) {
    var msg;
    try { msg = JSON.parse(evt.data); } catch (e) { return; }
    switch (msg.type) {
      case 'SESSION_INITIALIZED':
        if (msg.disclosure_text) { addMessage('system', msg.disclosure_text); }
        if (msg.language) { $('ctxLanguage').textContent = LANG[msg.language] || msg.language; }
        if (msg.disclosure_audio_available) { send({ type: 'PLAY_DISCLOSURE' }); } else { noticeOver(); }
        break;
      case 'DISCLOSURE_AUDIO':
        if (msg.audio_base64) { playWav(msg.audio_base64, true); } else { noticeOver(); }
        break;
      case 'VAD_SPEECH_START':
        setStatus('active', 'Écoute');
        sphere.set('listening', 'Écoute…');
        setLiveHint('Écoute en cours…');
        break;
      case 'VAD_SPEECH_STOP':
        setStatus('active', 'Compréhension');
        sphere.set('transcribing');
        setLiveHint('Compréhension de votre demande…');
        break;
      case 'TURN_THINKING':
        setStatus('active', 'Compréhension');
        sphere.set('thinking', msg.cue_text || 'Un instant…');
        setLiveHint(msg.cue_text || 'Un instant, je vérifie cela pour vous.');
        break;
      case 'TURN_COMPLETED':
        clearLiveHint();
        if (msg.user_transcript) { addMessage('user', msg.user_transcript); }
        if (msg.agent_response) { addMessage('agent', msg.agent_response); }
        if (msg.detected_language) { $('ctxLanguage').textContent = LANG[msg.detected_language] || msg.detected_language; }
        turns += 1; $('ctxTurns').textContent = String(turns);
        setStatus('active', audio ? 'Écoute' : 'Saisie texte');
        sphereReady();
        if (msg.audio_base64) { playWav(msg.audio_base64); }
        break;
      case 'BARGE_IN_TRIGGERED':
        if (!player) { break; } // the reply ended while the message was on its way: nothing was cut
        // falls through
      case 'BARGE_IN_CONFIRMED':
        clearLiveHint();
        stopPlayback();
        setStatus('active', 'Interrompu');
        sphere.set('interrupted', 'Interrompu');
        addMessage('system', 'Interruption : la réponse vocale a été coupée.');
        break;
      case 'OTP_SENT':
        verificationStatus.textContent = 'Code envoyé au client. Saisissez-le pour vérifier.';
        break;
      case 'OTP_UNAVAILABLE':
        verificationStatus.textContent = "Envoi de code indisponible : aucun canal SMS n'est configuré.";
        break;
      case 'CALLER_VERIFIED':
        verificationStatus.textContent = msg.verified ? 'Identité vérifiée.' : (msg.message || 'Code invalide ou expiré.');
        verificationStatus.classList.toggle('is-verified', !!msg.verified);
        if (msg.verified) { addMessage('system', 'Client vérifié par code à usage unique.'); }
        break;
      case 'ERROR':
        setStatus('error', 'Erreur de session');
        sphere.set('error', 'Session vocale interrompue par le serveur');
        addMessage('system', 'La session vocale a rencontré une erreur côté serveur et a été fermée.');
        break;
      default:
        break;
    }
  }

  async function startMicrophone() {
    if (!navigator.mediaDevices || !window.AudioWorkletNode) {
      addMessage('system', "Ce navigateur ne permet pas la capture audio. Utilisez la saisie texte.");
      sphere.set('idle', 'Micro indisponible : saisie texte');
      return;
    }
    var stream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true }
    });
    // A 16 kHz context makes the browser resample; the worklet emits 20 ms PCM16 frames.
    var ctx = new AudioContext({ sampleRate: 16000 });
    await ctx.audioWorklet.addModule('js/audio/pcm-capture-worklet.js');
    var source = ctx.createMediaStreamSource(stream);
    var node = new AudioWorkletNode(ctx, 'pcm-capture');
    node.port.onmessage = function (e) {
      if (ws && ws.readyState === WebSocket.OPEN) { ws.send(e.data); }
    };
    source.connect(node);
    // Same stream, read-only analyser: drives the level meter and the sphere's audio reactivity.
    var analyser = ctx.createAnalyser();
    analyser.fftSize = 512;
    source.connect(analyser);
    var buf = new Float32Array(analyser.fftSize);
    audio = { ctx: ctx, stream: stream, node: node, source: source, analyser: analyser };
    sphere.setLevelSource(function () {
      analyser.getFloatTimeDomainData(buf);
      var s = 0; for (var i = 0; i < buf.length; i++) { s += buf[i] * buf[i]; }
      return Math.min(1, Math.sqrt(s / buf.length) * 6);
    });
    meter.setAttribute('data-source', 'microphone');
    levelCaption.textContent = 'Niveau réel du microphone';
  }

  function stopMicrophone() {
    sphere.setLevelSource(null);
    if (meter) { meter.setAttribute('data-source', 'none'); showLevel(0); }
    if (levelCaption) { levelCaption.textContent = 'Niveau du microphone : inactif'; }
    if (!audio) { return; }
    try { audio.source.disconnect(); audio.node.disconnect(); audio.analyser.disconnect(); } catch (e) { /* already closed */ }
    audio.stream.getTracks().forEach(function (t) { t.stop(); });
    audio.ctx.close();
    audio = null;
  }

  function openStream() {
    return new Promise(function (resolve, reject) {
      var proto = location.protocol === 'https:' ? 'wss://' : 'ws://';
      var url = proto + location.host + '/api/v1/voice/ws/' + encodeURIComponent(session.session_id) +
        '?token=' + encodeURIComponent(session.session_token) + '&thinking_cue=1';
      ws = new WebSocket(url);
      ws.binaryType = 'arraybuffer';
      ws.addEventListener('open', function () { resolve(); });
      ws.addEventListener('error', function () { sphere.set('error', 'Flux vocal indisponible'); reject(new Error('Flux vocal indisponible')); });
      ws.addEventListener('message', onServerMessage);
      ws.addEventListener('close', function () {
        noticeOver();
        // Closed while a session is still open = unexpected disconnect (a normal end clears `session` first).
        if (session) { setStatus('error', 'Flux vocal fermé'); sphere.set('error', 'Flux vocal fermé'); stopMicrophone(); }
      });
    });
  }

  async function startSession() {
    micBtn.disabled = true;
    setStatus('idle', 'Connexion…');
    sphere.set('connecting');
    try {
      var res = await window.SalesViews.getJson('/api/v1/voice/sessions', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          voice_mode: 'CUSTOMER',
          channel_type: 'WEBRTC',
          caller_identifier: $('callerInput').value.trim() || null,
          language: $('languageSelect').value,
          recording_consent: true
        })
      });
      if (!res.ok) { throw new Error(window.SalesViews.errorText(res)); }
      session = { session_id: res.data.session_id, session_token: res.data.session_token };
      turns = 0; $('ctxTurns').textContent = '0';
      var opened = session, notice = new Promise(function (resolve) { noticeOver = resolve; });
      await openStream();
      setLive(true);
      setTalk(false);
      micBtn.disabled = false; // the call can be ended during the notice
      setStatus('active', 'Annonce légale');
      await notice;
      if (session !== opened || ws.readyState !== WebSocket.OPEN) { return; }
      setTalk(true);
      setStatus('active', 'Session ouverte');
      try {
        await startMicrophone();
        sphereReady();
        setStatus('active', audio ? 'En écoute' : 'Saisie texte');
      } catch (e) {
        addMessage('system', 'Micro non autorisé : la session continue en saisie texte.');
        // Nothing is listening to audio: say so instead of showing "En écoute".
        sphere.set('idle', 'Micro indisponible : saisie texte');
        setStatus('active', 'Saisie texte');
      }
    } catch (e) {
      addMessage('system', 'Impossible de démarrer la session vocale : ' + e.message);
      session = null;
      setStatus('error', 'Non démarrée');
      sphere.set('error', 'Session non démarrée');
    } finally {
      micBtn.disabled = false;
    }
  }

  async function endSession() {
    var s = session;
    session = null;
    clearLiveHint();
    stopMicrophone();
    stopPlayback();
    noticeOver();
    if (ws) { ws.close(); ws = null; }
    setLive(false);
    setStatus('idle', 'Terminée');
    sphere.set('offline', 'Session terminée');
    if (s) {
      await window.SalesApi.fetch('/api/v1/voice/sessions/' + encodeURIComponent(s.session_id) + '/end', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Voice-Session-Token': s.session_token },
        body: JSON.stringify({ reason: 'USER_COMPLETED' })
      }).catch(function () { /* session expires server-side anyway */ });
    }
    addMessage('system', 'Session vocale terminée.');
  }

  micBtn.addEventListener('click', function () { if (session) { endSession(); } else { startSession(); } });

  bargeInBtn.addEventListener('click', function () {
    if (session) {
      clearLiveHint();
      stopPlayback();
      send({ type: 'BARGE_IN' });
    }
  });

  muteBtn.addEventListener('click', function () {
    muted = !muted;
    if (player) { player.muted = muted; }
    muteBtn.setAttribute('aria-pressed', muted ? 'true' : 'false');
    muteBtn.setAttribute('aria-label', muted ? 'Rétablir la sortie audio' : 'Couper la sortie audio');
  });

  if (requestOtpBtn) {
    requestOtpBtn.addEventListener('click', function () {
      if (send({ type: 'REQUEST_OTP' })) { verificationStatus.textContent = 'Envoi du code…'; }
    });
  }

  verifyOtpBtn.addEventListener('click', function () {
    var otp = otpInput.value.trim();
    if (!session) { verificationStatus.textContent = "Démarrez d'abord la session vocale."; return; }
    if (!/^[0-9]{4,8}$/.test(otp)) { verificationStatus.textContent = 'Saisissez le code reçu par le client.'; return; }
    send({ type: 'VERIFY_CALLER', otp_code: otp });
    otpInput.value = '';
  });

  if (textForm) {
    textForm.addEventListener('submit', function (e) {
      e.preventDefault();
      var text = textInput.value.trim();
      if (!text || !session) { return; }
      if (send({ type: 'TEXT_TURN', text: text })) {
        textInput.value = '';
        setStatus('active', 'Analyse');
        sphere.set('thinking');
      }
    });
  }

  handoffBtn.addEventListener('click', async function () {
    if (!session) { return; }
    var res = await window.SalesViews.getJson('/api/v1/voice/sessions/' + encodeURIComponent(session.session_id) + '/handoff', {
      method: 'POST',
      headers: sessionHeaders(),
      body: JSON.stringify({ reason: 'Client demande un conseiller', target_department: 'SUPPORT' })
    });
    if (res.ok) {
      sphere.set('handoff');
      addMessage('system', 'Transfert vers la file ' + (res.data.assigned_queue || 'SUPPORT') + '.');
    } else {
      addMessage('system', 'Transfert impossible : ' + window.SalesViews.errorText(res));
    }
  });

  // Release the microphone, the socket and the GPU context when the page goes away.
  window.addEventListener('pagehide', function () { stopMicrophone(); stopPlayback(); if (ws) { ws.close(); } sphere.destroy(); });
})();
