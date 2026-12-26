/* C16 / C11: signs in, reopens and signs out in the Windows desktop app (Tauri + WebView2) over the WebView2 debugging port.
 * Needs the API on http://127.0.0.1:8000, the only backend the shell accepts: run it through scripts/c16/c11_signin_lab.py.
 * Usage: C11_EMAIL=... C11_PASSWORD=... node scripts/c16/c11_webview2_signin.mjs <path to selia-desktop.exe> */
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
const { C11_EMAIL: EMAIL, C11_PASSWORD: PASSWORD } = process.env;
const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'selia-c11-signin-'));
const report = { at: new Date().toISOString(), exe_sha256: crypto.createHash('sha256').update(fs.readFileSync(EXE)).digest('hex'), exe_built: fs.statSync(EXE).mtime.toISOString(), checks: {}, page_errors: [] };
fs.mkdirSync(path.join(OUT, 'c11'), { recursive: true });

async function withApp(work) {
  const port = await new Promise(r => { const s = net.createServer().listen(0, '127.0.0.1', () => { const p = s.address().port; s.close(() => r(p)); }); });
  const app = spawn(EXE, [], { env: { ...process.env, C11_PASSWORD: '', WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS: `--remote-debugging-port=${port}`, WEBVIEW2_USER_DATA_FOLDER: profile }, stdio: 'ignore' });
  let browser;
  try {
    for (let i = 0; !browser; i++) {
      try { browser = await chromium.connectOverCDP(`http://127.0.0.1:${port}`); } catch (e) { if (i > 80 || app.exitCode !== null) throw e; await new Promise(r => setTimeout(r, 500)); }
    }
    let page;
    while (!(page = browser.contexts()[0].pages().find(p => p.url().includes('tauri')))) await new Promise(r => setTimeout(r, 200));
    page.on('console', m => { if (m.type() === 'error') report.page_errors.push(m.text().slice(0, 300)); });
    await page.waitForFunction(() => /Ready|restored/.test(document.getElementById('actionLog').textContent), null, { timeout: 30000 });
    return await work(page);
  } finally {
    await browser?.close().catch(() => {});
    spawnSync('taskkill', ['/PID', String(app.pid), '/T', '/F']);
    await new Promise(r => setTimeout(r, 1500));
  }
}
const text = (page, id) => page.textContent('#' + id);
const stored = page => page.evaluate(() => window.__TAURI__.core.invoke('secure_storage_get', { key: 'salesai.refresh_token' }).then(v => typeof v === 'string' && v.length > 0));
async function signIn(page, password) {
  await page.fill('#emailInput', EMAIL);
  await page.fill('#passInput', password);
  const [answer] = await Promise.all([page.waitForResponse(r => r.url().endsWith('/api/v1/auth/login') && r.request().method() === 'POST', { timeout: 60000 }), page.click('#btnLogin')]);
  await page.waitForFunction(() => !/Authenticating/.test(document.getElementById('actionLog').textContent), null, { timeout: 60000 });
  return { status: answer.status(), message: await text(page, 'actionLog') };
}

