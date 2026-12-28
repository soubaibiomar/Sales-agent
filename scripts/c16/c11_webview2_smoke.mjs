/* C16 / C11: clicks through the already built Windows desktop app (Tauri + WebView2) over the WebView2 debugging port.
 * The port is opened by an environment variable of this one process; the app and its configuration are not changed.
 * Stops short of a real sign-in: the shell only accepts http://127.0.0.1:8000, which must not be another program's.
 * Usage: node scripts/c16/c11_webview2_smoke.mjs <path to selia-desktop.exe> */
import { spawn, spawnSync } from 'node:child_process';
import crypto from 'node:crypto';
import fs from 'node:fs';
import { createRequire } from 'node:module';
import net from 'node:net';
import os from 'node:os';
import path from 'node:path';

const require = createRequire(import.meta.url);
const { chromium } = require(process.env.PLAYWRIGHT_CORE || path.join(process.env.APPDATA, 'npm', 'node_modules', '@playwright', 'cli', 'node_modules', 'playwright-core'));
const EXE = path.resolve(process.argv[2]);
const OUT = path.resolve(import.meta.dirname, '..', '..', 'evidence', 'commercial', 'c16_ops_latency_qa');
const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'selia-c11-'));
const port = await new Promise(r => { const s = net.createServer().listen(0, '127.0.0.1', () => { const p = s.address().port; s.close(() => r(p)); }); });
const report = { at: new Date().toISOString(), exe_sha256: crypto.createHash('sha256').update(fs.readFileSync(EXE)).digest('hex'), exe_built: fs.statSync(EXE).mtime.toISOString(), checks: {} };
fs.mkdirSync(path.join(OUT, 'c11'), { recursive: true });
const t0 = performance.now();
const app = spawn(EXE, [], { env: { ...process.env, WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS: `--remote-debugging-port=${port}`, WEBVIEW2_USER_DATA_FOLDER: profile }, stdio: 'ignore' });
let browser;
try {
  for (let i = 0; !browser; i++) {
    try { browser = await chromium.connectOverCDP(`http://127.0.0.1:${port}`); } catch (e) { if (i > 80 || app.exitCode !== null) throw e; await new Promise(r => setTimeout(r, 500)); }
  }
  let page;
  while (!(page = browser.contexts()[0].pages().find(p => p.url().includes('tauri')))) await new Promise(r => setTimeout(r, 200));
  await page.waitForFunction(() => /Ready|restored/.test(document.getElementById('actionLog').textContent), null, { timeout: 30000 });
  report.first_ready_ms = Math.round(performance.now() - t0);
  const text = id => page.textContent('#' + id);
  report.webview2 = browser.version(); report.url = page.url();
  report.diagnostics = { platform: await text('diagPlatform'), storage: await text('diagStorage'), session: await text('diagSession'), origin: await text('diagOrigin') };
  const c = report.checks;
  c.native_platform_detected = report.diagnostics.platform === 'tauri';
  c.windows_credential_store_available = report.diagnostics.storage === 'AVAILABLE (NATIVE)';
  c.starts_signed_out = report.diagnostics.session === 'UNAUTHENTICATED';
  await page.screenshot({ path: path.join(OUT, 'c11', 'started.png') });
  await page.click('#btnLogin');
  c.empty_sign_in_refused = (await text('actionLog')) === 'Enter email and password.';
  await page.click('#btnStartVoice');
  c.voice_needs_a_session = /Authenticate first/.test(await text('actionLog'));
  await page.click('#btnApplyOrigin');
  await page.waitForFunction(() => /Profile switched/.test(document.getElementById('actionLog').textContent));
  c.profile_switch_answers = true;
  c.unknown_storage_key_refused = await page.evaluate(() => window.__TAURI__.core.invoke('secure_storage_get', { key: 'arbitrary.key' }).then(() => false, e => /Disallowed/.test(String(e))));
  // Would the page be allowed to call its own backend? Asked of the content security policy: a blocked request is never sent.
  report.backend_call = await page.evaluate(() => new Promise(resolve => {
    document.addEventListener('securitypolicyviolation', e => resolve({ allowed: false, directive: e.effectiveDirective, policy: e.originalPolicy }), { once: true });
    fetch('http://127.0.0.1:8000/health', { mode: 'no-cors' }).then(() => resolve({ allowed: true }), () => setTimeout(() => resolve({ allowed: true, note: 'request failed' }), 500));
  }));
  c.security_policy_allows_the_configured_backend = report.backend_call.allowed;
  await page.screenshot({ path: path.join(OUT, 'c11', 'clicked_through.png') });
} catch (e) { report.failure = String(e).slice(0, 400); } finally {
  await browser?.close().catch(() => {});
  spawnSync('taskkill', ['/PID', String(app.pid), '/T', '/F']);
  await new Promise(r => setTimeout(r, 1500));
  try { fs.rmSync(profile, { recursive: true, force: true, maxRetries: 5, retryDelay: 500 }); } catch { report.profile_left = profile; }
}
report.result = !report.failure && Object.values(report.checks).every(Boolean) ? 'PASS' : 'FAIL';
fs.writeFileSync(path.join(OUT, 'c11_webview2_smoke.json'), JSON.stringify(report, null, 1));
console.log(JSON.stringify(report, null, 1));
process.exit(report.result === 'PASS' ? 0 : 1);
