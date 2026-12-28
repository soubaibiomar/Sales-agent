// C08/C09 preview evidence harness — dependency-free (Node >= 22 built-in WebSocket + Chrome DevTools Protocol).
// Usage: node scripts/c08/c08_capture.mjs <baseUrl> <outDir> [shots|a11y|media|perf|record|all]
// Serves nothing itself: point it at a static server exposing src/frontend under /app with the production CSP.
import { spawn } from 'node:child_process';
import { mkdirSync, writeFileSync, rmSync } from 'node:fs';
import { join } from 'node:path';
import { tmpdir } from 'node:os';

const BASE = process.argv[2] || 'http://127.0.0.1:8766/app/c08/';
const OUT = process.argv[3] || 'evidence/commercial/c08-c09';
const MODE = process.argv[4] || 'all';
const CHROME = process.env.CHROME_PATH || 'C:/Program Files/Google/Chrome/Application/chrome.exe';
const PORT = 9333 + Math.floor(Math.random() * 400);
const PAGES = ['index', 'executive', 'voice-studio', 'live-call', 'crm', 'intelligence'];
const VIEWPORTS = [
  { name: 'desktop', width: 1440, height: 900, mobile: false },
  { name: 'laptop', width: 1280, height: 800, mobile: false },
  { name: 'tablet', width: 834, height: 1194, mobile: true },
  { name: 'mobile', width: 390, height: 844, mobile: true },
];
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// ---------- CDP plumbing ----------
async function launch() {
  const prof = join(tmpdir(), 'c08-cdp-' + PORT);
  const proc = spawn(CHROME, ['--headless=new', `--remote-debugging-port=${PORT}`, `--user-data-dir=${prof}`,
    '--hide-scrollbars', '--no-first-run', '--no-default-browser-check', '--enable-gpu', '--use-angle=d3d11', 'about:blank'], { stdio: 'ignore' });
  for (let i = 0; i < 60; i++) {
    try { const r = await fetch(`http://127.0.0.1:${PORT}/json/list`); const l = await r.json(); const p = l.find((t) => t.type === 'page'); if (p) return { proc, prof, ws: p.webSocketDebuggerUrl }; } catch { /* starting */ }
    await sleep(250);
  }
  throw new Error('Chrome did not expose CDP');
}
function client(wsUrl) {
  const ws = new WebSocket(wsUrl); let id = 0; const pending = new Map(); const listeners = new Map();
  ws.onmessage = (ev) => {
    const m = JSON.parse(ev.data);
    if (m.id && pending.has(m.id)) { const { res, rej } = pending.get(m.id); pending.delete(m.id); m.error ? rej(new Error(m.error.message)) : res(m.result); }
    else if (m.method) (listeners.get(m.method) || []).forEach((f) => f(m.params));
  };
  const ready = new Promise((r) => { ws.onopen = r; });
  return {
    ready,
    send: (method, params = {}) => new Promise((res, rej) => { const i = ++id; pending.set(i, { res, rej }); ws.send(JSON.stringify({ id: i, method, params })); }),
    on: (ev, f) => { if (!listeners.has(ev)) listeners.set(ev, []); listeners.get(ev).push(f); },
    off: (ev) => listeners.delete(ev),
    close: () => ws.close(),
  };
}
let c;
const evaluate = async (expr) => { const r = await c.send('Runtime.evaluate', { expression: expr, awaitPromise: true, returnByValue: true }); if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || r.exceptionDetails.text); return r.result.value; };
async function viewport(vp) {
  await c.send('Emulation.setDeviceMetricsOverride', { width: vp.width, height: vp.height, deviceScaleFactor: 1, mobile: vp.mobile, screenWidth: vp.width, screenHeight: vp.height });
  await c.send('Emulation.setTouchEmulationEnabled', { enabled: vp.mobile, maxTouchPoints: vp.mobile ? 5 : 1 });
}
async function media(features) { await c.send('Emulation.setEmulatedMedia', { media: '', features }); }
const consoleLog = [];
async function go(page, settle = 1800) {
  const loaded = new Promise((r) => { c.on('Page.loadEventFired', () => { c.off('Page.loadEventFired'); r(); }); });
  await c.send('Page.navigate', { url: BASE + page + '.html' });
  await loaded; await sleep(settle);
}
async function shot(file, full = false) {
  const r = await c.send('Page.captureScreenshot', { format: 'png', captureBeyondViewport: full });
  writeFileSync(file, Buffer.from(r.data, 'base64'));
}

