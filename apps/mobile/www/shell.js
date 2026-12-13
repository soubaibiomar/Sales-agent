(function () {
  'use strict';
  if (!window.SeliaNative) { return; }

  var p = document.getElementById('diagPlatform');
  var s = document.getElementById('diagStorage');
  var sess = document.getElementById('diagSession');
  var o = document.getElementById('diagOrigin');
  var envSelect = document.getElementById('envSelect');
  var originInput = document.getElementById('originInput');
  var logEl = document.getElementById('actionLog');

  function setLog(msg) {
    if (logEl) { logEl.textContent = msg; }
  }

  function refreshDiagnostics() {
    if (p) { p.textContent = window.SeliaNative.detectPlatform(); }
    if (s) { s.textContent = window.SeliaNative.secureStorage.isAvailable() ? 'AVAILABLE (NATIVE)' : 'UNAVAILABLE (FAIL-CLOSED)'; }
    if (o) { o.textContent = window.SeliaNative.getBackendOrigin() || 'Not configured (explicit trusted origin required)'; }
    if (sess && window.SalesApi) {
      sess.textContent = window.SalesApi.isAuthenticated() ? 'AUTHENTICATED' : 'UNAUTHENTICATED';
    }
  }

  if (envSelect && originInput) {
    envSelect.addEventListener('change', function () {
      if (envSelect.value === 'local-windows') { originInput.value = 'http://127.0.0.1:8000'; }
      else if (envSelect.value === 'android-emulator') { originInput.value = 'http://10.0.2.2:8000'; }
      else { originInput.value = ''; }
    });
  }

  var btnOrigin = document.getElementById('btnApplyOrigin');
  if (btnOrigin) {
    btnOrigin.addEventListener('click', function () {
      var val = (originInput && originInput.value || '').trim();
      var isDev = envSelect && (envSelect.value === 'local-windows' || envSelect.value === 'android-emulator');
      try {
        window.SeliaNative.configure({ trustedOrigins: [val], allowLoopbackDev: !!isDev });
        var applied = window.SeliaNative.setBackendOrigin(val);
        setLog('Trusted origin applied: ' + applied);
      } catch (err) {
        setLog('Origin rejected: ' + (err && err.message ? err.message : String(err)));
      }
      refreshDiagnostics();
    });
  }

  var btnLogin = document.getElementById('btnLogin');
  if (btnLogin) {
    btnLogin.addEventListener('click', function () {
      var email = (document.getElementById('emailInput').value || '').trim();
      var pw = document.getElementById('passInput').value || '';
      if (!email || !pw) { setLog('Enter email and password.'); return; }
      setLog('Signing in...');
      window.SalesApi.login(email, pw).then(function (res) {
        if (res.ok) { setLog('Authenticated cleanly via RS256 + native secure storage.'); }
        else { setLog('Sign-in failed: ' + (res.error || ('HTTP ' + res.status))); }
        refreshDiagnostics();
      }).catch(function (err) {
        setLog('Sign-in error: ' + (err && err.message ? err.message : String(err)));
        refreshDiagnostics();
      });
    });
  }

  var btnLogout = document.getElementById('btnLogout');
  if (btnLogout) {
    btnLogout.addEventListener('click', function () {
      window.SalesApi.logout().then(function () {
        setLog('Logged out; native secure storage & media wiped.');
        refreshDiagnostics();
      });
    });
  }

  var btnVoice = document.getElementById('btnVoiceCheck');
  if (btnVoice) {
    btnVoice.addEventListener('click', function () {
      setLog('Requesting microphone...');
      window.SeliaNative.requestMicrophone().then(function (stream) {
        window.SeliaNative.releaseMediaStream(stream);
        setLog('Microphone permission granted and stream released cleanly.');
      }).catch(function (err) {
        setLog('Microphone check failed: ' + (err && err.message ? err.message : String(err)));
      });
    });
  }

  refreshDiagnostics();
  if (window.SalesApi && typeof window.SalesApi.restoreSession === 'function') {
    window.SalesApi.restoreSession().then(refreshDiagnostics).catch(refreshDiagnostics);
  }
})();
