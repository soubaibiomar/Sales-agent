/* C16 / C09: the real voice page in Chromium with a fake microphone (started by scripts/c16/live_lab.py).
 *
 *   granted   fake device playing a spoken phrase: listening + VU meter, server VAD, Whisper, speaking,
 *             interrupted (button), handoff, offline
 *   barge_in  the caller talks over the reply: their voice interrupts it and their words become the next turn
 *   denied    permission refused: the page says the microphone is unavailable and keeps typed turns
 *
 * States are read from the page as they happen (MutationObserver), never set by this script. A screenshot of each
 * state and the pixels of the WebGL2 canvas (two frames per state) are the visual evidence.
 */
import crypto from 'node:crypto';
import fs from 'node:fs';
import { createRequire } from 'node:module';
import path from 'node:path';

const require = createRequire(import.meta.url);
const PW = process.env.PLAYWRIGHT_CORE || path.join(process.env.APPDATA, 'npm', 'node_modules', '@playwright', 'cli', 'node_modules', 'playwright-core');
const { chromium } = require(PW);
// The newest Chromium already installed: nothing is downloaded.
const store = path.join(process.env.LOCALAPPDATA, 'ms-playwright');
const build = fs.readdirSync(store).filter(d => /^chromium-\d+$/.test(d)).sort((a, b) => b.split('-')[1] - a.split('-')[1])[0];
const executablePath = path.join(store, build, 'chrome-win64', 'chrome.exe');
const { C09_BASE: BASE, C09_JWT: JWT, C09_OUT: OUT, C09_TURN_WAV: TURN, C09_BARGE_WAV: BARGE } = process.env;
const shots = path.join(OUT, 'c09');
fs.mkdirSync(shots, { recursive: true });
// C09_ONLY reruns one scenario and keeps the others' latest results.
const file = path.join(OUT, 'c09_fake_mic_states.json'), ONLY = process.env.C09_ONLY;
const report = { at: new Date().toISOString(), scenarios: ONLY && fs.existsSync(file) ? JSON.parse(fs.readFileSync(file, 'utf8')).scenarios : {} };
const sha = b => crypto.createHash('sha256').update(b).digest('hex').slice(0, 16);

async function scenario(name, { wav, grant }, steps) {
  if (ONLY && !ONLY.split(",").includes(name)) return;
  // --use-fake-ui-for-media-stream answers the prompt with "allow"; for a refusal the flag is left out and
  // a headless Chromium without a granted permission denies the request
  const args = ['--use-fake-device-for-media-stream', '--autoplay-policy=no-user-gesture-required', '--use-angle=swiftshader', '--enable-unsafe-swiftshader'];
  if (grant) args.push('--use-fake-ui-for-media-stream', `--use-file-for-fake-audio-capture=${wav}%noloop`);
  const browser = await chromium.launch({ headless: true, executablePath, args });
  const out = { at: new Date().toISOString(), states: [], checks: {}, console_errors: [] };
  report.scenarios[name] = out;
  try {
    out.browser = browser.version();
    const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
    if (grant) await context.grantPermissions(['microphone'], { origin: BASE });
    await context.addInitScript(token => {
      sessionStorage.setItem('salesai.session', JSON.stringify({ access_token: token, user: { roles: ['tenant_admin'] } }));
    }, JWT);
    const page = await context.newPage();
    page.on('console', m => { if (m.type() === 'error') out.console_errors.push(m.text().slice(0, 200)); });
    page.on('pageerror', e => out.console_errors.push('pageerror: ' + String(e).slice(0, 200)));
    await page.goto(`${BASE}/app/voice_agent.html`, { waitUntil: 'load' });
    await page.evaluate(() => {
      const host = document.getElementById('agentSphere'), bars = [...document.getElementById('levelMeter').children];
      window.__log = [{ t: 0, state: host.dataset.state }];
      window.__vu = {};
      const t0 = performance.now();
      new MutationObserver(() => {
        const s = host.dataset.state;
        if (window.__log.at(-1).state !== s) window.__log.push({ t: Math.round(performance.now() - t0), state: s, label: document.getElementById('sphereLabel').textContent });
      }).observe(host, { attributes: true, attributeFilter: ['data-state'] });
      setInterval(() => {
        const s = host.dataset.state, lit = bars.filter(b => b.classList.contains('on')).length;
        const v = window.__vu[s] ??= { min: 99, max: 0 };
        v.min = Math.min(v.min, lit); v.max = Math.max(v.max, lit);
      }, 30);
    });
    const h = {
      page, out,
      state: s => page.waitForFunction(x => document.getElementById('agentSphere').dataset.state === x, s, { timeout: 90000 }),
      // waits for a state in the log, so that a short state is not missed between two polls
      reached: (s, from = 0) => page.waitForFunction(([x, n]) => window.__log.slice(n).some(e => e.state === x), [s, from], { timeout: 90000 }),
      logLength: () => page.evaluate(() => window.__log.length),
      async shoot(s) {
        const canvas = page.locator('#agentSphere canvas');
        const a = await canvas.screenshot(); await page.waitForTimeout(120); const b = await canvas.screenshot();
        const now = await page.evaluate(() => ({ state: document.getElementById('agentSphere').dataset.state, renderer: document.querySelector('#agentSphere [data-renderer], #agentSphere').getAttribute('data-renderer') || document.querySelector('[data-renderer]')?.getAttribute('data-renderer') }));
        await page.screenshot({ path: path.join(shots, `${name}_${s}.png`) });
        (out.frames ??= {})[s] = { renderer: now.renderer, state_when_captured: now.state, frame_a: sha(a), frame_b: sha(b), animated: sha(a) !== sha(b) };
      },
      read: () => page.evaluate(() => ({ status: document.getElementById('sessionStatus').textContent, label: document.getElementById('sphereLabel').textContent,
        meter: document.getElementById('levelMeter').dataset.source, caption: document.getElementById('levelCaption').textContent,
        transcript: [...document.querySelectorAll('#conversationFeed li')].map(li => li.innerText.replace(/\s+/g, ' ')) })),
    };
    try { await steps(h); } finally {
      out.states = await page.evaluate(() => window.__log);
      out.vu_lit_bars = await page.evaluate(() => window.__vu);
      out.end = await h.read();
    }
  } catch (e) { out.failure = String(e).slice(0, 400); } finally { await browser.close(); }
  const failed = Object.entries(out.checks).filter(([, ok]) => !ok).map(([k]) => k);
  out.result = !out.failure && !failed.length && Object.keys(out.checks).length ? 'PASS' : 'FAIL';
  console.log(name, out.result, out.failure || '', failed.join(', '), out.states.map(s => s.state).join(' > '));
}

