(function () {
  'use strict';
  if (!window.SeliaNative) { return; }
  var p = document.getElementById('diagPlatform');
  var s = document.getElementById('diagStorage');
  var o = document.getElementById('diagOrigin');
  if (p) { p.textContent = window.SeliaNative.detectPlatform(); }
  if (s) { s.textContent = window.SeliaNative.secureStorage.isAvailable() ? 'AVAILABLE' : 'UNAVAILABLE (FAIL-CLOSED)'; }
  if (o) { o.textContent = window.SeliaNative.getBackendOrigin() || 'Not configured (HTTPS allowlist enforced)'; }
})();