// ---------- in-page probes ----------
const PROBE_LAYOUT = `(() => {
  const W = document.documentElement.clientWidth, out = { viewport: [innerWidth, innerHeight], scrollWidth: document.documentElement.scrollWidth, overflowX: document.documentElement.scrollWidth - W };
  const small = []; document.querySelectorAll('a[href],button,input,select,textarea,[role=button],[tabindex]:not([tabindex="-1"])').forEach(e => {
    const r = e.getBoundingClientRect(); if (!r.width || !r.height || getComputedStyle(e).visibility === 'hidden') return;
    if (e.closest('.sr-only,[hidden]')) return;
    if ((r.width < 24 || r.height < 24)) small.push((e.getAttribute('aria-label') || e.textContent || e.tagName).trim().slice(0, 40) + ' ' + Math.round(r.width) + 'x' + Math.round(r.height));
  });
  out.targetsUnder24 = small;
  const dock = document.querySelector('.dock'); out.dockVisible = !!dock && getComputedStyle(dock).display !== 'none';
  out.dockOrder = dock ? [...dock.querySelectorAll('[data-dock-tab], .dock-action')].map(e => e.dataset.dockTab || 'ACTION') : [];
  out.dockTargets = dock ? [...dock.querySelectorAll('[data-dock-tab], .dock-action')].map(e => { const r = e.getBoundingClientRect(); return Math.round(r.width) + 'x' + Math.round(r.height); }) : [];
  const rail = document.querySelector('.rail'); out.railVisible = !!rail && getComputedStyle(rail).display !== 'none';
  return out; })()`;

const PROBE_A11Y = `(() => {
  const lum = (c) => { const m = c.match(/[\\d.]+/g).map(Number); const [r, g, b] = m.slice(0, 3).map(v => { v /= 255; return v <= .03928 ? v / 12.92 : Math.pow((v + .055) / 1.055, 2.4); }); return { L: .2126 * r + .7152 * g + .0722 * b, a: m.length > 3 ? m[3] : 1, rgb: m.slice(0, 3) }; };
  const mix = (top, a, bot) => top.map((v, i) => v * a + bot[i] * (1 - a));
  const L = (rgb) => { const [r, g, b] = rgb.map(v => { v /= 255; return v <= .03928 ? v / 12.92 : Math.pow((v + .055) / 1.055, 2.4); }); return .2126 * r + .7152 * g + .0722 * b; };
  function bgOf(el) { // composite translucent backgrounds up the tree onto the page canvas (approximation: ignores content behind glass)
    const stack = []; for (let e = el; e; e = e.parentElement) { const cs = getComputedStyle(e); const pb = getComputedStyle(e, '::before'); const b = (cs.backgroundColor === 'rgba(0, 0, 0, 0)' && pb.content !== 'none' && pb.position === 'absolute' && pb.backgroundColor !== 'rgba(0, 0, 0, 0)') ? pb.backgroundColor : cs.backgroundColor; if (b && b !== 'rgba(0, 0, 0, 0)' && b !== 'transparent') { const p = lum(b); stack.push(p); if (p.a >= 1) break; } }
    let base = [255, 255, 255]; for (let i = stack.length - 1; i >= 0; i--) base = mix(stack[i].rgb, stack[i].a, base); return base;
  }
  const fails = [], seen = new Set(); let checked = 0;
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) {
    const t = walker.currentNode; if (!t.textContent.trim()) continue; const el = t.parentElement; if (!el || seen.has(el)) continue; seen.add(el);
    if (el.closest('.sr-only,[hidden],[aria-hidden="true"],svg')) continue;
    const r = el.getBoundingClientRect(); if (!r.width || !r.height) continue;
    const cs = getComputedStyle(el); if (cs.visibility === 'hidden' || +cs.opacity === 0) continue;
    const fg = lum(cs.color); const bg = bgOf(el); const fgc = fg.a < 1 ? mix(fg.rgb, fg.a, bg) : fg.rgb;
    const l1 = L(fgc), l2 = L(bg); const ratio = (Math.max(l1, l2) + .05) / (Math.min(l1, l2) + .05);
    const size = parseFloat(cs.fontSize), bold = +cs.fontWeight >= 700; const large = size >= 24 || (bold && size >= 18.66);
    checked++; if (ratio < (large ? 3 : 4.5)) fails.push({ text: t.textContent.trim().slice(0, 50), ratio: +ratio.toFixed(2), size, cls: el.className && el.className.baseVal === undefined ? String(el.className).slice(0, 40) : '' });
  }
  const unnamed = [...document.querySelectorAll('button,a[href],input,select,textarea,[role=button]')].filter(e => !e.closest('[hidden]') && !(e.getAttribute('aria-label') || e.getAttribute('aria-labelledby') || e.textContent.trim() || e.title || (e.id && document.querySelector('label[for="' + e.id + '"]')) || e.placeholder)).map(e => e.outerHTML.slice(0, 80));
  const ids = {}; document.querySelectorAll('[id]').forEach(e => ids[e.id] = (ids[e.id] || 0) + 1); const dupIds = Object.keys(ids).filter(k => ids[k] > 1);
  const heads = [...document.querySelectorAll('h1,h2,h3,h4')].map(h => +h.tagName[1]); let skips = 0; for (let i = 1; i < heads.length; i++) if (heads[i] - heads[i - 1] > 1) skips++;
  const landmarks = { main: document.querySelectorAll('main').length, nav: document.querySelectorAll('nav').length, h1: document.querySelectorAll('h1').length, skipLink: !!document.querySelector('a.skip-link,a[href="#main"]') };
  const imgsNoAlt = [...document.querySelectorAll('img')].filter(i => !i.hasAttribute('alt')).length;
  const canvases = [...document.querySelectorAll('canvas')].map(cv => ({ ariaHidden: cv.getAttribute('aria-hidden'), role: cv.getAttribute('role') }));
  const charts = [...document.querySelectorAll('svg[role=img]')].length, srTables = document.querySelectorAll('.sr-only table').length;
  return { textNodesChecked: checked, contrastFails: fails, unnamedControls: unnamed, duplicateIds: dupIds, headingSkips: skips, landmarks, imgsNoAlt, canvases, chartsWithRoleImg: charts, srTables, lang: document.documentElement.lang };
})()`;