const c = report.checks;
try {
  await withApp(async page => {
    report.origin = await text(page, 'diagOrigin'); report.url = page.url();
    c.starts_signed_out = (await text(page, 'diagSession')) === 'UNAUTHENTICATED' && !(await stored(page));
    report.wrong_password = await signIn(page, 'not-' + PASSWORD);
    c.wrong_password_refused_by_the_server = report.wrong_password.status === 401 && report.wrong_password.message === 'Sign-in failed: Invalid email or password' && (await text(page, 'diagSession')) === 'UNAUTHENTICATED';
    report.sign_in = await signIn(page, PASSWORD);
    c.signed_in = report.sign_in.status === 200 && report.sign_in.message === 'Authenticated via RS256 + native secure storage.' && (await text(page, 'diagSession')) === `AUTHENTICATED (${EMAIL})`;
    if (!c.signed_in) throw new Error('not signed in: later steps skipped');
    c.refresh_token_in_windows_credential_store = await stored(page);
    report.authenticated_call_status = await page.evaluate(() => window.SalesApi.fetch('/api/v1/crm/accounts').then(r => r.status, e => String(e)));
    c.authenticated_call_answers = report.authenticated_call_status === 200;
    await page.evaluate(() => { document.getElementById('passInput').value = ''; });
    await page.screenshot({ path: path.join(OUT, 'c11', 'signed_in.png') });
  });
  await withApp(async page => {
    report.reopened_message = await text(page, 'actionLog');
    c.session_restored_after_reopening = (await text(page, 'diagSession')) === `AUTHENTICATED (${EMAIL})`;
    c.voice_reply_audio_plays_in_the_policy = await page.evaluate(() => new Promise(resolve => {
      const b = new Uint8Array(44 + 3200), v = new DataView(b.buffer); // 0.1 s of silence, 16 kHz mono PCM16
      'RIFF....WAVEfmt '.split('').forEach((ch, i) => { b[i] = ch.charCodeAt(0); }); 'data'.split('').forEach((ch, i) => { b[36 + i] = ch.charCodeAt(0); });
      v.setUint32(4, 3236, true); v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true); v.setUint32(24, 16000, true); v.setUint32(28, 32000, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true); v.setUint32(40, 3200, true);
      const a = new Audio('data:audio/wav;base64,' + btoa(String.fromCharCode(...b))); // the way shell.js plays a reply
      a.onloadedmetadata = () => resolve(true); a.onerror = () => resolve(false); setTimeout(() => resolve(false), 5000); a.load();
    }));
    // Revoke the session on the server behind the window's back; its next call is refused for real, and so is the renewal
    const seen = page.waitForRequest(r => r.url().endsWith('/api/v1/crm/accounts') && r.method() === 'GET');
    await page.evaluate(() => window.SalesApi.fetch('/api/v1/crm/accounts').then(r => r.status));
    const bearer = (await seen).headers().authorization;
    report.revoke_status = await page.evaluate(async bearer => {
      const refresh_token = await window.__TAURI__.core.invoke('secure_storage_get', { key: 'salesai.refresh_token' });
      return (await fetch('http://127.0.0.1:8000/api/v1/auth/logout', { method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: bearer }, body: JSON.stringify({ refresh_token }) })).status;
    }, bearer);
    report.call_after_revocation = await page.evaluate(() => window.SalesApi.fetch('/api/v1/crm/accounts').then(r => r.status, e => String(e)));
    await page.waitForFunction(() => /session has ended/.test(document.getElementById('actionLog').textContent), null, { timeout: 15000 });
    c.ended_session_stays_on_the_sign_in_page = report.call_after_revocation === 401 && page.url() === report.url && (await text(page, 'diagSession')) === 'UNAUTHENTICATED' && !(await stored(page));
    c.signs_in_again_afterwards = (await signIn(page, PASSWORD)).status === 200 && (await stored(page));
    await page.click('#btnLogout');
    await page.waitForFunction(() => document.getElementById('diagSession').textContent === 'UNAUTHENTICATED', null, { timeout: 30000 });
    c.sign_out_wipes_the_credential = !(await stored(page));
  });
} catch (e) { report.failure = String(e).slice(0, 400); } finally {
  try { fs.rmSync(profile, { recursive: true, force: true, maxRetries: 5, retryDelay: 500 }); } catch { report.profile_left = profile; }
}
report.result = !report.failure && Object.keys(c).length === 10 && Object.values(c).every(Boolean) ? 'PASS' : 'FAIL';
fs.writeFileSync(path.join(OUT, 'c11_webview2_signin.json'), JSON.stringify(report, null, 1));
console.log(JSON.stringify(report, null, 1));
process.exit(report.result === 'PASS' ? 0 : 1);
