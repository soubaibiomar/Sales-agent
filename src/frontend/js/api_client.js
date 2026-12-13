/**
 * SALES AI MANAGEMENT — AUTHENTICATED API CLIENT (inspection finding F-20)
 *
 * Every page talks to the backend through SalesApi.fetch:
 *  - the bearer access token issued by /api/v1/auth/login is attached automatically;
 *  - client-chosen tenant headers (X-Tenant-ID) and hardcoded tokens are stripped: the
 *    tenant always comes from the verified token on the server;
 *  - on 401 the refresh token is rotated once (/api/v1/auth/refresh, single-use tokens);
 *    if that fails the user is sent back to the login page.
 * Tokens live in sessionStorage (per tab, cleared when the tab closes), never in
 * localStorage. Pages without a session redirect to login.html.
 */
(function () {
  'use strict';

  var KEY = 'salesai.session';
  var NATIVE_REFRESH_KEY = 'salesai.refresh_token';
  var LOGIN_PAGE = 'login.html';
  var PUBLIC_PAGES = ['login.html', 'quote_view.html'];
  var nativeMemorySession = null;

  function isNativeRuntime() {
    return !!(window.SeliaNative && typeof window.SeliaNative.isNative === 'function' && window.SeliaNative.isNative());
  }

  function readSession() {
    if (isNativeRuntime()) { return nativeMemorySession; }
    try { return JSON.parse(sessionStorage.getItem(KEY) || 'null'); } catch (e) { return null; }
  }

  function writeSession(tokens) {
    if (isNativeRuntime()) {
      // Keep access token strictly in memory; persist ONLY refresh token in native secure storage (fail-closed)
      nativeMemorySession = { access_token: tokens.access_token, refresh_token: tokens.refresh_token, user: tokens.user };
      if (tokens && tokens.refresh_token) {
        return window.SeliaNative.secureStorage.set(NATIVE_REFRESH_KEY, tokens.refresh_token);
      }
      return Promise.resolve();
    }
    try { sessionStorage.setItem(KEY, JSON.stringify(tokens)); } catch (e) { /* storage blocked */ }
    return Promise.resolve();
  }

  function clearSession() {
    nativeMemorySession = null;
    if (window.SeliaNative && typeof window.SeliaNative.safeLogoutCleanup === 'function') {
      window.SeliaNative.safeLogoutCleanup();
    }
    try { sessionStorage.removeItem(KEY); } catch (e) { /* ignore */ }
  }

  function decodeClaims(token) {
    try {
      var part = token.split('.')[1].replace(/-/g, '+').replace(/_/g, '/');
      return JSON.parse(decodeURIComponent(escape(atob(part))));
    } catch (e) { return null; }
  }

  function currentPage() {
    return window.location.pathname.split('/').pop() || 'index.html';
  }

  function goToLogin() {
    clearSession();
    if (currentPage() !== LOGIN_PAGE) {
      window.location.href = LOGIN_PAGE + '?next=' + encodeURIComponent(currentPage() + window.location.search);
    }
  }

  var refreshing = null;
  function refreshTokens() {
    var session = readSession();
    var refreshTokenPromise = (session && session.refresh_token)
      ? Promise.resolve(session.refresh_token)
      : (isNativeRuntime() ? window.SeliaNative.secureStorage.get(NATIVE_REFRESH_KEY).catch(function () { return null; }) : Promise.resolve(null));

    if (!refreshing) {
      refreshing = refreshTokenPromise.then(function (rt) {
        if (!rt) { return false; }
        return window.fetch(resolveEndpoint('/api/v1/auth/refresh'), {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ refresh_token: rt })
        }).then(function (r) {
          if (!r.ok) { return false; }
          return r.json().then(function (data) {
            return Promise.resolve(writeSession({ access_token: data.access_token, refresh_token: data.refresh_token, user: data.user }))
              .then(function () { return true; });
          });
        });
      }).catch(function () { return false; }).finally(function () { refreshing = null; });
    }
    return refreshing;
  }

  function buildHeaders(init) {
    var headers = new Headers((init && init.headers) || {});
    headers.delete('X-Tenant-ID');
    headers.delete('X-Tenant-Id');
    headers.delete('Authorization');
    var session = readSession();
    if (session && session.access_token) {
      headers.set('Authorization', 'Bearer ' + session.access_token);
    }
    return headers;
  }

  function resolveEndpoint(url) {
    if (window.SeliaNative && typeof window.SeliaNative.resolveApiUrl === 'function') {
      return window.SeliaNative.resolveApiUrl(url);
    }
    return url;
  }

  function apiFetch(url, init) {
    init = init || {};
    var targetUrl = resolveEndpoint(url);
    var first = Object.assign({}, init, { headers: buildHeaders(init) });
    return window.fetch(targetUrl, first).then(function (resp) {
      if (resp.status !== 401) { return resp; }
      return refreshTokens().then(function (ok) {
        if (!ok) { goToLogin(); return resp; }
        return window.fetch(targetUrl, Object.assign({}, init, { headers: buildHeaders(init) }));
      });
    });
  }

  function login(email, password, tenantId) {
    return window.fetch(resolveEndpoint('/api/v1/auth/login'), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(Object.assign({ email: email, password: password }, tenantId ? { tenant_id: tenantId } : {}))
    }).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (data) { return { ok: r.ok, status: r.status, data: data }; });
    }).then(function (res) {
      if (res.ok && res.data && !res.data.mfa_required) {
        return Promise.resolve(writeSession({ access_token: res.data.access_token, refresh_token: res.data.refresh_token, user: res.data.user }))
          .then(function () { return res; });
      }
      return res;
    });
  }

  function verifyMfa(tempToken, code) {
    return window.fetch(resolveEndpoint('/api/v1/auth/mfa/verify'), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ temp_token: tempToken, mfa_code: code })
    }).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (data) {
        if (r.ok) {
          return Promise.resolve(writeSession({ access_token: data.access_token, refresh_token: data.refresh_token, user: data.user }))
            .then(function () { return { ok: r.ok, status: r.status, data: data }; });
        }
        return { ok: r.ok, status: r.status, data: data };
      });
    });
  }

  function logout() {
    var p = readSession() ? apiFetch('/api/v1/auth/logout', { method: 'POST' }).catch(function () {}) : Promise.resolve();
    return p.then(function () { clearSession(); window.location.href = LOGIN_PAGE; });
  }

  function user() {
    var session = readSession();
    if (!session) { return null; }
    var claims = decodeClaims(session.access_token) || {};
    var u = session.user || {};
    return {
      id: u.id || claims.sub,
      tenantId: u.tenant_id || claims.tenant_id,
      email: u.email || claims.email,
      fullName: u.full_name || claims.email || '',
      roles: u.roles || claims.roles || [],
      mfaVerified: !!claims.mfa_verified
    };
  }

  /** Refresh display fields (e.g. full name) of the cached session user after a profile edit.
   *  Only presentation data: tokens and claims are untouched; authorisation stays server-side. */
  function updateUser(fields) {
    var session = readSession();
    if (!session) { return; }
    session.user = session.user || {};
    if (fields && typeof fields.full_name === 'string') { session.user.full_name = fields.full_name; }
    writeSession(session);
  }

  /** Small helpers for loading / empty / error states. */
  function renderState(container, kind, message) {
    if (!container) { return; }
    container.innerHTML = '';
    var box = document.createElement('div');
    box.className = 'data-state data-state--' + kind;
    box.setAttribute('role', kind === 'error' ? 'alert' : 'status');
    box.textContent = message;
    container.appendChild(box);
  }

  window.SalesApi = {
    fetch: apiFetch,
    login: login,
    verifyMfa: verifyMfa,
    restoreSession: refreshTokens,
    logout: logout,
    user: user,
    updateUser: updateUser,
    isAuthenticated: function () { return !!readSession(); },
    renderState: renderState
  };

  // Auth guard: every application page needs a session (login & public quote view excepted).
  if (!isNativeRuntime() && PUBLIC_PAGES.indexOf(currentPage()) === -1 && !readSession()) {
    goToLogin();
  }
})();