async function tabWalk(n = 24) {
  const out = [];
  await evaluate('document.activeElement && document.activeElement.blur(); window.scrollTo(0,0); true');
  for (let i = 0; i < n; i++) {
    await c.send('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Tab', code: 'Tab', windowsVirtualKeyCode: 9 });
    await c.send('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Tab', code: 'Tab', windowsVirtualKeyCode: 9 });
    await sleep(60);
    out.push(await evaluate(`(() => { const e = document.activeElement; if (!e || e === document.body) return null; const cs = getComputedStyle(e); const r = e.getBoundingClientRect();
      const ring = (cs.outlineStyle !== 'none' && parseFloat(cs.outlineWidth) >= 2) || (cs.boxShadow && cs.boxShadow !== 'none');
      return { name: (e.getAttribute('aria-label') || e.textContent || e.tagName).trim().replace(/\\s+/g,' ').slice(0, 40), tag: e.tagName.toLowerCase(), focusVisible: e.matches(':focus-visible'), ring, inView: r.bottom > 0 && r.top < innerHeight }; })()`));
  }
  return out;
}

// ---------- tasks ----------
async function taskShots(report) {
  mkdirSync(join(OUT, 'screenshots'), { recursive: true });
  report.layout = {};
  for (const vp of VIEWPORTS) {
    await viewport(vp);
    for (const p of PAGES) {
      await go(p, 2200);
      await shot(join(OUT, 'screenshots', `${vp.name}-${p}.png`));
      if (vp.name === 'desktop' || vp.name === 'mobile') await shot(join(OUT, 'screenshots', `${vp.name}-${p}-full.png`), true);
      report.layout[`${vp.name}/${p}`] = await evaluate(PROBE_LAYOUT);
    }
  }
  // interaction states worth reviewing as stills
  await viewport(VIEWPORTS[0]); await go('crm');
  await evaluate(`document.querySelector('.search-trigger').click(); true`); await sleep(500);
  await shot(join(OUT, 'screenshots', 'desktop-state-command-palette.png'));
  await evaluate(`document.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true})); true`); await sleep(300);
  await evaluate(`document.querySelector('.tenant').click(); true`); await sleep(500);
  await shot(join(OUT, 'screenshots', 'desktop-state-tenant-popover.png'));
  await go('live-call');
  await evaluate(`[...document.querySelectorAll('button')].find(b => /devis/i.test(b.textContent)).click(); true`); await sleep(600);
  await shot(join(OUT, 'screenshots', 'desktop-state-quote-approval.png'));
  await viewport(VIEWPORTS[3]); await go('executive');
  await evaluate(`document.querySelector('.dock-action').click(); true`); await sleep(700);
  await shot(join(OUT, 'screenshots', 'mobile-state-central-action-sheet.png'));
  // the nine sphere states, as stills
  await viewport({ name: 'sq', width: 1280, height: 900, mobile: false }); await go('voice-studio', 2500);
  const states = await evaluate('SeliaOrb.STATES');
  mkdirSync(join(OUT, 'screenshots', 'sphere-states'), { recursive: true });
  for (const s of states) {
    await evaluate(`document.querySelector('.state-grid [data-state="${s}"]').click(); true`); await sleep(1400);
    const clip = await evaluate(`(() => { const r = document.querySelector('.orb').getBoundingClientRect(); return { x: r.x - 40, y: r.y - 40, width: r.width + 80, height: r.height + 110, scale: 1 }; })()`);
    const r = await c.send('Page.captureScreenshot', { format: 'png', clip });
    writeFileSync(join(OUT, 'screenshots', 'sphere-states', `${String(states.indexOf(s) + 1).padStart(2, '0')}-${s}.png`), Buffer.from(r.data, 'base64'));
  }
}

