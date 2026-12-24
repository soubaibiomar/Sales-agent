/**
 * The desktop window (Tauri) must be allowed to call the backend its own shell accepts.
 * Two policies apply to the window at once: the one Tauri injects and the page's own <meta> tag; both must agree.
 * `devCsp` is used by development builds only (`tauri dev`, plain `cargo build`); `tauri build` always uses `csp`.
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';

const ROOT = path.resolve(import.meta.dirname, '..', '..');
const read = (...parts) => fs.readFileSync(path.join(ROOT, ...parts), 'utf8');
const { csp, devCsp } = JSON.parse(read('apps', 'desktop', 'src-tauri', 'tauri.conf.json')).app.security;
const pageCsp = read('apps', 'mobile', 'www', 'index.html').match(/http-equiv="Content-Security-Policy" content="([^"]+)"/)[1];

function directives(policy) {
  return Object.fromEntries(policy.split(';').map((d) => d.trim().split(/\s+/)).filter((d) => d[0]).map(([name, ...sources]) => [name, sources]));
}

/** Runs the real bridge and shell as the desktop window does and returns the backend they settle on. */
function backendAcceptedByDesktopShell() {
  const box = {
    URL, Promise, setTimeout, clearTimeout,
    __TAURI__: { core: { invoke: async () => null } },
    SalesApi: { user: () => null, isAuthenticated: () => false, restoreSession: async () => false },
    location: { origin: 'http://tauri.localhost' },
    document: { hidden: false, getElementById: () => null, querySelector: () => null, addEventListener: () => {} },
    addEventListener: () => {},
  };
  box.window = box;
  vm.createContext(box);
  vm.runInContext(read('src', 'frontend', 'js', 'native_bridge.js'), box);
  vm.runInContext(read('apps', 'mobile', 'www', 'shell.js'), box);
  assert.equal(box.SeliaNative.detectPlatform(), 'tauri');
  return box.SeliaNative.getBackendOrigin();
}

/** True if connect-src lets the page reach this origin, by exact origin or by scheme (`https:`). */
function connectAllowed(policy, origin) {
  const { protocol } = new URL(origin);
  return directives(policy)['connect-src'].some((source) => source === origin || source === protocol);
}

test('Development builds may call the backend the desktop shell accepts, over HTTP and WebSocket', () => {
  const origin = backendAcceptedByDesktopShell();
  assert.ok(origin, 'the desktop shell must settle on a backend');
  for (const url of [origin, origin.replace(/^http/, 'ws')]) {
    assert.ok(connectAllowed(devCsp, url), `devCsp in tauri.conf.json blocks ${url}`);
    assert.ok(connectAllowed(pageCsp, url), `the policy in apps/mobile/www/index.html blocks ${url}`);
  }
});

test('Every policy of the desktop window allows the data: audio the shell plays voice replies with', () => {
  assert.match(read('apps', 'mobile', 'www', 'shell.js'), /new Audio\('data:audio\/wav;base64,'/);
  for (const [name, policy] of Object.entries({ csp, devCsp, pageCsp })) {
    const d = directives(policy);
    assert.ok((d['media-src'] ?? d['default-src']).includes('data:'), `${name} blocks voice replies`);
  }
});

test('The release policy only allows encrypted backends', () => {
  assert.deepEqual(directives(csp)['connect-src'], ["'self'", 'https:', 'wss:']);
});

test('The development policy only adds loopback addresses to the release policy', () => {
  const release = directives(csp);
  const dev = directives(devCsp);
  const added = dev['connect-src'].filter((source) => !release['connect-src'].includes(source));
  for (const source of added) {
    assert.match(source, /^(http|ws):\/\/127\.0\.0\.1:\d+$/, `${source} is not a loopback address with a fixed port`);
  }
  dev['connect-src'] = release['connect-src'];
  assert.deepEqual(dev, release, 'only connect-src may differ between the two policies');
});
