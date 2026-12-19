/**
 * SELIA — organic AI sphere renderer (production port of the approved /app/c08/ sphere, 8cc8577).
 *
 * Pure presentation: it draws whatever state js/ai_sphere.js was told by real events and NEVER changes state
 * by itself. There is no simulated level source in production: the only audio input is setLevelSource(fn), fed
 * by the page from a real AnalyserNode on the granted microphone stream.
 *
 * Rendering budget:
 *  - WebGL2 context first, WebGL1 second (same GLSL ES 1.00 shader), Canvas 2D fallback last;
 *  - demand-driven: active states (listening, transcribing, thinking, executing, speaking) run at <= 60 fps;
 *    calm states (offline, connecting, idle, interrupted, handoff, error) ease to their target and then STOP
 *    the loop (one static frame, zero GPU work while idle);
 *  - paused while the tab is hidden or the canvas is off-screen; one frame per change under reduced motion;
 *  - destroy() (also on pagehide) cancels the frame, disconnects observers and releases the GL context.
 */
(function (root) {
  'use strict';

  const LIME = [0.77, 0.96, 0.21], SOFT = [0.87, 1.0, 0.6], OFF = [0.96, 0.965, 0.95], GRAPH = [0.16, 0.16, 0.16], ERR = [0.86, 0.35, 0.3], ASH = [0.55, 0.56, 0.53];
  const P = {
    offline:      { amp: .02,  freq: 1.2, speed: .1,  glow: .08, bands: 0,   bandFreq: 3, scan: 0,  ripple: 0, split: 0, error: 0, scale: .94,  rimAmt: .35, core: [0.07, 0.07, 0.07], rim: ASH,  glowCol: ASH },
    connecting:   { amp: .03,  freq: 1.6, speed: .5,  glow: .2,  bands: .4,  bandFreq: 2, scan: 0,  ripple: 0, split: 0, error: 0, scale: .97,  rimAmt: .5,  core: [0.08, 0.09, 0.07], rim: SOFT, glowCol: SOFT },
    idle:         { amp: .035, freq: 1.4, speed: .25, glow: .28, bands: 0,   bandFreq: 3, scan: 0,  ripple: 0, split: 0, error: 0, scale: 1.0,  rimAmt: .55, core: [0.10, 0.11, 0.08], rim: SOFT, glowCol: LIME },
    listening:    { amp: .05,  freq: 2.0, speed: .6,  glow: .45, bands: 0,   bandFreq: 3, scan: 0,  ripple: 0, split: 0, error: 0, scale: 1.02, rimAmt: .9,  core: [0.12, 0.14, 0.07], rim: LIME, glowCol: LIME },
    transcribing: { amp: .04,  freq: 3.2, speed: .9,  glow: .38, bands: 0,   bandFreq: 3, scan: 1,  ripple: 0, split: 0, error: 0, scale: 1.0,  rimAmt: .75, core: [0.13, 0.14, 0.10], rim: SOFT, glowCol: SOFT },
    thinking:     { amp: .07,  freq: 1.8, speed: 1.4, glow: .35, bands: 1,   bandFreq: 4, scan: 0,  ripple: 0, split: 0, error: 0, scale: .98,  rimAmt: .7,  core: [0.06, 0.06, 0.05], rim: LIME, glowCol: LIME },
    executing:    { amp: .05,  freq: 2.6, speed: 1.8, glow: .42, bands: .85, bandFreq: 9, scan: 0,  ripple: 0, split: 0, error: 0, scale: 1.0,  rimAmt: 1.0, core: [0.08, 0.09, 0.05], rim: LIME, glowCol: SOFT },
    speaking:     { amp: .06,  freq: 2.2, speed: .9,  glow: .6,  bands: .2,  bandFreq: 3, scan: 0,  ripple: 1, split: 0, error: 0, scale: 1.04, rimAmt: 1.0, core: [0.16, 0.20, 0.06], rim: LIME, glowCol: LIME },
    interrupted:  { amp: .02,  freq: 5.0, speed: .2,  glow: .12, bands: 0,   bandFreq: 3, scan: 0,  ripple: 0, split: 0, error: 0, scale: .9,   rimAmt: .5,  core: GRAPH,              rim: OFF,  glowCol: OFF },
    handoff:      { amp: .04,  freq: 1.6, speed: .5,  glow: .3,  bands: 0,   bandFreq: 3, scan: 0,  ripple: 0, split: 1, error: 0, scale: .94,  rimAmt: .8,  core: [0.11, 0.12, 0.09], rim: SOFT, glowCol: SOFT },
    error:        { amp: .015, freq: 1.2, speed: .15, glow: .14, bands: 0,   bandFreq: 3, scan: 0,  ripple: 0, split: 0, error: 1, scale: .96,  rimAmt: .6,  core: [0.09, 0.06, 0.06], rim: ERR,  glowCol: ERR }
  };
  const ACTIVE = ['listening', 'transcribing', 'thinking', 'executing', 'speaking'];
  const KEYS = ['amp', 'freq', 'glow', 'bands', 'bandFreq', 'scan', 'ripple', 'split', 'error', 'scale', 'rimAmt'];

  const VERT = 'attribute vec2 a;void main(){gl_Position=vec4(a,0.,1.);}';
  const FRAG = [
    'precision highp float;',
    'uniform vec2 uRes;uniform float uTime,uAmp,uFreq,uLevel,uGlow,uBands,uBandFreq,uScan,uRipple,uSplit,uError,uScale,uRimAmt;',
    'uniform vec3 uCore,uRim,uGlowCol;',
    'float hash(vec3 p){p=fract(p*.3183099+.1);p*=17.;return fract(p.x*p.y*p.z*(p.x+p.y+p.z));}',
    'float noise(vec3 x){vec3 i=floor(x);vec3 f=fract(x);f=f*f*(3.-2.*f);',
    ' return mix(mix(mix(hash(i),hash(i+vec3(1,0,0)),f.x),mix(hash(i+vec3(0,1,0)),hash(i+vec3(1,1,0)),f.x),f.y),',
    '  mix(mix(hash(i+vec3(0,0,1)),hash(i+vec3(1,0,1)),f.x),mix(hash(i+vec3(0,1,1)),hash(i+vec3(1,1,1)),f.x),f.y),f.z);}',
    'float fbm(vec3 p){float a=.5,s=0.;for(int i=0;i<3;i++){s+=a*noise(p);p*=2.03;a*=.5;}return s;}',
    'vec3 env(vec2 q){vec3 c=vec3(.045);',
    ' vec2 a=q-vec2(-.35,.45);vec2 b=q-vec2(.42,-.32);vec2 d=q-vec2(.05,-.75);',
    ' c+=vec3(.77,.96,.21)*.55*exp(-6.*dot(a,a));c+=vec3(.87,1.,.6)*.32*exp(-9.*dot(b,b));c+=vec3(.96)*.12*exp(-14.*dot(d,d));return c;}',
    'float radiusAt(vec2 p,float t){vec2 dir=normalize(p+1e-5);float n=fbm(vec3(dir*uFreq,t*.35))-.5;',
    ' float rip=uRipple*.035*sin(atan(p.y,p.x)*6.-t*4.)*(.35+uLevel);',
    ' return .58*uScale*(1.+uAmp*2.*n+uLevel*.07)+rip;}',
    'void main(){',
    ' vec2 p=(gl_FragCoord.xy-.5*uRes)/min(uRes.x,uRes.y)*2.;float t=uTime;',
    ' vec2 p1=p+vec2(uSplit*.16,0.);vec2 p2=p-vec2(uSplit*.56,-uSplit*.14);',
    ' float r=radiusAt(p1,t);float sd=length(p1)-r;',
    ' float sd2=length(p2)-.2*uSplit;float k=.14;float hh=clamp(.5+.5*(sd2-sd)/k,0.,1.);',
    ' float sdm=uSplit<.001?sd:mix(sd2,sd,hh)-k*hh*(1.-hh);',
    ' float aa=3./min(uRes.x,uRes.y);float inside=1.-smoothstep(-aa,aa,sdm);',
    ' vec2 q=p1/max(r,.001);float z=sqrt(max(0.,1.-min(dot(q,q),1.)));',
    ' vec3 n=normalize(vec3(q*.9,z+.05));',
    ' float e=.02;float n0=fbm(vec3(p1*2.5,t*.5));float nxa=fbm(vec3((p1+vec2(e,0.))*2.5,t*.5));float nya=fbm(vec3((p1+vec2(0.,e))*2.5,t*.5));',
    ' n=normalize(n+vec3(nxa-n0,nya-n0,0.)*uAmp*9.);',
    ' vec3 refr=env(p1*.6-n.xy*.45);',
    ' float fres=pow(1.-clamp(n.z,0.,1.),2.6);',
    ' vec3 L=normalize(vec3(-.45,.6,.65));float spec=pow(max(dot(reflect(-L,n),vec3(0.,0.,1.)),0.),48.);',
    ' float spec2=pow(max(dot(reflect(-normalize(vec3(.5,-.4,.7)),n),vec3(0.,0.,1.)),0.),18.)*.22;',
    ' vec3 col=mix(refr*.9+uCore*(.35+.3*(1.-z)),uCore,.22);',
    ' float ang=atan(n.y,n.x);float band=sin(ang*uBandFreq+n.z*7.-t*2.2+fbm(n*2.+vec3(0.,0.,t*.4))*4.);',
    ' col+=uRim*uBands*.2*smoothstep(.55,1.,band);',
    ' col+=vec3(.87,1.,.6)*smoothstep(.86,1.,sin(p1.y*28.-t*5.))*uScan*.16*z;',
    ' col+=uRim*fres*uRimAmt;col+=vec3(1.)*(spec*.85+spec2);',
    ' col=mix(col,col*vec3(1.,.5,.45),uError*.6);',
    ' float edge=1.-smoothstep(.70,.98,length(p));',
    ' float glow=exp(-max(sdm,0.)*7.)*uGlow*(1.-inside)*edge;',
    ' gl_FragColor=vec4(col*inside+uGlowCol*glow*.5,clamp(inside+glow*.55,0.,1.));}'
  ].join('\n');

  function clone(o) { const c = {}; Object.keys(o).forEach(k => { c[k] = Array.isArray(o[k]) ? o[k].slice() : o[k]; }); return c; }
  function copy(dst, src) { Object.keys(src).forEach(k => { dst[k] = Array.isArray(src[k]) ? src[k].slice() : src[k]; }); }
  function compile(gl, type, src) {
    const s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s);
    if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) { const log = gl.getShaderInfoLog(s); gl.deleteShader(s); throw new Error(log || 'shader'); }
    return s;
  }

  function create(canvas, opts) {
    opts = opts || {};
    const win = canvas.ownerDocument.defaultView || root;
    const doc = canvas.ownerDocument;
    const reduce = win.matchMedia ? win.matchMedia('(prefers-reduced-motion: reduce)') : { matches: false };
    let state = P[opts.state] ? opts.state : 'idle';
    let cur = clone(P[state]), tgt = P[state];
    let level = 0, levelTarget = 0, levelFn = null;
    let time = 0, last = 0, raf = 0, lastDraw = 0, drawn = 0, destroyed = false, visible = !doc.hidden, onscreen = true;
    const listeners = [];
    const on = (t, ev, fn, o) => { t.addEventListener(ev, fn, o); listeners.push([t, ev, fn, o]); };

    // ---- context: WebGL2 -> WebGL1 -> Canvas 2D
    let gl = null, glVersion = 0, ctx2d = null, prog = null, buf = null;
    const attrs = { alpha: true, premultipliedAlpha: true, antialias: false, powerPreference: 'low-power' };
    try { gl = canvas.getContext('webgl2', attrs); glVersion = gl ? 2 : 0; } catch (e) { gl = null; }
    if (!gl) { try { gl = canvas.getContext('webgl', attrs); glVersion = gl ? 1 : 0; } catch (e) { gl = null; } }
    const U = {};
    if (gl) {
      try {
        prog = gl.createProgram();
        gl.attachShader(prog, compile(gl, gl.VERTEX_SHADER, VERT)); gl.attachShader(prog, compile(gl, gl.FRAGMENT_SHADER, FRAG));
        gl.linkProgram(prog); gl.useProgram(prog);
        buf = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, buf);
        gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, -1, 1, 1, -1, 1, 1]), gl.STATIC_DRAW);
        const loc = gl.getAttribLocation(prog, 'a'); gl.enableVertexAttribArray(loc); gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);
        ['uRes', 'uTime', 'uLevel', 'uCore', 'uRim', 'uGlowCol'].concat(KEYS.map(k => 'u' + k.charAt(0).toUpperCase() + k.slice(1))).forEach(n => { U[n] = gl.getUniformLocation(prog, n); });
        gl.clearColor(0, 0, 0, 0);
      } catch (e) {
        if (win.console) win.console.warn('Selia sphere: WebGL unavailable, Canvas 2D fallback', e && e.message);
        gl = null; glVersion = 0;
      }
    }
    if (!gl) { try { ctx2d = canvas.getContext('2d'); } catch (e) { ctx2d = null; } }
    const host = canvas.parentNode;
    if (host) host.setAttribute('data-renderer', gl ? 'webgl' + glVersion : (ctx2d ? 'canvas2d' : 'none'));

    function resize() {
      const dpr = Math.min(win.devicePixelRatio || 1, opts.maxDpr || 1.5);
      const w = Math.max(1, Math.round(canvas.clientWidth * dpr)), hgt = Math.max(1, Math.round(canvas.clientHeight * dpr));
      if (canvas.width !== w || canvas.height !== hgt) { canvas.width = w; canvas.height = hgt; if (gl) gl.viewport(0, 0, w, hgt); }
      kick();
    }

    function draw() {
      drawn++;
      if (gl) {
        gl.clear(gl.COLOR_BUFFER_BIT);
        gl.uniform2f(U.uRes, canvas.width, canvas.height); gl.uniform1f(U.uTime, time); gl.uniform1f(U.uLevel, level);
        KEYS.forEach(k => gl.uniform1f(U['u' + k.charAt(0).toUpperCase() + k.slice(1)], cur[k]));
        gl.uniform3fv(U.uCore, cur.core); gl.uniform3fv(U.uRim, cur.rim); gl.uniform3fv(U.uGlowCol, cur.glowCol);
        gl.drawArrays(gl.TRIANGLES, 0, 6);
        return;
      }
      if (!ctx2d) return;
      // Canvas 2D fallback: a lit translucent sphere whose rim, glow and size follow the same state targets.
      const W = canvas.width, H = canvas.height, s = Math.min(W, H), cx = W / 2, cy = H / 2;
      const r = s * 0.29 * cur.scale * (1 + level * 0.07 + Math.sin(time * 2.2) * cur.amp * 0.6);
      const rgb = (c, a) => 'rgba(' + Math.round(c[0] * 255) + ',' + Math.round(c[1] * 255) + ',' + Math.round(c[2] * 255) + ',' + a + ')';
      ctx2d.clearRect(0, 0, W, H);
      const glow = ctx2d.createRadialGradient(cx, cy, r * 0.8, cx, cy, r * 1.7);
      glow.addColorStop(0, rgb(cur.glowCol, (0.45 * cur.glow).toFixed(3))); glow.addColorStop(1, rgb(cur.glowCol, 0));
      ctx2d.fillStyle = glow; ctx2d.fillRect(0, 0, W, H);
      const body = ctx2d.createRadialGradient(cx - r * 0.35, cy - r * 0.4, r * 0.05, cx, cy, r);
      body.addColorStop(0, 'rgba(245,246,242,0.95)'); body.addColorStop(0.25, rgb(cur.rim, 0.55)); body.addColorStop(0.7, rgb(cur.core, 1)); body.addColorStop(1, rgb(cur.rim, (0.35 + 0.5 * cur.rimAmt).toFixed(3)));
      ctx2d.beginPath(); ctx2d.arc(cx, cy, r, 0, Math.PI * 2); ctx2d.fillStyle = body; ctx2d.fill();
      if (cur.split > 0.01) { ctx2d.beginPath(); ctx2d.arc(cx + r * 0.95 * cur.split, cy - r * 0.25 * cur.split, r * 0.33 * cur.split, 0, Math.PI * 2); ctx2d.fillStyle = rgb(cur.rim, 0.75); ctx2d.fill(); }
    }

    function settled() {
      let dlt = 0;
      Object.keys(tgt).forEach(k => {
        if (Array.isArray(tgt[k])) for (let i = 0; i < 3; i++) dlt = Math.max(dlt, Math.abs(cur[k][i] - tgt[k][i]));
        else dlt = Math.max(dlt, Math.abs(cur[k] - tgt[k]));
      });
      return dlt < 0.002 && Math.abs(level - levelTarget) < 0.002;
    }

    function step(now) {
      raf = 0;
      if (destroyed || (!gl && !ctx2d) || !visible || !onscreen) return;
      const dt = last ? Math.min(0.05, (now - last) / 1000) : 0.016;
      last = now;
      if (levelFn) { try { levelTarget = Math.max(0, Math.min(1, +levelFn() || 0)); } catch (e) { levelTarget = 0; } }
      if (reduce.matches) { copy(cur, tgt); level = levelTarget; draw(); return; } // static frame per change
      const a = 1 - Math.exp(-dt * 6);
      Object.keys(tgt).forEach(k => {
        if (Array.isArray(tgt[k])) for (let i = 0; i < 3; i++) cur[k][i] += (tgt[k][i] - cur[k][i]) * a;
        else cur[k] += (tgt[k] - cur[k]) * a;
      });
      level += (levelTarget - level) * (1 - Math.exp(-dt * 18));
      time += dt * cur.speed;
      const active = ACTIVE.indexOf(state) !== -1 || levelFn !== null;
      if (now - lastDraw > 15.5) { lastDraw = now; draw(); if (levelFn && opts.onLevel) opts.onLevel(level); }
      // Calm and settled: stop the loop entirely (the last frame stays on the canvas, no GPU work).
      if (!active && settled()) { draw(); return; }
      raf = win.requestAnimationFrame(step);
    }
    function kick() { if (destroyed || (!gl && !ctx2d)) return; if (!raf && visible && onscreen) { last = 0; raf = win.requestAnimationFrame(step); } }
    function stop() { if (raf) win.cancelAnimationFrame(raf); raf = 0; }

    let ro = null, io = null;
    if (gl || ctx2d) {
      ro = win.ResizeObserver ? new win.ResizeObserver(resize) : null;
      if (ro) ro.observe(canvas); else on(win, 'resize', resize);
      io = win.IntersectionObserver ? new win.IntersectionObserver(es => { onscreen = es[es.length - 1].isIntersecting; if (onscreen) kick(); else stop(); }) : null;
      if (io) io.observe(canvas);
      on(doc, 'visibilitychange', () => { visible = !doc.hidden; if (visible) kick(); else stop(); });
      on(canvas, 'webglcontextlost', e => { e.preventDefault(); stop(); if (host) host.setAttribute('data-renderer', 'lost'); });
      if (reduce.addEventListener) on(reduce, 'change', kick);
      resize();
    }

    const api = {
      get state() { return state; },
      set: function (next) {
        if (!P[next]) throw new Error('Unknown sphere state: ' + next);
        state = next; tgt = P[next]; kick();
      },
      /** Real audio level source (e.g. RMS of an AnalyserNode on the granted microphone); null to detach. */
      setLevelSource: function (fn) { levelFn = typeof fn === 'function' ? fn : null; if (!levelFn) { levelTarget = 0; if (opts.onLevel) opts.onLevel(0); } kick(); },
      isRunning: function () { return raf !== 0; },
      stats: function () { return { renderer: gl ? 'webgl' + glVersion : (ctx2d ? 'canvas2d' : 'none'), drawn: drawn, running: raf !== 0, state: state, level: +level.toFixed(3), canvas: [canvas.width, canvas.height], destroyed: destroyed }; },
      destroy: function () {
        if (destroyed) return;
        destroyed = true; stop(); levelFn = null;
        if (ro) ro.disconnect(); if (io) io.disconnect();
        listeners.forEach(l => l[0].removeEventListener(l[1], l[2], l[3])); listeners.length = 0;
        if (gl) { const ext = gl.getExtension('WEBGL_lose_context'); if (buf) gl.deleteBuffer(buf); if (prog) gl.deleteProgram(prog); if (ext) ext.loseContext(); gl = null; }
        ctx2d = null;
      }
    };
    win.addEventListener('pagehide', function () { api.destroy(); }, { once: true });
    return api;
  }

  root.SeliaSphereRenderer = { create: create, STATES: Object.keys(P), ACTIVE: ACTIVE.slice() };
})(typeof window !== 'undefined' ? window : globalThis);
