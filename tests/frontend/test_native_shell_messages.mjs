/** The native shell (desktop and mobile): what it says when the server refuses a sign-in or ends a session. */
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';

const ROOT = path.resolve(import.meta.dirname, '..', '..');
const load = (box, ...parts) => vm.runInContext(fs.readFileSync(path.join(ROOT, ...parts), 'utf8'), box);
const settle = () => new Promise((r) => setTimeout(r, 20));
const answer = (status, data) => ({ ok: status < 400, status, json: async () => data });

/** The real bridge, API client and shell in a desktop window, with `server(url)` as the backend. */
async function openShell(server) {
  const vault = new Map();
  const elements = new Map();
  const element = (id) => {
    if (!elements.has(id)) elements.set(id, { textContent: '', value: '', hidden: true, addEventListener(_, fn) { this.click = fn; } });
    return elements.get(id);
  };
  const box = {
    URL, Headers, Promise, setTimeout, clearTimeout, atob,
    sessionStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
    __TAURI__: { core: { invoke: async (cmd, { key, value }) => {
      if (cmd === 'secure_storage_set') vault.set(key, value);
      if (cmd === 'secure_storage_remove') vault.delete(key);
      return cmd === 'secure_storage_get' ? vault.get(key) ?? null : null;
    } } },
    location: { origin: 'http://tauri.localhost', pathname: '/', search: '', href: 'http://tauri.localhost/' },
    document: { hidden: false, getElementById: element, querySelector: () => null, addEventListener: () => {} },
    addEventListener: () => {},
    fetch: async (url) => server(new URL(url).pathname),
  };
  box.window = box;
  vm.createContext(box);
  load(box, 'src', 'frontend', 'js', 'native_bridge.js');
  load(box, 'src', 'frontend', 'js', 'api_client.js');
  load(box, 'apps', 'mobile', 'www', 'shell.js');
  await settle();
  element('emailInput').value = 'user@example.com';
  element('passInput').value = 'a-password';
  return { box, vault, element, log: () => element('actionLog').textContent };
}

for (const [name, status, data, expected] of [
  ['the API error object', 401, { detail: { error: 'Invalid email or password', correlation_id: 'x' } }, 'Invalid email or password'],
  ['field errors', 422, { detail: [{ loc: ['body', 'email'], msg: 'value is not a valid email address' }] }, 'value is not a valid email address'],
  ['a plain string', 409, { detail: 'Conflict' }, 'Conflict'],
  ['a masked server error', 500, { error: 'An internal server error occurred.' }, 'An internal server error occurred.'],
  ['an answer without a message', 502, {}, 'HTTP 502'],
]) {
  test(`A refused sign-in shows ${name}`, async () => {
    const { element, log } = await openShell(() => answer(status, data));
    element('btnLogin').click();
    await settle();
    assert.equal(log(), `Sign-in failed: ${expected}`);
  });
}

test('A refused MFA code shows the server message', async () => {
  const { element, log } = await openShell((url) => (url.endsWith('/login')
    ? answer(200, { mfa_required: true, temp_token: 't' })
    : answer(401, { detail: { error: 'Invalid 6-digit MFA code' } })));
  element('btnLogin').click();
  await settle();
  element('mfaCodeInput').value = '000000';
  element('btnVerifyMfa').click();
  await settle();
  assert.equal(log(), 'MFA failed: Invalid 6-digit MFA code');
});

test('A session the server ends is wiped, and the window stays on its own sign-in form', async () => {
  const { box, vault, log } = await openShell((url) => (url.endsWith('/login')
    ? answer(200, { access_token: 'h.e30.s', refresh_token: 'rt', user: { id: 'u', email: 'user@example.com' } })
    : answer(401, {})));
  await box.SalesApi.login('user@example.com', 'a-password');
  assert.equal(vault.get('salesai.refresh_token'), 'rt');
  const res = await box.SalesApi.fetch('/api/v1/crm/accounts');
  await settle();
  assert.equal(res.status, 401);
  assert.equal(box.location.href, 'http://tauri.localhost/', 'login.html does not exist in the native apps');
  assert.equal(box.SalesApi.isAuthenticated(), false);
  assert.equal(vault.size, 0);
  assert.equal(log(), 'Your session has ended — sign in again.');
});
