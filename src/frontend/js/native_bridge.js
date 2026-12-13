/**
 * SELIA — SHARED NATIVE APPLICATION FOUNDATION (Phase C10 Capacitor / C11 Tauri)
 *
 * Reusable runtime bridge for Web, Capacitor (Android/iOS), and Tauri (Windows/macOS/Linux):
 *  - Platform detection ('web' | 'capacitor' | 'tauri')
 *  - Configurable HTTPS/WSS backend origin (zero hardcoded prod hosts or credentials)
 *  - Native secure credential storage adapter (Keychain/Keystore/Stronghold; sessionStorage on web; never localStorage)
 *  - Microphone permission & MediaStream lifecycle cleanup
 *  - Bounded exponential-backoff Voice WebSocket reconnection
 *  - Native notifications wrapper
 *  - App backgrounding / GSAP timeline pause / safe logout cleanup
 */
(function () {
  'use strict';

  var ORIGIN_KEY = 'selia.native.backend_origin';
  var activeStreams = [];
  var activeSockets = [];

  function detectPlatform() {
    if (window.Capacitor && typeof window.Capacitor.isNativePlatform === 'function' && window.Capacitor.isNativePlatform()) {
      return 'capacitor';
    }
    if (window.__TAURI__ || window.__TAURI_INTERNALS__) {
      return 'tauri';
    }
    return 'web';
  }

  function isAllowedBackendOrigin(rawUrl) {
    if (!rawUrl || typeof rawUrl !== 'string') { return false; }
    try {
      var parsed = new URL(rawUrl);
      if (parsed.protocol === 'https:') { return true; }
      if (parsed.protocol === 'http:' && (parsed.hostname === '127.0.0.1' || parsed.hostname === 'localhost')) {
        return true;
      }
      return false;
    } catch (e) {
      return false;
    }
  }

  function getBackendOrigin() {
    if (detectPlatform() === 'web') { return ''; }
    try {
      var configured = sessionStorage.getItem(ORIGIN_KEY) || '';
      return isAllowedBackendOrigin(configured) ? configured.replace(/\/+$/, '') : '';
    } catch (e) {
      return '';
    }
  }

  function setBackendOrigin(url) {
    if (!isAllowedBackendOrigin(url)) {
      throw new Error('Backend origin must use HTTPS (or loopback HTTP for local development).');
    }
    var clean = url.replace(/\/+$/, '');
    try { sessionStorage.setItem(ORIGIN_KEY, clean); } catch (e) { /* ignore */ }
    return clean;
  }

  function resolveApiUrl(path) {
    if (!path || /^https?:\/\//i.test(path)) { return path; }
    var origin = getBackendOrigin();
    return origin ? (origin + (path.charAt(0) === '/' ? path : '/' + path)) : path;
  }

  function resolveWebSocketUrl(path) {
    var base = getBackendOrigin() || window.location.origin;
    var wsBase = base.replace(/^https:/i, 'wss:').replace(/^http:/i, 'ws:');
    return wsBase + (path.charAt(0) === '/' ? path : '/' + path);
  }

  var secureStorage = {
    get: function (key) {
      var plat = detectPlatform();
      if (plat === 'capacitor' && window.Capacitor.Plugins && window.Capacitor.Plugins.SecureStoragePlugin) {
        return window.Capacitor.Plugins.SecureStoragePlugin.get({ key: key }).then(function (r) { return r && r.value ? r.value : null; }).catch(function () { return null; });
      }
      if (plat === 'tauri' && window.__TAURI__ && window.__TAURI__.core && typeof window.__TAURI__.core.invoke === 'function') {
        return window.__TAURI__.core.invoke('secure_storage_get', { key: key }).catch(function () { return null; });
      }
      try { return Promise.resolve(sessionStorage.getItem(key)); } catch (e) { return Promise.resolve(null); }
    },
    set: function (key, value) {
      var plat = detectPlatform();
      if (plat === 'capacitor' && window.Capacitor.Plugins && window.Capacitor.Plugins.SecureStoragePlugin) {
        return window.Capacitor.Plugins.SecureStoragePlugin.set({ key: key, value: String(value) });
      }
      if (plat === 'tauri' && window.__TAURI__ && window.__TAURI__.core && typeof window.__TAURI__.core.invoke === 'function') {
        return window.__TAURI__.core.invoke('secure_storage_set', { key: key, value: String(value) });
      }
      try { sessionStorage.setItem(key, String(value)); } catch (e) { /* ignore */ }
      return Promise.resolve();
    },
    remove: function (key) {
      var plat = detectPlatform();
      if (plat === 'capacitor' && window.Capacitor.Plugins && window.Capacitor.Plugins.SecureStoragePlugin) {
        return window.Capacitor.Plugins.SecureStoragePlugin.remove({ key: key }).catch(function () {});
      }
      if (plat === 'tauri' && window.__TAURI__ && window.__TAURI__.core && typeof window.__TAURI__.core.invoke === 'function') {
        return window.__TAURI__.core.invoke('secure_storage_remove', { key: key }).catch(function () {});
      }
      try { sessionStorage.removeItem(key); } catch (e) { /* ignore */ }
      return Promise.resolve();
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
    activeSockets.slice().forEach(function (ws) { try { ws.close(1000, 'cleanup'); } catch (e) { /* ignore */ } });
    activeSockets = [];
  }

  function createReconnectingVoiceSocket(path, handlers) {
    handlers = handlers || {};
    var attempts = 0;
    var maxAttempts = 5;
    var closedByUser = false;
    var currentWs = null;
    var retryTimer = null;

    function connect() {
      var ws = new WebSocket(resolveWebSocketUrl(path));
      currentWs = ws;
      activeSockets.push(ws);
      ws.onopen = function (ev) {
        attempts = 0;
        if (handlers.onOpen) { handlers.onOpen(ev, ws); }
      };
      ws.onmessage = function (ev) {
        if (handlers.onMessage) { handlers.onMessage(ev, ws); }
      };
      ws.onerror = function (ev) {
        if (handlers.onError) { handlers.onError(ev); }
      };
      ws.onclose = function (ev) {
        activeSockets = activeSockets.filter(function (s) { return s !== ws; });
        if (handlers.onClose) { handlers.onClose(ev); }
        if (!closedByUser && attempts < maxAttempts) {
          var delayMs = Math.min(15000, 1000 * Math.pow(2, attempts));
          attempts += 1;
          retryTimer = window.setTimeout(connect, delayMs);
        }
      };
    }

    connect();
    return {
      send: function (data) { if (currentWs && currentWs.readyState === 1) { currentWs.send(data); } },
      close: function () {
        closedByUser = true;
        if (retryTimer) { window.clearTimeout(retryTimer); }
        if (currentWs) { try { currentWs.close(1000, 'client_closed'); } catch (e) { /* ignore */ } }
      }
    };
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

  function safeLogoutCleanup() {
    releaseAllMedia();
    pauseAnimations();
    return secureStorage.remove('salesai.session');
  }

  document.addEventListener('visibilitychange', function () {
    if (document.hidden) {
      pauseAnimations();
    } else {
      resumeAnimations();
    }
  });
  window.addEventListener('pagehide', releaseAllMedia);

  window.SeliaNative = {
    detectPlatform: detectPlatform,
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
    safeLogoutCleanup: safeLogoutCleanup
  };
})();
