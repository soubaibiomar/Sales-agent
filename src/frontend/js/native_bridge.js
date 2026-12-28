/**
 * SELIA — HARDENED SHARED NATIVE APPLICATION FOUNDATION (Phase C10 Capacitor / C11 Tauri)
 *
 * Security & Reliability Invariants (Tasks 01 & 02):
 *  1. Fail-closed native secure storage: on 'capacitor' or 'tauri', NEVER silently downgrade
 *     to browser sessionStorage or localStorage when native secure storage is unavailable.
 *  2. Exact canonical trusted-origin allowlist: rejects untrusted hosts, embedded credentials,
 *     unexpected ports, paths, query strings, and fragments. Loopback HTTP requires explicit
 *     local development mode (`allowLoopbackDev: true`).
 *  3. Complete WebSocket reconnection lifecycle: logout, shutdown, and auth close codes
 *     (1008/4001/4003/4401/4403) permanently cancel timers and disable reconnection; rapid
 *     short-lived disconnects do not reset retry budgets; total recovery duration is bounded.
 *  4. Microphone lifecycle: stops all active MediaStream tracks on logout, shutdown, session
 *     termination, and backgrounding (unless an explicit active-call background mode is enabled).
 */
(function () {
  'use strict';

  var AUTH_FAILURE_CLOSE_CODES = [1008, 4001, 4003, 4401, 4403];
  var configuredOrigin = '';
  var trustedOrigins = [];
  var allowLoopbackDev = false;
  var activeCallBackgroundAllowed = false;
  var activeStreams = [];
  var activeSocketControllers = [];

  function detectPlatform() {
    if (window.Capacitor && typeof window.Capacitor.isNativePlatform === 'function' && window.Capacitor.isNativePlatform()) {
      return 'capacitor';
    }
    if (window.__TAURI__ || window.__TAURI_INTERNALS__) {
      return 'tauri';
    }
    return 'web';
  }

  function isNative() {
    return detectPlatform() !== 'web';
  }

  function _canonicalizeOrigin(rawUrl, allowLoopback) {
    if (!rawUrl || typeof rawUrl !== 'string') { return null; }
    var trimmed = rawUrl.trim();
    if (!trimmed) { return null; }
    var parsed;
    try {
      parsed = new URL(trimmed);
    } catch (e) {
      return null;
    }
    // Reject embedded credentials, non-empty paths (other than '/'), queries, and fragments
    if (parsed.username || parsed.password) { return null; }
    if (parsed.pathname && parsed.pathname !== '/') { return null; }
    if (parsed.search || parsed.hash) { return null; }

    var isLoopback = (
      parsed.hostname === '127.0.0.1' ||
      parsed.hostname === 'localhost' ||
      parsed.hostname === '10.0.2.2'
    );
    if (parsed.protocol === 'https:') {
      return parsed.origin;
    }
    if (parsed.protocol === 'http:' && isLoopback && allowLoopback) {
      return parsed.origin;
    }
    return null;
  }

  function configure(options) {
    options = options || {};
    allowLoopbackDev = !!options.allowLoopbackDev;
    if (Array.isArray(options.trustedOrigins)) {
      var list = [];
      for (var i = 0; i < options.trustedOrigins.length; i++) {
        var canon = _canonicalizeOrigin(options.trustedOrigins[i], allowLoopbackDev);
        if (canon && list.indexOf(canon) === -1) {
          list.push(canon);
        }
      }
      trustedOrigins = list;
    }
    if (typeof options.activeCallBackgroundAllowed === 'boolean') {
      activeCallBackgroundAllowed = options.activeCallBackgroundAllowed;
    }
    if (configuredOrigin && !isAllowedBackendOrigin(configuredOrigin)) {
      configuredOrigin = '';
    }
  }

  function _initTrustedOriginsFromHost() {
    if (Array.isArray(window.SELIA_TRUSTED_ORIGINS)) {
      configure({
        trustedOrigins: window.SELIA_TRUSTED_ORIGINS,
        allowLoopbackDev: !!window.SELIA_ALLOW_LOOPBACK_DEV
      });
      return;
    }
    if (typeof document !== 'undefined' && document.querySelector) {
      var meta = document.querySelector('meta[name="selia-trusted-origins"]');
      if (meta && meta.getAttribute('content')) {
        var parts = meta.getAttribute('content').split(',').map(function (s) { return s.trim(); }).filter(Boolean);
        configure({ trustedOrigins: parts, allowLoopbackDev: false });
      }
    }
  }

  function isAllowedBackendOrigin(rawUrl) {
    var canon = _canonicalizeOrigin(rawUrl, allowLoopbackDev);
    if (!canon) { return false; }
    return trustedOrigins.indexOf(canon) !== -1;
  }

  function getBackendOrigin() {
    if (!isNative()) { return ''; }
    return (configuredOrigin && isAllowedBackendOrigin(configuredOrigin)) ? configuredOrigin : '';
  }

  function setBackendOrigin(rawUrl) {
    var canon = _canonicalizeOrigin(rawUrl, allowLoopbackDev);
    if (!canon || trustedOrigins.indexOf(canon) === -1) {
      throw new Error('Untrusted or invalid backend origin: must exactly match a configured trusted HTTPS origin.');
    }
    if (configuredOrigin && configuredOrigin !== canon) {
      // Prevent credential leakage across environments when switching backend origin
      safeLogoutCleanup();
    }
    configuredOrigin = canon;
    return configuredOrigin;
  }

  function resolveApiUrl(path) {
    if (!path) { return path; }
    if (/^https?:\/\//i.test(path)) {
      var parsed;
      try { parsed = new URL(path); } catch (e) { throw new Error('Invalid API URL.'); }
      if (isNative() && !isAllowedBackendOrigin(parsed.origin)) {
        throw new Error('Refusing to send authenticated request to untrusted origin.');
      }
      return path;
    }
    var origin = getBackendOrigin();
    if (isNative() && !origin) {
      throw new Error('Trusted native backend origin is not configured.');
    }
    return origin ? (origin + (path.charAt(0) === '/' ? path : '/' + path)) : path;
  }

  function resolveWebSocketUrl(path) {
    var base = isNative() ? getBackendOrigin() : (window.location && window.location.origin ? window.location.origin : '');
    if (!base) {
      throw new Error('Trusted WebSocket backend origin is not configured.');
    }
    var wsBase = base.replace(/^https:/i, 'wss:').replace(/^http:/i, 'ws:');
    return wsBase + (path.charAt(0) === '/' ? path : '/' + path);
  }

  function _getCapacitorSecurePlugin() {
    if (!window.Capacitor || !window.Capacitor.Plugins) { return null; }
    var p = window.Capacitor.Plugins.SecureStorage || window.Capacitor.Plugins.SecureStoragePlugin;
    if (!p) { return null; }
    if (typeof p.get === 'function' && typeof p.set === 'function' && typeof p.remove === 'function') {
      return {
        get: function (key) { return Promise.resolve(p.get({ key: key })).then(function (r) { return r && typeof r.value === 'string' ? r.value : null; }); },
        set: function (key, value) { return Promise.resolve(p.set({ key: key, value: String(value) })); },
        remove: function (key) { return Promise.resolve(p.remove({ key: key })); }
      };
    }
    if (typeof p.internalGetItem === 'function' && typeof p.internalSetItem === 'function' && typeof p.internalRemoveItem === 'function') {
      return {
        get: function (key) { return Promise.resolve(p.internalGetItem({ prefixedKey: key, sync: false })).then(function (r) { return r && typeof r.data === 'string' ? r.data : null; }); },
        set: function (key, value) { return Promise.resolve(p.internalSetItem({ prefixedKey: key, data: String(value), sync: false })); },
        remove: function (key) { return Promise.resolve(p.internalRemoveItem({ prefixedKey: key, sync: false })); }
      };
    }
    return null;
  }

  function _hasCapacitorSecureStorage() {
    return !!_getCapacitorSecurePlugin();
  }

  function _hasTauriSecureStorage() {
    return !!(window.__TAURI__ && window.__TAURI__.core && typeof window.__TAURI__.core.invoke === 'function');
  }

  function _failClosedNativeStorageError(plat) {
    var err = new Error('Native secure storage is unavailable on ' + plat + ' (fail-closed; browser storage fallback is prohibited).');
    err.code = 'NATIVE_SECURE_STORAGE_UNAVAILABLE';
    return Promise.reject(err);
  }

  var secureStorage = {
    isAvailable: function () {
      var plat = detectPlatform();
      if (plat === 'capacitor') { return _hasCapacitorSecureStorage(); }
      if (plat === 'tauri') { return _hasTauriSecureStorage(); }
      return typeof sessionStorage !== 'undefined';
    },
    get: function (key) {
      var plat = detectPlatform();
      if (plat === 'capacitor') {
        var capPlugin = _getCapacitorSecurePlugin();
        if (!capPlugin) { return _failClosedNativeStorageError(plat); }
        return capPlugin.get(key);
      }
      if (plat === 'tauri') {
        if (!_hasTauriSecureStorage()) { return _failClosedNativeStorageError(plat); }
        return Promise.resolve(window.__TAURI__.core.invoke('secure_storage_get', { key: key }))
          .then(function (v) { return typeof v === 'string' ? v : null; });
      }
      try { return Promise.resolve(sessionStorage.getItem(key)); } catch (e) { return Promise.reject(e); }
    },
    set: function (key, value) {
      var plat = detectPlatform();
      if (plat === 'capacitor') {
        var capPlugin = _getCapacitorSecurePlugin();
        if (!capPlugin) { return _failClosedNativeStorageError(plat); }
        return capPlugin.set(key, value);
      }
      if (plat === 'tauri') {
        if (!_hasTauriSecureStorage()) { return _failClosedNativeStorageError(plat); }
        return Promise.resolve(window.__TAURI__.core.invoke('secure_storage_set', { key: key, value: String(value) }));
      }
      try { sessionStorage.setItem(key, String(value)); return Promise.resolve(); } catch (e) { return Promise.reject(e); }
    },
    remove: function (key) {
      var plat = detectPlatform();
      if (plat === 'capacitor') {
        var capPlugin = _getCapacitorSecurePlugin();
        if (!capPlugin) { return _failClosedNativeStorageError(plat); }
        return capPlugin.remove(key);
      }
      if (plat === 'tauri') {
        if (!_hasTauriSecureStorage()) { return _failClosedNativeStorageError(plat); }
        return Promise.resolve(window.__TAURI__.core.invoke('secure_storage_remove', { key: key }));
      }
      try { sessionStorage.removeItem(key); return Promise.resolve(); } catch (e) { return Promise.reject(e); }
    }
  };

  function requestMicrophone(constraints) {
    if (!navigator.mediaDevices || typeof navigator.mediaDevices.getUserMedia !== 'function') {
      return Promise.reject(new Error('Microphone capture API is unavailable in this environment.'));
    }
    return navigator.mediaDevices.getUserMedia(constraints || { audio: { echoCancellation: true, noiseSuppression: true } })
      .then(function (stream) {
        activeStreams.push(stream);
        return stream;
      });
  }

  function releaseMediaStream(stream) {
    if (!stream || typeof stream.getTracks !== 'function') { return; }
    stream.getTracks().forEach(function (t) { try { t.stop(); } catch (e) { /* ignore */ } });
    activeStreams = activeStreams.filter(function (s) { return s !== stream; });
  }

  function releaseAllMedia() {
    activeStreams.slice().forEach(releaseMediaStream);
    activeSocketControllers.slice().forEach(function (ctrl) {
      try { ctrl.close(); } catch (e) { /* ignore */ }
    });
    activeSocketControllers = [];
  }

  function createReconnectingVoiceSocket(path, handlers, options) {
    handlers = handlers || {};
    options = options || {};
    var attempts = 0;
    var maxAttempts = typeof options.maxAttempts === 'number' ? options.maxAttempts : 5;
    var baseDelayMs = typeof options.baseDelayMs === 'number' ? options.baseDelayMs : 1000;
    var maxDelayMs = typeof options.maxDelayMs === 'number' ? options.maxDelayMs : 15000;
    var maxTotalRecoveryMs = typeof options.maxTotalRecoveryMs === 'number' ? options.maxTotalRecoveryMs : 30000;
    var minStableConnectionMs = typeof options.minStableConnectionMs === 'number' ? options.minStableConnectionMs : 5000;
    var isAuthorized = typeof options.isAuthorized === 'function'
      ? options.isAuthorized
      : function () { return !window.SalesApi || window.SalesApi.isAuthenticated(); };

    var permanentlyClosed = false;
    var currentWs = null;
    var retryTimer = null;
    var openedAt = 0;
    var recoveryStartedAt = 0;

    function clearRetryTimer() {
      if (retryTimer !== null) {
        clearTimeout(retryTimer);
        retryTimer = null;
      }
    }

    function connect() {
      if (permanentlyClosed) { return; }
      if (!isAuthorized()) {
        permanentlyClosed = true;
        return;
      }
      var wsUrl = resolveWebSocketUrl(path);
      var ws = new WebSocket(wsUrl);
      currentWs = ws;
      ws.onopen = function (ev) {
        openedAt = Date.now();
        if (handlers.onOpen) { handlers.onOpen(ev, ws); }
      };
      ws.onmessage = function (ev) {
        if (handlers.onMessage) { handlers.onMessage(ev, ws); }
      };
      ws.onerror = function (ev) {
        if (handlers.onError) { handlers.onError(ev); }
      };
      ws.onclose = function (ev) {
        var code = ev && typeof ev.code === 'number' ? ev.code : 1006;
        if (handlers.onClose) { handlers.onClose(ev); }
        if (permanentlyClosed) { return; }
        // Never retry after explicit auth/policy denial or revoked session
        if (AUTH_FAILURE_CLOSE_CODES.indexOf(code) !== -1 || !isAuthorized()) {
          permanentlyClosed = true;
          clearRetryTimer();
          return;
        }
        var now = Date.now();
        // Reset retry budget only if the connection stayed healthy past minStableConnectionMs
        if (openedAt > 0 && (now - openedAt) >= minStableConnectionMs) {
          attempts = 0;
          recoveryStartedAt = 0;
        }
        if (recoveryStartedAt === 0) {
          recoveryStartedAt = now;
        }
        if (attempts >= maxAttempts || (now - recoveryStartedAt) >= maxTotalRecoveryMs) {
          permanentlyClosed = true;
          clearRetryTimer();
          return;
        }
        var delayMs = Math.min(maxDelayMs, baseDelayMs * Math.pow(2, attempts));
        attempts += 1;
        retryTimer = setTimeout(function () {
          retryTimer = null;
          connect();
        }, delayMs);
      };
    }

    var controller = {
      send: function (data) { if (!permanentlyClosed && currentWs && currentWs.readyState === 1) { currentWs.send(data); } },
      isClosed: function () { return permanentlyClosed; },
      close: function () {
        permanentlyClosed = true;
        clearRetryTimer();
        activeSocketControllers = activeSocketControllers.filter(function (c) { return c !== controller; });
        if (currentWs) {
          try { currentWs.close(1000, 'client_closed'); } catch (e) { /* ignore */ }
          currentWs = null;
        }
      }
    };

    activeSocketControllers.push(controller);
    connect();
    return controller;
  }

  function notify(title, body) {
    var plat = detectPlatform();
    if (plat === 'capacitor' && window.Capacitor.Plugins && window.Capacitor.Plugins.LocalNotifications) {
      return window.Capacitor.Plugins.LocalNotifications.schedule({
        notifications: [{ id: Date.now() % 100000, title: String(title), body: String(body || '') }]
      });
    }
    if (plat === 'tauri' && window.__TAURI__ && window.__TAURI__.notification) {
      return Promise.resolve(window.__TAURI__.notification.sendNotification({ title: String(title), body: String(body || '') }));
    }
    if (typeof window.Notification === 'function' && window.Notification.permission === 'granted') {
      return Promise.resolve(new window.Notification(String(title), { body: String(body || '') }));
    }
    return Promise.resolve(null);
  }

  function pauseAnimations() {
    if (window.gsap && window.gsap.globalTimeline) {
      try { window.gsap.globalTimeline.pause(); } catch (e) { /* ignore */ }
    }
  }

  function resumeAnimations() {
    if (window.gsap && window.gsap.globalTimeline) {
      try { window.gsap.globalTimeline.resume(); } catch (e) { /* ignore */ }
    }
  }

  function handleBackground() {
    pauseAnimations();
    if (!activeCallBackgroundAllowed) {
      activeStreams.slice().forEach(releaseMediaStream);
    }
  }

  function safeLogoutCleanup() {
    releaseAllMedia();
    pauseAnimations();
    var keys = ['salesai.session', 'salesai.refresh_token'];
    var ops = keys.map(function (k) {
      return secureStorage.remove(k).catch(function () { return null; });
    });
    return Promise.all(ops);
  }

  _initTrustedOriginsFromHost();

  if (typeof document !== 'undefined' && document.addEventListener) {
    document.addEventListener('visibilitychange', function () {
      if (document.hidden) {
        handleBackground();
      } else {
        resumeAnimations();
      }
    });
  }
  if (typeof window !== 'undefined' && window.addEventListener) {
    window.addEventListener('pagehide', releaseAllMedia);
  }

  window.SeliaNative = {
    detectPlatform: detectPlatform,
    isNative: isNative,
    configure: configure,
    isAllowedBackendOrigin: isAllowedBackendOrigin,
    getBackendOrigin: getBackendOrigin,
    setBackendOrigin: setBackendOrigin,
    resolveApiUrl: resolveApiUrl,
    resolveWebSocketUrl: resolveWebSocketUrl,
    secureStorage: secureStorage,
    requestMicrophone: requestMicrophone,
    releaseMediaStream: releaseMediaStream,
    releaseAllMedia: releaseAllMedia,
    createReconnectingVoiceSocket: createReconnectingVoiceSocket,
    notify: notify,
    pauseAnimations: pauseAnimations,
    resumeAnimations: resumeAnimations,
    handleBackground: handleBackground,
    safeLogoutCleanup: safeLogoutCleanup
  };
})();