const start = page => page.click('#micBtn');
const longText = 'Bonjour, je cherche un panneau solaire de 400W pour ma maison, quel est le prix ?';
async function typed(h) { await h.page.fill('#textTurnInput', longText); await h.page.click('#textTurnBtn'); }

await scenario('granted', { wav: TURN, grant: true }, async h => {
  await h.shoot('offline');
  await start(h.page);
  await h.state('listening');
  await h.page.waitForTimeout(400);
  h.out.checks.microphone_streaming = (await h.read()).meter === 'microphone';
  await h.shoot('listening');
  await h.reached('transcribing');
  await h.reached('speaking');
  await h.shoot('speaking');
  const mark = await h.logLength();
  if (await h.page.evaluate(() => document.getElementById('agentSphere').dataset.state !== 'speaking')) { await typed(h); await h.reached('speaking', mark); }
  await h.page.click('#bargeInBtn');
  await h.state('interrupted');
  await h.shoot('interrupted');
  await h.page.click('#handoffBtn');
  await h.state('handoff');
  await h.shoot('handoff');
  const live = await h.read(), log = await h.page.evaluate(() => window.__log.map(s => s.state)), vu = await h.page.evaluate(() => window.__vu);
  await h.page.click('#micBtn');
  await h.state('offline');
  const f = h.out.frames;
  Object.assign(h.out.checks, {
    states_in_order: ['connecting', 'listening', 'transcribing', 'speaking', 'interrupted', 'handoff'].every((s, i, a) => i === 0 || log.indexOf(s) > log.indexOf(a[i - 1])),
    vu_silent_then_reacts_to_speech: vu.listening.min === 0 && vu.listening.max >= 2,
    caller_words_transcribed: /panneau|solaire/i.test(live.transcript.join(' ')),
    webgl2_every_state: Object.values(f).every(x => x.renderer === 'webgl2'),
    captured_in_the_named_state: Object.entries(f).every(([s, x]) => x.state_when_captured === s),
    sphere_animates_while_live: f.listening.animated && f.speaking.animated,
    microphone_released_at_the_end: (await h.read()).meter === 'none',
  });
});

await scenario('barge_in', { wav: BARGE, grant: true }, async h => {
  await start(h.page);
  await h.state('listening');
  await h.page.waitForTimeout(8000); // the reply (about 10 s of audio) must be playing when the caller speaks, 15 s in
  await typed(h);
  await h.state('speaking');
  await h.reached('interrupted'); // nobody clicks the button in this scenario
  await h.shoot('interrupted');
  h.out.checks.reply_interrupted_by_the_callers_voice = !(await h.read()).transcript.some(t => /CLIENT .*(question|attendez)/i.test(t));
  h.out.checks.meter_lit_while_the_reply_played = await h.page.evaluate(() => window.__vu.speaking.max >= 2);
  // what the caller said over the reply is not lost: it becomes the next turn
  await h.page.waitForFunction(() => document.getElementById('ctxTurns').textContent === '2', null, { timeout: 60000 });
  h.out.checks.callers_words_answered_next = /question|attendez/i.test((await h.read()).transcript.join(' '));
});

await scenario('denied', { grant: false }, async h => {
  await start(h.page);
  await h.state('idle');
  await h.shoot('idle');
  const r = await h.read();
  h.out.checks.page_says_microphone_unavailable = /Micro indisponible/.test(r.label) && /Micro non autorisé/.test(r.transcript.join(' '));
  h.out.checks.never_claims_to_listen = !(await h.page.evaluate(() => window.__log.some(s => s.state === 'listening')));
  h.out.checks.meter_inactive = r.meter === 'none';
  await typed(h);
  await h.reached('speaking');
  h.out.checks.typed_turn_still_answered = true;
});

report.result = Object.values(report.scenarios).every(s => s.result === 'PASS') ? 'PASS' : 'FAIL';
fs.writeFileSync(file, JSON.stringify(report, null, 1));
process.exit((ONLY ? (ONLY.split(",").every(n => report.scenarios[n].result === "PASS") ? "PASS" : "FAIL") : report.result) === 'PASS' ? 0 : 1);