async function taskA11y(report) {
  report.a11y = {};
  for (const vp of [VIEWPORTS[0], VIEWPORTS[3]]) {
    await viewport(vp);
    for (const p of PAGES) {
      await go(p, 2200);
      const a = await evaluate(PROBE_A11Y);
      if (vp.name === 'desktop') a.keyboard = await tabWalk(p === 'crm' ? 30 : 20);
      report.a11y[`${vp.name}/${p}`] = a;
    }
  }
  // dialogs: focus moves in, Escape closes, focus returns
  await viewport(VIEWPORTS[0]); await go('executive');
  await evaluate(`document.querySelector('.search-trigger').focus(); document.querySelector('.search-trigger').click(); true`); await sleep(400);
  const inPalette = await evaluate(`document.activeElement && document.activeElement.getAttribute('role')`);
  await c.send('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 }); await sleep(400);
  const back = await evaluate(`document.activeElement && document.activeElement.className`);
  await c.send('Input.dispatchKeyEvent', { type: 'rawKeyDown', key: 'k', code: 'KeyK', windowsVirtualKeyCode: 75, modifiers: 2 }); await sleep(400);
  const viaShortcut = await evaluate(`!document.querySelector('.palette').hidden`);
  report.a11y.dialogs = { paletteFocusRole: inPalette, focusReturnedTo: back, ctrlKOpens: viaShortcut };
}

async function taskMedia(report) {
  report.media = {};
  await viewport(VIEWPORTS[0]);
  const probe = `(() => { const tb = document.querySelector('.toolbar'), cs = getComputedStyle(tb); const orb = window.__c08Orb ? window.__c08Orb.stats() : null;
    return { toolbarBackdrop: cs.backdropFilter || cs.webkitBackdropFilter || 'none', toolbarBg: cs.backgroundColor, orbRunning: orb && orb.running, orbDrawn: orb && orb.drawn,
      activeTweens: window.gsap ? gsap.globalTimeline.getChildren(true, true, false).filter(t => t.isActive()).length : null, reducedMotionMatches: matchMedia('(prefers-reduced-motion: reduce)').matches }; })()`;
  const cases = {
    default: [],
    reducedMotion: [{ name: 'prefers-reduced-motion', value: 'reduce' }],
    reducedTransparency: [{ name: 'prefers-reduced-transparency', value: 'reduce' }],
    contrastMore: [{ name: 'prefers-contrast', value: 'more' }],
    forcedColors: [{ name: 'forced-colors', value: 'active' }],
    dark: [{ name: 'prefers-color-scheme', value: 'dark' }],
  };
  mkdirSync(join(OUT, 'screenshots', 'media'), { recursive: true });
  for (const [k, f] of Object.entries(cases)) {
    await media(f);
    await go('voice-studio', 600);
    const early = await evaluate(probe);
    await sleep(2500);
    const late = await evaluate(probe);
    await evaluate(`document.querySelector('.state-grid [data-state="speaking"]').click(); true`); await sleep(1500);
    const afterSpeaking = await evaluate(probe);
    await shot(join(OUT, 'screenshots', 'media', `voice-studio-${k}.png`));
    await go('crm', 1500);
    await shot(join(OUT, 'screenshots', 'media', `crm-${k}.png`));
    const crm = await evaluate(probe);
    report.media[k] = { voiceAt600ms: early, voiceAt3s: late, voiceSpeaking: afterSpeaking, crm };
  }
  await media([]);
}

async function taskPerf(report) {
  report.perf = {};
  await c.send('Performance.enable');
  await viewport(VIEWPORTS[0]);
  for (const p of PAGES) {
    await go(p, 2500);
    const frames = await evaluate(`new Promise(r => { const ts = []; let last = performance.now(); function f(t) { ts.push(t - last); last = t; if (ts.length < 180) requestAnimationFrame(f); else { ts.shift(); ts.sort((a, b) => a - b); r({ n: ts.length, median: +ts[ts.length >> 1].toFixed(2), p95: +ts[Math.floor(ts.length * .95)].toFixed(2), max: +ts[ts.length - 1].toFixed(2) }); } } requestAnimationFrame(f); })`);
    const m = Object.fromEntries((await c.send('Performance.getMetrics')).metrics.map((x) => [x.name, x.value]));
    const nav = await evaluate(`(() => { const n = performance.getEntriesByType('navigation')[0]; const paints = Object.fromEntries(performance.getEntriesByType('paint').map(p => [p.name, +p.startTime.toFixed(1)])); return { domContentLoaded: +n.domContentLoadedEventEnd.toFixed(1), load: +n.loadEventEnd.toFixed(1), transferKB: +(performance.getEntriesByType('resource').reduce((s, r) => s + (r.transferSize || r.encodedBodySize || 0), 0) / 1024).toFixed(1), ...paints, blurLayers: [...document.querySelectorAll('*')].filter(e => { const cs = getComputedStyle(e); return (cs.backdropFilter && cs.backdropFilter !== 'none'); }).length }; })()`);
    const orb = await evaluate(`window.__c08Orb ? (() => { const o = window.__c08Orb, out = {}; o.STATES.forEach(s => { o.set(s); o.benchmark(8); out[s] = o.benchmark(60).msPerFrame; }); o.set('idle'); return { canvas: o.stats().canvas, webgl: o.stats().webgl, msPerFrameByState: out }; })() : null`);
    report.perf[p] = { rafFrames: frames, jsHeapUsedMB: +(m.JSHeapUsedSize / 1048576).toFixed(2), nodes: m.Nodes, layoutCount: m.LayoutCount, recalcStyleCount: m.RecalcStyleCount, nav, sphere: orb };
  }
  // idle cost: rendering must slow when calm, stop when offscreen (hub lab sphere scrolls out of view; the studio stage is sticky by design)
  await go('voice-studio', 2500);
  const active = await evaluate(`new Promise(r => { const o = window.__c08Orb; o.set('speaking'); setTimeout(() => { const d0 = o.stats().drawn; setTimeout(() => r({ speakingFps: +((o.stats().drawn - d0) / 2).toFixed(1) }), 2000); }, 500); })`);
  await go('index', 1500);
  const idle = await evaluate(`new Promise(r => { const o = window.__c08Orb; document.getElementById('sphere-lab').scrollIntoView({ block: 'center' }); o.set('idle'); setTimeout(() => { const d0 = o.stats().drawn; setTimeout(() => { const d1 = o.stats().drawn; window.scrollTo(0, 0); setTimeout(() => { const d2 = o.stats().drawn; setTimeout(() => { const d3 = o.stats().drawn; r({ idleFps: +((d1 - d0) / 3).toFixed(1), offscreenFramesIn2s: d3 - d2, runningOffscreen: o.stats().running }); }, 2000); }, 600); }, 3000); }, 800); })`);
  report.perf.sphereScheduling = { ...idle, ...active };
  // leak check: navigate 12 times across sphere pages, compare heap after GC
  await c.send('HeapProfiler.enable');
  const heap = async () => { await c.send('HeapProfiler.collectGarbage'); return +(Object.fromEntries((await c.send('Performance.getMetrics')).metrics.map((x) => [x.name, x.value])).JSHeapUsedSize / 1048576).toFixed(2); };
  await go('voice-studio', 1500); const h0 = await heap();
  for (let i = 0; i < 12; i++) await go(i % 2 ? 'voice-studio' : 'live-call', 900);
  await go('voice-studio', 1500); const h1 = await heap();
  const ctx = await evaluate(`(() => { const cs = [...document.querySelectorAll('canvas')]; return cs.map(cv => { const g = cv.getContext('webgl'); return g ? !g.isContextLost() : 'n/a'; }); })()`);
  report.perf.navigationLeakCheck = { heapMBStart: h0, heapMBAfter12Navigations: h1, liveContextsOnPage: ctx };
  // teardown: destroy() releases GL and stops RAF
  report.perf.destroy = await evaluate(`(() => { const o = window.__c08Orb; o.destroy(); return { running: o.isRunning() }; })()`);
}

async function record(name, vp, steps, seconds) {
  await viewport(vp);
  const frames = [];
  c.on('Page.screencastFrame', async (p) => { frames.push({ data: p.data, t: p.metadata.timestamp }); c.send('Page.screencastFrameAck', { sessionId: p.sessionId }).catch(() => {}); });
  await steps.before();
  await c.send('Page.startScreencast', { format: 'jpeg', quality: 82, maxWidth: vp.width, maxHeight: vp.height, everyNthFrame: 1 });
  const t0 = Date.now(); await steps.run(); const left = seconds * 1000 - (Date.now() - t0); if (left > 0) await sleep(left);
  await c.send('Page.stopScreencast'); c.off('Page.screencastFrame');
  // encode with Chrome's own MediaRecorder on a blank page (no external encoder)
  await c.send('Page.navigate', { url: 'about:blank' }); await sleep(300);
  await evaluate(`window.__f = []; true`);
  for (let i = 0; i < frames.length; i += 8) await evaluate(`window.__f.push(...${JSON.stringify(frames.slice(i, i + 8))}); true`);
  const b64 = await evaluate(`new Promise(async (res) => {
    const f = window.__f; const imgs = await Promise.all(f.map(x => new Promise(r => { const i = new Image(); i.onload = () => r(i); i.src = 'data:image/jpeg;base64,' + x.data; })));
    const cv = document.createElement('canvas'); cv.width = imgs[0].naturalWidth; cv.height = imgs[0].naturalHeight; const g = cv.getContext('2d');
    const st = cv.captureStream(30); const rec = new MediaRecorder(st, { mimeType: 'video/webm;codecs=vp9', videoBitsPerSecond: 4e6 }); const chunks = [];
    rec.ondataavailable = e => chunks.push(e.data); rec.onstop = () => { const fr = new FileReader(); fr.onload = () => res(fr.result.split(',')[1]); fr.readAsDataURL(new Blob(chunks, { type: 'video/webm' })); };
    rec.start(); const start = performance.now(), base = f[0].t;
    for (let i = 0; i < imgs.length; i++) { const due = (f[i].t - base) * 1000; const wait = due - (performance.now() - start); if (wait > 0) await new Promise(r => setTimeout(r, wait)); g.drawImage(imgs[i], 0, 0); }
    await new Promise(r => setTimeout(r, 400)); rec.stop(); })`);
  mkdirSync(join(OUT, 'recordings'), { recursive: true });
  writeFileSync(join(OUT, 'recordings', name + '.webm'), Buffer.from(b64, 'base64'));
  return { frames: frames.length, seconds: frames.length ? +(frames[frames.length - 1].t - frames[0].t).toFixed(1) : 0, viewport: `${vp.width}x${vp.height}` };
}

async function taskRecord(report) {
  report.recordings = {};
  const D = VIEWPORTS[0], M = VIEWPORTS[3];
  const click = (sel) => evaluate(`(() => { const e = document.querySelector(${JSON.stringify(sel)}); e && e.click(); return !!e; })()`);
  report.recordings['01-page-transitions'] = await record('01-page-transitions', D, {
    before: () => go('executive', 1500),
    run: async () => { for (const id of ['voice', 'call', 'crm', 'intel', 'executive']) { await sleep(1500); await click(`.rail [data-nav="${id}"]`); await sleep(1700); } },
  }, 16);
  report.recordings['02-glass-interactions'] = await record('02-glass-interactions', D, {
    before: () => go('crm', 1500),
    run: async () => {
      await sleep(800); await click('.tenant'); await sleep(1400); await evaluate(`document.body.click(); true`); await sleep(500);
      await click('.icon-btn[aria-controls="notifPop"]'); await sleep(1400); await evaluate(`document.body.click(); true`); await sleep(500);
      await click('.search-trigger'); await sleep(700);
      for (const ch of 'devis') { await c.send('Input.insertText', { text: ch }); await sleep(140); }
      await sleep(900); await c.send('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 }); await sleep(600);
      for (let y = 0; y <= 900; y += 60) { await evaluate(`window.scrollTo(0, ${y}); true`); await sleep(50); } await sleep(800);
      for (let y = 900; y >= 0; y -= 90) { await evaluate(`window.scrollTo(0, ${y}); true`); await sleep(50); }
    },
  }, 14);
  report.recordings['03-mobile-navigation'] = await record('03-mobile-navigation', M, {
    before: () => go('executive', 1500),
    run: async () => {
      await sleep(900); await click('.dock-action'); await sleep(1500);
      await c.send('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 }); await sleep(900);
      await click('[data-dock-tab="Clients"]'); await sleep(2200);
      for (let y = 0; y <= 700; y += 50) { await evaluate(`window.scrollTo(0, ${y}); true`); await sleep(45); } await sleep(700);
      await click('[data-dock-tab="Analyses"]'); await sleep(2200);
      await click('[data-dock-tab="Accueil"]'); await sleep(1800);
    },
  }, 14);
  report.recordings['04-sphere-states'] = await record('04-sphere-states', { width: 1280, height: 800, mobile: false }, {
    before: async () => { await go('voice-studio', 2000); await evaluate(`document.querySelector('.state-grid').scrollIntoView({block:'center'}); true`); await sleep(300); await evaluate(`window.scrollTo(0, 0); true`); },
    run: async () => { for (const s of await evaluate('SeliaOrb.STATES')) { await click(`.state-grid [data-state="${s}"]`); await sleep(1700); } await click('.state-grid [data-state="idle"]'); },
  }, 17);
  report.recordings['05-voice-workspace'] = await record('05-voice-workspace', D, {
    before: () => go('voice-studio', 2000),
    run: async () => { await sleep(600); await click('.control-dock .is-primary'); await sleep(10500); await click('.seg [data-value="manager"]'); await sleep(1800); await click('.seg [data-value="customer"]'); await sleep(1200); },
  }, 16);
}

// ---------- main ----------
const { proc, prof, ws } = await launch();
c = client(ws); await c.ready;
await c.send('Page.enable'); await c.send('Runtime.enable'); await c.send('Log.enable');
c.on('Runtime.consoleAPICalled', (p) => { if (p.type === 'error' || p.type === 'warning') consoleLog.push({ type: p.type, text: p.args.map((a) => a.value ?? a.description ?? '').join(' ').slice(0, 200) }); });
c.on('Runtime.exceptionThrown', (p) => consoleLog.push({ type: 'exception', text: (p.exceptionDetails.exception?.description || p.exceptionDetails.text).slice(0, 200) }));
c.on('Log.entryAdded', (p) => { if (p.entry.level === 'error' || /Content Security Policy/.test(p.entry.text)) consoleLog.push({ type: 'log-' + p.entry.level, text: p.entry.text.slice(0, 200), url: p.entry.url }); });
const report = { base: BASE, generatedAt: new Date().toISOString(), browser: (await c.send('Browser.getVersion').catch(() => ({}))).product || 'unknown', gpu: null };
await go('index', 1500);
report.gpu = await evaluate(`(() => { const g = document.createElement('canvas').getContext('webgl'); if (!g) return 'no webgl'; const x = g.getExtension('WEBGL_debug_renderer_info'); return x ? g.getParameter(x.UNMASKED_RENDERER_WEBGL) : g.getParameter(g.RENDERER); })()`);
try {
  if (MODE === 'all' || MODE === 'shots') await taskShots(report);
  if (MODE === 'all' || MODE === 'a11y') await taskA11y(report);
  if (MODE === 'all' || MODE === 'media') await taskMedia(report);
  if (MODE === 'all' || MODE === 'perf') await taskPerf(report);
  if (MODE === 'all' || MODE === 'record') await taskRecord(report);
} finally {
  report.console = consoleLog;
  mkdirSync(OUT, { recursive: true });
  writeFileSync(join(OUT, `c08-${MODE}-report.json`), JSON.stringify(report, null, 2));
  c.close(); proc.kill(); await sleep(500); try { rmSync(prof, { recursive: true, force: true }); } catch { /* locked */ }
}
console.log(JSON.stringify({ mode: MODE, console: consoleLog.length, gpu: report.gpu, browser: report.browser }));
