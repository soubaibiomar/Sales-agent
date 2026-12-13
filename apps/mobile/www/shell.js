(function () {
  'use strict';
  if (!window.SeliaNative || !window.SalesApi) { return; }

  // Fixed pre-authorized development profiles ONLY (ordinary UI input cannot inject arbitrary origins)
  var AUTHORIZED_DEV_PROFILES = {
    'local-windows': { origin: 'http://127.0.0.1:8000', allowLoopbackDev: true },
    'android-emulator': { origin: 'http://10.0.2.2:8000', allowLoopbackDev: true }
  };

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
  var voiceMicStream = null;
  var voiceAudioCtx = null;
  var activeAudioEl = null;

  function setLog(msg) { if (logEl) { logEl.textContent = msg; } }
  function appendTranscript(line) {
    if (!transcriptEl) { return; }
    transcriptEl.textContent = (transcriptEl.textContent === 'No active voice session.' ? '' : transcriptEl.textContent + '\n') + line;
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

  function stopVoiceCall() {
    if (activeAudioEl) { try { activeAudioEl.pause(); } catch (e) {} activeAudioEl = null; }
    if (voiceAudioCtx) { try { voiceAudioCtx.close(); } catch (e) {} voiceAudioCtx = null; }
    if (voiceMicStream) { window.SeliaNative.releaseMediaStream(voiceMicStream); voiceMicStream = null; }
    if (voiceSocket) { voiceSocket.close(); voiceSocket = null; }
    if (btnStartVoice) { btnStartVoice.disabled = false; }
    if (btnBargeIn) { btnBargeIn.disabled = true; }
    if (btnEndVoice) { btnEndVoice.disabled = true; }
  }

  function playBase64Wav(b64) {
    if (!b64) { return; }
    if (activeAudioEl) { try { activeAudioEl.pause(); } catch (e) {} }
    activeAudioEl = new Audio('data:audio/wav;base64,' + b64);
    activeAudioEl.play().catch(function () {});
  }

  function downsampleToInt16(float32, inRate, outRate) {
    var ratio = inRate / outRate;
    var outLen = Math.max(1, Math.round(float32.length / ratio));
    var out = new Int16Array(outLen);
    for (var i = 0; i < outLen; i++) {
      var idx = Math.min(float32.length - 1, Math.round(i * ratio));
      var sample = Math.max(-1, Math.min(1, float32[idx]));
      out[i] = sample < 0 ? sample * 32768 : sample * 32767;
    }
    return out.buffer;
  }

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
          // NEVER report MFA-required as authenticated
          pendingMfaToken = res.data.temp_token || res.data.mfa_token;
          if (mfaPanel) { mfaPanel.hidden = false; }
          setLog('MFA required: enter your 6-digit TOTP code to complete authentication.');
        } else if (res.ok) {
          pendingMfaToken = null;
          if (mfaPanel) { mfaPanel.hidden = true; }
          setLog('Authenticated via RS256 + native secure storage.');
        } else {
          setLog('Sign-in failed: ' + (res.error || (res.data && res.data.detail) || ('HTTP ' + res.status)));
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
          setLog('MFA failed: ' + (res.error || (res.data && res.data.detail) || ('HTTP ' + res.status)));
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
        if (transcriptEl) { transcriptEl.textContent = '[Session ' + data.session_id + ' connected]'; }

        voiceSocket = window.SeliaNative.createReconnectingVoiceSocket(wsPath, {
          onOpen: function () { setLog('Voice WebSocket connected. Requesting microphone...'); },
          onMessage: function (ev) {
            try {
              var msg = JSON.parse(ev.data);
              if (msg.type === 'SESSION_INITIALIZED' && msg.disclosure_text) {
                appendTranscript('AI Disclosure: ' + msg.disclosure_text);
              } else if (msg.type === 'TURN_COMPLETED') {
                appendTranscript('You: ' + (msg.user_transcript || ''));
                appendTranscript('Selia: ' + (msg.agent_response || ''));
                playBase64Wav(msg.audio_base64);
              } else if (msg.type === 'BARGE_IN_CONFIRMED') {
                appendTranscript('[Playback interrupted]');
              }
            } catch (e) { /* ignore non-JSON frames */ }
          },
          onClose: function () { setLog('Voice WebSocket closed.'); }
        });

        return window.SeliaNative.requestMicrophone().then(function (stream) {
          voiceMicStream = stream;
          var AC = window.AudioContext || window.webkitAudioContext;
          if (AC) {
            voiceAudioCtx = new AC();
            var src = voiceAudioCtx.createMediaStreamSource(stream);
            var proc = voiceAudioCtx.createScriptProcessor(4096, 1, 1);
            proc.onaudioprocess = function (e) {
              if (!voiceSocket || voiceSocket.isClosed()) { return; }
              var buf = downsampleToInt16(e.inputBuffer.getChannelData(0), voiceAudioCtx.sampleRate, 16000);
              voiceSocket.send(buf);
            };
            src.connect(proc);
            proc.connect(voiceAudioCtx.destination);
          }
          setLog('Live microphone streaming to Selia Voice WebSocket.');
        });
      }).catch(function (err) {
        stopVoiceCall();
        setLog('Voice session error: ' + (err && err.message ? err.message : String(err)));
      });
    });
  }

  if (btnBargeIn) {
    btnBargeIn.addEventListener('click', function () {
      if (activeAudioEl) { try { activeAudioEl.pause(); } catch (e) {} }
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
