(function () {
  'use strict';
  if (!window.SeliaNative) { return; }
  var p = document.getElementById('diagPlatform');
  var s = document.getElementById('diagStorage');
  var sess = document.getElementById('diagSession');
  var o = document.getElementById('diagOrigin');

  if (p) { p.textContent = window.SeliaNative.detectPlatform(); }
  if (s) { s.textContent = window.SeliaNative.secureStorage.isAvailable() ? 'AVAILABLE (NATIVE)' : 'UNAVAILABLE (FAIL-CLOSED)'; }
  if (o) { o.textContent = window.SeliaNative.getBackendOrigin() || 'Not configured (explicit trusted origin required)'; }

  if (window.SalesApi && typeof window.SalesApi.restoreSession === 'function') {
    window.SalesApi.restoreSession().then(function (ok) {
      if (sess) { sess.textContent = ok ? 'RESTORED (AUTHENTICATED)' : 'UNAUTHENTICATED'; }
    }).catch(function () {
      if (sess) { sess.textContent = 'UNAUTHENTICATED'; }
    });
  }
})();
