(function () {
  'use strict';
  if (!window.SeliaNative || !window.SalesApi) { return; }

  // Fixed pre-authorized development profiles ONLY (ordinary UI input cannot inject arbitrary origins)
  var AUTHORIZED_DEV_PROFILES = {
    'local-windows': { origin: 'http://127.0.0.1:8000', allowLoopbackDev: true },
    'android-emulator': { origin: 'http://10.0.2.2:8000', allowLoopbackDev: true }
  };

  var MAX_WS_BACKPRESSURE_BYTES = 65536;
  var p = document.getElementById('diagPlatform');
  var s = document.getElementById('diagStorage');
  var sess = document.getElementById('diagSession');
  var o = document.getElementById('diagOrigin');
  var envSelect = document.getElementById('envSelect');
  var logEl = document.getElementById('actionLog');
  var mfaPanel = document.getElementById('mfaPanel');
  var mfaInput = document.getElementById('mfaCodeInput');
  var transcriptEl = document.getElementById('voiceTranscript');
  var btnStartVoice = document.getElementById('btnStartVoice');
  var btnBargeIn = document.getElementById('btnBargeIn');
  var btnEndVoice = document.getElementById('btnEndVoice');

  var pendingMfaToken = null;
  var voiceSocket = null;
  var voiceRawWs = null;
  var voiceSessionInitialized = false;
  var voiceMicStream = null;
  var voiceAudioCtx = null;
  var voiceWorkletNode = null;
  var activeAudioEl = null;
  var playbackGeneration = 0;

  function setLog(msg) { if (logEl) { logEl.textContent = msg; } }
  function appendTranscript(line) {
    if (!transcriptEl) { return; }
    transcriptEl.textContent = (transcriptEl.textContent === 'No active voice session.' ? '' : transcriptEl.textContent + '\n') + line;
  }

  /** The server's own words: `detail` is a string, {error: ...}, or a list of field errors (422). */
  function failureText(res) {
    var data = res.data || {};
    var detail = data.detail;
    if (Array.isArray(detail)) {
      detail = detail.map(function (d) { return d && d.msg; }).filter(Boolean).join('; ');
    } else if (detail && typeof detail === 'object') {
      detail = detail.error;
    }
    var text = [res.error, detail, data.error].filter(function (t) { return typeof t === 'string' && t; })[0];
    return text || ('HTTP ' + res.status);
  }

  function refreshDiagnostics() {
    if (p) { p.textContent = window.SeliaNative.detectPlatform(); }
    if (s) { s.textContent = window.SeliaNative.secureStorage.isAvailable() ? 'AVAILABLE (NATIVE)' : 'UNAVAILABLE (FAIL-CLOSED)'; }
    if (o) { o.textContent = window.SeliaNative.getBackendOrigin() || 'Not configured'; }
    if (sess) {
      var u = window.SalesApi.user();
      sess.textContent = window.SalesApi.isAuthenticated()
        ? ('AUTHENTICATED (' + (u && u.email ? u.email : 'session active') + ')')
        : (pendingMfaToken ? 'MFA CHALLENGE REQUIRED' : 'UNAUTHENTICATED');
    }
  }

  function applyAuthorizedProfile(profileKey) {
    var prof = AUTHORIZED_DEV_PROFILES[profileKey] || AUTHORIZED_DEV_PROFILES['local-windows'];
    window.SeliaNative.configure({
      trustedOrigins: [prof.origin],
      allowLoopbackDev: prof.allowLoopbackDev
    });
    if (window.SeliaNative.isNative()) {
      window.SeliaNative.setBackendOrigin(prof.origin);
    }
    refreshDiagnostics();
  }

  function stopPlayback() {
    playbackGeneration += 1;
    if (activeAudioEl) {
      try { activeAudioEl.pause(); activeAudioEl.src = ''; } catch (e) { /* ignore */ }
      activeAudioEl = null;
    }
  }

  function stopVoiceCall() {
    voiceSessionInitialized = false;
    stopPlayback();
    if (voiceWorkletNode) {
      try { voiceWorkletNode.disconnect(); } catch (e) { /* ignore */ }
      voiceWorkletNode = null;
    }
    if (voiceAudioCtx) {
      try { voiceAudioCtx.close(); } catch (e) { /* ignore */ }
      voiceAudioCtx = null;
    }
    if (voiceMicStream) { window.SeliaNative.releaseMediaStream(voiceMicStream); voiceMicStream = null; }
    if (voiceSocket) { voiceSocket.close(); voiceSocket = null; }
    voiceRawWs = null;
    if (btnStartVoice) { btnStartVoice.disabled = false; }
    if (btnBargeIn) { btnBargeIn.disabled = true; }
    if (btnEndVoice) { btnEndVoice.disabled = true; }
  }

  function reportPlayback(type) {
    if (voiceSocket && !voiceSocket.isClosed()) { voiceSocket.send(JSON.stringify({ type: type })); }
  }

  function playBase64Wav(b64) {
    if (!b64) { return; }
    stopPlayback();
    var gen = playbackGeneration;
    var el = new Audio('data:audio/wav;base64,' + b64);
    activeAudioEl = el;
    // The server can only hear an interruption while it knows that a reply is playing.
    el.onplaying = function () { if (playbackGeneration === gen) { reportPlayback('PLAYBACK_STARTED'); } };
    el.onended = function () {
      if (playbackGeneration === gen) {
        activeAudioEl = null;
        reportPlayback('PLAYBACK_ENDED');
        setLog('Voice response playback finished — listening...');
      }
    };
    el.onerror = function () {
      if (playbackGeneration === gen) {
        activeAudioEl = null;
        reportPlayback('PLAYBACK_ENDED');
        setLog('Audio playback error: unable to decode/play synthesized WAV.');
      }
    };
    var playPromise = el.play();
    if (playPromise && typeof playPromise.catch === 'function') {
      playPromise.catch(function (err) {
        if (playbackGeneration === gen) {
          setLog('Audio playback blocked or failed: ' + (err && err.message ? err.message : String(err)));
        }
      });
    }
  }

  function sendPcmChunkBounded(arrayBuf) {
    if (!voiceSessionInitialized || !voiceSocket || voiceSocket.isClosed()) { return; }
    if (voiceRawWs && typeof voiceRawWs.bufferedAmount === 'number' && voiceRawWs.bufferedAmount > MAX_WS_BACKPRESSURE_BYTES) {
      // Backpressure guard: drop stale mic chunk rather than buffering unbounded memory
      return;
    }
    voiceSocket.send(arrayBuf);
  }

  function startMicStreaming() {
    return window.SeliaNative.requestMicrophone().then(function (stream) {
      if (!voiceSessionInitialized || !voiceSocket || voiceSocket.isClosed()) {
        window.SeliaNative.releaseMediaStream(stream);
        return;
      }
      voiceMicStream = stream;
      var AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) {
        setLog('Web Audio API unavailable in this runtime.');
        return;
      }
      voiceAudioCtx = new AC();
      var src = voiceAudioCtx.createMediaStreamSource(stream);
      if (voiceAudioCtx.audioWorklet && typeof voiceAudioCtx.audioWorklet.addModule === 'function') {
        return voiceAudioCtx.audioWorklet.addModule('pcm-worklet.js').then(function () {
          if (!voiceSessionInitialized || !voiceAudioCtx) { return; }
          voiceWorkletNode = new AudioWorkletNode(voiceAudioCtx, 'selia-pcm16-processor');
          voiceWorkletNode.port.onmessage = function (ev) {
            if (ev.data) { sendPcmChunkBounded(ev.data); }
          };
          src.connect(voiceWorkletNode);
          setLog('Live AudioWorklet 16 kHz PCM16 streaming active.');
        });
      }
      setLog('AudioWorklet unsupported; microphone capture cannot stream safely.');
    }).catch(function (err) {
      setLog('Microphone error: ' + (err && err.message ? err.message : String(err)));
    });
  }

  // Stop microphone & audio cleanly when app backgrounds
  document.addEventListener('visibilitychange', function () {
    if (document.hidden && voiceMicStream) {
      stopVoiceCall();
      setLog('Voice session paused & microphone released on backgrounding.');
    }
  });

  // The server no longer accepts the session (expired or revoked): stay here, where the sign-in form is
  window.SalesApi.onSessionEnded = function () {
    stopVoiceCall();
    setLog('Your session has ended — sign in again.');
    refreshDiagnostics();
  };

  // Default profile based on platform before attempting startup session restore
  var defaultProfile = window.SeliaNative.detectPlatform() === 'capacitor' ? 'android-emulator' : 'local-windows';
  if (envSelect) { envSelect.value = defaultProfile; }
  applyAuthorizedProfile(defaultProfile);

  window.SalesApi.restoreSession().then(function (ok) {
    setLog(ok ? 'Session restored cleanly from native secure storage.' : 'Ready — sign in with an authorized account.');
    refreshDiagnostics();
  }).catch(function () {
    setLog('Ready — sign in with an authorized account.');
    refreshDiagnostics();
  });

  var btnOrigin = document.getElementById('btnApplyOrigin');
  if (btnOrigin) {
    btnOrigin.addEventListener('click', function () {
      stopVoiceCall();
      pendingMfaToken = null;
      if (mfaPanel) { mfaPanel.hidden = true; }
      applyAuthorizedProfile(envSelect ? envSelect.value : 'local-windows');
      window.SalesApi.restoreSession().then(function (ok) {
        setLog('Profile switched. Session: ' + (ok ? 'restored' : 'unauthenticated'));
        refreshDiagnostics();
      });
    });
  }

  var btnLogin = document.getElementById('btnLogin');
  if (btnLogin) {
    btnLogin.addEventListener('click', function () {
      var email = (document.getElementById('emailInput').value || '').trim();
      var pw = document.getElementById('passInput').value || '';
      var tenantId = (document.getElementById('tenantInput').value || '').trim();
      if (!email || !pw) { setLog('Enter email and password.'); return; }
      setLog('Authenticating via RS256...');
      window.SalesApi.login(email, pw, tenantId || undefined).then(function (res) {
        if (res.ok && res.data && res.data.mfa_required) {
          pendingMfaToken = res.data.temp_token || res.data.mfa_token;
          if (mfaPanel) { mfaPanel.hidden = false; }
          setLog('MFA required: enter your 6-digit TOTP code to complete authentication.');
        } else if (res.ok) {
          pendingMfaToken = null;
          if (mfaPanel) { mfaPanel.hidden = true; }
          setLog('Authenticated via RS256 + native secure storage.');
        } else {
          setLog('Sign-in failed: ' + failureText(res));
        }
        refreshDiagnostics();
      }).catch(function (err) {
        setLog('Sign-in error: ' + (err && err.message ? err.message : String(err)));
        refreshDiagnostics();
      });
    });
  }

  var btnVerifyMfa = document.getElementById('btnVerifyMfa');
  if (btnVerifyMfa) {
    btnVerifyMfa.addEventListener('click', function () {
      var code = (mfaInput && mfaInput.value || '').trim();
      if (!pendingMfaToken || code.length < 6) { setLog('Enter a valid 6-digit TOTP code.'); return; }
      setLog('Verifying MFA code...');
      window.SalesApi.verifyMfa(pendingMfaToken, code).then(function (res) {
        if (res.ok) {
          pendingMfaToken = null;
          if (mfaPanel) { mfaPanel.hidden = true; }
          if (mfaInput) { mfaInput.value = ''; }
          setLog('MFA verified; session persisted in native secure storage.');
        } else {
          setLog('MFA failed: ' + failureText(res));
        }
        refreshDiagnostics();
      });
    });
  }

  var btnLogout = document.getElementById('btnLogout');
  if (btnLogout) {
    btnLogout.addEventListener('click', function () {
      stopVoiceCall();
      pendingMfaToken = null;
      if (mfaPanel) { mfaPanel.hidden = true; }
      window.SalesApi.logout().then(function () {
        setLog('Logged out; native secure storage, mic & WebSocket wiped.');
        refreshDiagnostics();
      });
    });
  }

  if (btnStartVoice) {
    btnStartVoice.addEventListener('click', function () {
      if (!window.SalesApi.isAuthenticated()) {
        setLog('Authenticate first before starting a voice session.');
        return;
      }
      var mode = (document.getElementById('voiceModeSelect') && document.getElementById('voiceModeSelect').value) || 'CUSTOMER';
      setLog('Creating authenticated voice session (' + mode + ')...');
      window.SalesApi.fetch('/api/v1/voice/sessions', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ voice_mode: mode, channel_type: 'WEB_VOICE', language: 'fr-FR', recording_consent: false })
      }).then(function (r) {
        if (!r.ok) { throw new Error('Session creation failed (HTTP ' + r.status + ')'); }
        return r.json();
      }).then(function (data) {
        var wsPath = '/api/v1/voice/ws/' + encodeURIComponent(data.session_id) + '?token=' + encodeURIComponent(data.session_token || '');
        btnStartVoice.disabled = true;
        btnBargeIn.disabled = false;
        btnEndVoice.disabled = false;
        if (transcriptEl) { transcriptEl.textContent = '[Session ' + data.session_id + ' connecting...]'; }

        voiceSocket = window.SeliaNative.createReconnectingVoiceSocket(wsPath, {
          onOpen: function (_ev, rawWs) {
            voiceRawWs = rawWs;
            setLog('Voice WebSocket open — awaiting SESSION_INITIALIZED...');
          },
          onMessage: function (ev) {
            try {
              var msg = JSON.parse(ev.data);
              if (msg.type === 'SESSION_INITIALIZED') {
                voiceSessionInitialized = true;
                if (msg.disclosure_text) { appendTranscript('AI Disclosure: ' + msg.disclosure_text); }
                startMicStreaming();
              } else if (msg.type === 'TURN_COMPLETED') {
                appendTranscript('You: ' + (msg.user_transcript || ''));
                appendTranscript('Selia: ' + (msg.agent_response || ''));
                playBase64Wav(msg.audio_base64);
              } else if (msg.type === 'BARGE_IN_CONFIRMED' || (msg.type === 'BARGE_IN_TRIGGERED' && activeAudioEl)) {
                stopPlayback();
                appendTranscript('[Playback interrupted]');
                setLog('Barge-in confirmed; ready for next utterance.');
              } else if (msg.type === 'ERROR') {
                setLog('Voice backend error: ' + (msg.error || 'VOICE_SESSION_FAILED'));
              }
            } catch (e) { /* ignore non-JSON frames */ }
          },
          onClose: function () {
            voiceSessionInitialized = false;
            setLog('Voice WebSocket closed.');
          }
        });
      }).catch(function (err) {
        stopVoiceCall();
        setLog('Voice session error: ' + (err && err.message ? err.message : String(err)));
      });
    });
  }

  if (btnBargeIn) {
    btnBargeIn.addEventListener('click', function () {
      stopPlayback();
      if (voiceSocket && !voiceSocket.isClosed()) {
        voiceSocket.send(JSON.stringify({ type: 'BARGE_IN' }));
      }
    });
  }

  if (btnEndVoice) {
    btnEndVoice.addEventListener('click', function () {
      stopVoiceCall();
      appendTranscript('[Call ended cleanly]');
      setLog('Voice session terminated cleanly.');
    });
  }
})();
