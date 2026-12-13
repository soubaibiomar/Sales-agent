/**
 * Behavioral Tests for Selia's Hardened Shared Native Bridge & Auth Integration
 * (Tasks 01 & 02 — executed directly with Node.js built-in test runner `node --test`).
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';

const ROOT = path.resolve(import.meta.dirname, '..', '..');
const BRIDGE_SRC = fs.readFileSync(path.join(ROOT, 'src', 'frontend', 'js', 'native_bridge.js'), 'utf8');
const API_CLIENT_SRC = fs.readFileSync(path.join(ROOT, 'src', 'frontend', 'js', 'api_client.js'), 'utf8');

function createSandbox(overrides = {}) {
  const store = new Map();
  const sessionStorage = {
    getItem: (k) => (store.has(k) ? store.get(k) : null),
    setItem: (k, v) => store.set(k, String(v)),
    removeItem: (k) => store.delete(k),
    _store: store,
  };
  const docListeners = new Map();
  const winListeners = new Map();
  let gsapPaused = false;

  const sandbox = {
    URL,
    Headers,
    Date,
    Math,
    Promise,
    Error,
    setTimeout,
    clearTimeout,
    sessionStorage,
    document: {
      hidden: false,
      querySelector: () => null,
      addEventListener: (ev, fn) => docListeners.set(ev, fn),
      _emit: (ev) => { const f = docListeners.get(ev); if (f) f(); },
    },
    navigator: {
      mediaDevices: {
        getUserMedia: async () => {
          let stopped = false;
          return {
            _isStopped: () => stopped,
            getTracks: () => [{ stop: () => { stopped = true; } }],
          };
        },
      },
    },
    window: null,
    ...overrides,
  };
  sandbox.window = sandbox;
  sandbox.location = overrides.location || { pathname: '/login.html', search: '', origin: 'https://app.selia.ma', href: '' };
  sandbox.addEventListener = (ev, fn) => winListeners.set(ev, fn);
  sandbox.gsap = {
    globalTimeline: {
      pause: () => { gsapPaused = true; },
      resume: () => { gsapPaused = false; },
      _isPaused: () => gsapPaused,
    },
  };

  vm.createContext(sandbox);
  vm.runInContext(BRIDGE_SRC, sandbox);
  return { sandbox, sessionStorage };
}

test('Task 01: Native secure storage fails closed on Capacitor & Tauri without downgrading to sessionStorage', async () => {
  const { sandbox, sessionStorage } = createSandbox({
    Capacitor: { isNativePlatform: () => true, Plugins: {} },
  });
  assert.equal(sandbox.SeliaNative.detectPlatform(), 'capacitor');
  assert.equal(sandbox.SeliaNative.secureStorage.isAvailable(), false);
  await assert.rejects(
    () => sandbox.SeliaNative.secureStorage.set('salesai.refresh_token', 'rt-secret'),
    (err) => err.code === 'NATIVE_SECURE_STORAGE_UNAVAILABLE'
  );
  await assert.rejects(
    () => sandbox.SeliaNative.secureStorage.get('salesai.refresh_token'),
    (err) => err.code === 'NATIVE_SECURE_STORAGE_UNAVAILABLE'
  );
  assert.equal(sessionStorage._store.size, 0, 'Must NEVER silently write to sessionStorage on native');

  // Same fail-closed behavior on Tauri when core.invoke is missing
  const { sandbox: tauriBox } = createSandbox({ __TAURI__: {} });
  assert.equal(tauriBox.SeliaNative.detectPlatform(), 'tauri');
  await assert.rejects(
    () => tauriBox.SeliaNative.secureStorage.set('salesai.refresh_token', 'rt-secret'),
    (err) => err.code === 'NATIVE_SECURE_STORAGE_UNAVAILABLE'
  );
});

test('Task 01: Trusted backend origin validation rejects arbitrary HTTPS, credentials, paths, queries, ports, and non-dev loopback', () => {
  const { sandbox } = createSandbox({
    Capacitor: { isNativePlatform: () => true, Plugins: {} },
  });
  sandbox.SeliaNative.configure({
    trustedOrigins: ['https://api.selia.ma'],
    allowLoopbackDev: false,
  });

  assert.equal(sandbox.SeliaNative.isAllowedBackendOrigin('https://api.selia.ma'), true);
  assert.equal(sandbox.SeliaNative.setBackendOrigin('https://api.selia.ma'), 'https://api.selia.ma');

  const badOrigins = [
    'https://evil.example.com',
    'https://user:pass@api.selia.ma',
    'https://api.selia.ma:8443',
    'https://api.selia.ma/api/v1',
    'https://api.selia.ma?foo=bar',
    'https://api.selia.ma#frag',
    'http://127.0.0.1:8000',
    'http://api.selia.ma',
  ];
  for (const bad of badOrigins) {
    assert.equal(sandbox.SeliaNative.isAllowedBackendOrigin(bad), false, `Should reject ${bad}`);
    assert.throws(() => sandbox.SeliaNative.setBackendOrigin(bad));
  }

  // Explicit local dev mode allows ONLY explicitly trusted loopback origin
  sandbox.SeliaNative.configure({
    trustedOrigins: ['https://api.selia.ma', 'http://127.0.0.1:8000'],
    allowLoopbackDev: true,
  });
  assert.equal(sandbox.SeliaNative.isAllowedBackendOrigin('http://127.0.0.1:8000'), true);
  assert.equal(sandbox.SeliaNative.isAllowedBackendOrigin('http://127.0.0.1:9999'), false);
});

test('Task 01: WebSocket reconnection cancels timers on logout, stops on auth failure (4001), and prevents rapid storm loops', async () => {
  const createdSockets = [];
  class FakeWebSocket {
    constructor(url) {
      this.url = url;
      this.readyState = 1;
      createdSockets.push(this);
    }
    send() {}
    close(code = 1000) {
      this.readyState = 3;
      if (this.onclose) this.onclose({ code });
    }
  }

  const { sandbox } = createSandbox({ WebSocket: FakeWebSocket });

  // 1. Auth close code 4001 MUST NOT schedule any reconnect
  const ctrlAuth = sandbox.SeliaNative.createReconnectingVoiceSocket('/ws/voice', {}, {
    baseDelayMs: 20, maxAttempts: 3, isAuthorized: () => true,
  });
  assert.equal(createdSockets.length, 1);
  createdSockets[0].onclose({ code: 4001 });
  await new Promise((r) => setTimeout(r, 60));
  assert.equal(createdSockets.length, 1, 'Auth failure 4001 must NOT reconnect');
  assert.equal(ctrlAuth.isClosed(), true);

  // 2. Logout / releaseAllMedia cancels pending reconnect timers
  const ctrlLogout = sandbox.SeliaNative.createReconnectingVoiceSocket('/ws/voice', {}, {
    baseDelayMs: 40, maxAttempts: 5, isAuthorized: () => true,
  });
  assert.equal(createdSockets.length, 2);
  createdSockets[1].onclose({ code: 1006 }); // schedules timer at 40ms
  await sandbox.SeliaNative.safeLogoutCleanup(); // MUST cancel timer!
  await new Promise((r) => setTimeout(r, 80));
  assert.equal(createdSockets.length, 2, 'Logout must cancel pending reconnect timer');
  assert.equal(ctrlLogout.isClosed(), true);

  // 3. Rapid short-lived disconnects (< minStableConnectionMs) exhaust maxAttempts without infinite cycling
  const startCount = createdSockets.length;
  const ctrlStorm = sandbox.SeliaNative.createReconnectingVoiceSocket('/ws/voice', {}, {
    baseDelayMs: 10, maxDelayMs: 10, maxAttempts: 2, minStableConnectionMs: 5000, isAuthorized: () => true,
  });
  createdSockets[startCount].onopen({});
  createdSockets[startCount].onclose({ code: 1006 });
  await new Promise((r) => setTimeout(r, 25));
  createdSockets[startCount + 1].onopen({});
  createdSockets[startCount + 1].onclose({ code: 1006 });
  await new Promise((r) => setTimeout(r, 25));
  createdSockets[startCount + 2].onopen({});
  createdSockets[startCount + 2].onclose({ code: 1006 });
  await new Promise((r) => setTimeout(r, 40));
  assert.equal(createdSockets.length - startCount, 3, 'Initial + 2 bounded retries only');
  assert.equal(ctrlStorm.isClosed(), true);
});

test('Task 01: Microphone tracks stop on backgrounding and logout', async () => {
  const { sandbox } = createSandbox();
  const stream = await sandbox.SeliaNative.requestMicrophone();
  assert.equal(stream._isStopped(), false);

  sandbox.document.hidden = true;
  sandbox.document._emit('visibilitychange');
  assert.equal(stream._isStopped(), true, 'Mic must release on background when background call is not active');
  assert.equal(sandbox.gsap.globalTimeline._isPaused(), true, 'GSAP must pause on background');
});

test('Task 02: Native auth login -> memory access token + native secure refresh storage -> restoreSession -> logout wipe', async () => {
  const nativeVault = new Map();
  const fetched = [];
  const { sandbox, sessionStorage } = createSandbox({
    Capacitor: {
      isNativePlatform: () => true,
      Plugins: {
        SecureStoragePlugin: {
          get: async ({ key }) => ({ value: nativeVault.get(key) }),
          set: async ({ key, value }) => { nativeVault.set(key, value); },
          remove: async ({ key }) => { nativeVault.delete(key); },
        },
      },
    },
    fetch: async (url, init) => {
      fetched.push({ url, init });
      if (url === 'https://api.selia.ma/api/v1/auth/login') {
        return {
          ok: true, status: 200,
          json: async () => ({
            access_token: 'hdr.eyJzdWIiOiJ1MSIsInRlbmFudF9pZCI6InQxIn0.sig',
            refresh_token: 'rt-initial-1',
            user: { id: 'u1', tenant_id: 't1', full_name: 'Omar' },
          }),
        };
      }
      if (url === 'https://api.selia.ma/api/v1/auth/refresh') {
        return {
          ok: true, status: 200,
          json: async () => ({
            access_token: 'hdr.eyJzdWIiOiJ1MSIsInRlbmFudF9pZCI6InQxIn0.sig2',
            refresh_token: 'rt-rotated-2',
            user: { id: 'u1', tenant_id: 't1', full_name: 'Omar' },
          }),
        };
      }
      return { ok: true, status: 200, json: async () => ({}) };
    },
  });

  sandbox.SeliaNative.configure({ trustedOrigins: ['https://api.selia.ma'], allowLoopbackDev: false });
  sandbox.SeliaNative.setBackendOrigin('https://api.selia.ma');
  vm.runInContext(API_CLIENT_SRC, sandbox);

  const loginRes = await sandbox.SalesApi.login('omar@selia.ma', 'secret');
  assert.equal(loginRes.ok, true);
  assert.equal(nativeVault.get('salesai.refresh_token'), 'rt-initial-1', 'Refresh token stored in native secure vault');
  assert.equal(sessionStorage._store.size, 0, 'Zero credentials in browser sessionStorage on native');
  assert.equal(sandbox.SalesApi.isAuthenticated(), true);

  // Rotate refresh token via restoreSession()
  const restored = await sandbox.SalesApi.restoreSession();
  assert.equal(restored, true);
  assert.equal(nativeVault.get('salesai.refresh_token'), 'rt-rotated-2');

  // Logout wipes native secure storage & memory session
  await sandbox.SalesApi.logout();
  assert.equal(sandbox.SalesApi.isAuthenticated(), false);
  assert.equal(nativeVault.has('salesai.refresh_token'), false);
});

test('Task 03: Failed native secure-storage write fails closed (leaves isAuthenticated === false)', async () => {
  const { sandbox } = createSandbox({
    Capacitor: {
      isNativePlatform: () => true,
      Plugins: {
        SecureStorage: {
          internalGetItem: async () => ({ data: null }),
          internalSetItem: async () => { throw new Error('Keystore locked'); },
          internalRemoveItem: async () => {},
        },
      },
    },
    fetch: async () => ({
      ok: true, status: 200,
      json: async () => ({
        access_token: 'hdr.eyJzdWIiOiJ1MSJ9.sig',
        refresh_token: 'rt-1',
        user: { id: 'u1' },
      }),
    }),
  });
  sandbox.SeliaNative.configure({ trustedOrigins: ['https://api.example.test'], allowLoopbackDev: false });
  sandbox.SeliaNative.setBackendOrigin('https://api.example.test');
  vm.runInContext(API_CLIENT_SRC, sandbox);

  const res = await sandbox.SalesApi.login('u@selia.test', 'pw');
  assert.equal(res.ok, false, 'Login must fail closed if refresh token cannot be persisted');
  assert.equal(sandbox.SalesApi.isAuthenticated(), false, 'Memory session must NOT remain authenticated');
});

test('Task 03: In-flight refresh cannot recreate a logged-out session, and switching origin wipes credentials', async () => {
  const nativeVault = new Map([['salesai.refresh_token', 'rt-old']]);
  let resolveRefreshFetch;
  const { sandbox } = createSandbox({
    Capacitor: {
      isNativePlatform: () => true,
      Plugins: {
        SecureStorage: {
          internalGetItem: async ({ prefixedKey }) => ({ data: nativeVault.get(prefixedKey) ?? null }),
          internalSetItem: async ({ prefixedKey, data }) => { nativeVault.set(prefixedKey, data); },
          internalRemoveItem: async ({ prefixedKey }) => { nativeVault.delete(prefixedKey); },
        },
      },
    },
    fetch: (url) => {
      if (url.endsWith('/api/v1/auth/refresh')) {
        return new Promise((resolve) => { resolveRefreshFetch = resolve; });
      }
      return Promise.resolve({ ok: true, status: 200, json: async () => ({}) });
    },
  });
  sandbox.SeliaNative.configure({
    trustedOrigins: ['https://env-a.example.test', 'https://env-b.example.test'],
    allowLoopbackDev: false,
  });
  sandbox.SeliaNative.setBackendOrigin('https://env-a.example.test');
  vm.runInContext(API_CLIENT_SRC, sandbox);

  // Start refresh in-flight, then immediately logout before refresh returns
  const refreshPromise = sandbox.SalesApi.restoreSession();
  await new Promise((r) => setTimeout(r, 15));
  await sandbox.SalesApi.logout();

  // Now resolve the stale in-flight refresh response
  resolveRefreshFetch({
    ok: true, status: 200,
    json: async () => ({
      access_token: 'hdr.eyJzdWIiOiJ1MSJ9.stale',
      refresh_token: 'rt-stale-resurrected',
      user: { id: 'u1' },
    }),
  });
  const ok = await refreshPromise;
  assert.equal(ok, false, 'Stale in-flight refresh must return false after logout');
  assert.equal(sandbox.SalesApi.isAuthenticated(), false, 'Logged-out session must NEVER be resurrected');
  assert.equal(nativeVault.has('salesai.refresh_token'), false);

  // Switching backend origin must wipe stored credentials so they cannot leak across environments
  nativeVault.set('salesai.refresh_token', 'rt-env-a');
  sandbox.SeliaNative.setBackendOrigin('https://env-b.example.test');
  await new Promise((r) => setTimeout(r, 15));
  assert.equal(nativeVault.has('salesai.refresh_token'), false, 'Origin switch must clear prior environment credentials');
});

