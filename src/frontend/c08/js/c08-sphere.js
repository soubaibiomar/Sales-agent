/* Selia C08/C09 — organic AI sphere (WebGL 1, no dependencies).
   A deformed analytic sphere with controlled refraction of a Carbon/Lime light field, fresnel rim, specular
   highlights, interior caustic bands and an audio level input. Nine states. Rendering is demand-driven:
   it throttles to ~15 fps when settled, stops when hidden or off-screen, and renders single frames under
   reduced motion. destroy() releases the GL context, the audio graph and every listener.

   Audio input is explicit: setLevel() from real events, a clearly labelled SIMULATED level source for design
   review, or the local microphone (AnalyserNode, nothing leaves the browser). */
(function () {
  'use strict';

  var STATES = ['idle', 'listening', 'transcribing', 'thinking', 'executing', 'speaking', 'interrupted', 'handoff', 'error'];
  var LABELS = {
    idle: 'Prêt', listening: 'En écoute', transcribing: 'Transcription', thinking: 'Réflexion',
    executing: 'Exécution d’un outil', speaking: 'Réponse vocale', interrupted: 'Interrompu',
    handoff: 'Transfert vers un conseiller', error: 'Erreur'
  };
  var LIME = [0.77, 0.96, 0.21], SOFT = [0.87, 1.0, 0.6], OFF = [0.96, 0.965, 0.95], GRAPH = [0.16, 0.16, 0.16], ERR = [0.86, 0.35, 0.3];
  // per-state targets (uniforms); speed scales time progression
  var P = {
    idle:         { amp: .035, freq: 1.4, speed: .25, glow: .28, bands: 0,   bandFreq: 3, scan: 0, ripple: 0, split: 0, error: 0, scale: 1.0,  rimAmt: .55, core: [0.10, 0.11, 0.08], rim: SOFT, glowCol: LIME },
    listening:    { amp: .05,  freq: 2.0, speed: .6,  glow: .45, bands: 0,   bandFreq: 3, scan: 0, ripple: 0, split: 0, error: 0, scale: 1.02, rimAmt: .9,  core: [0.12, 0.14, 0.07], rim: LIME, glowCol: LIME },
    transcribing: { amp: .04,  freq: 3.2, speed: .9,  glow: .38, bands: 0,   bandFreq: 3, scan: 1, ripple: 0, split: 0, error: 0, scale: 1.0,  rimAmt: .75, core: [0.13, 0.14, 0.10], rim: SOFT, glowCol: SOFT },
    thinking:     { amp: .07,  freq: 1.8, speed: 1.4, glow: .35, bands: 1,   bandFreq: 4, scan: 0, ripple: 0, split: 0, error: 0, scale: .98,  rimAmt: .7,  core: [0.06, 0.06, 0.05], rim: LIME, glowCol: LIME },
    executing:    { amp: .05,  freq: 2.6, speed: 1.8, glow: .42, bands: .85, bandFreq: 9, scan: 0, ripple: 0, split: 0, error: 0, scale: 1.0,  rimAmt: 1.0, core: [0.08, 0.09, 0.05], rim: LIME, glowCol: SOFT },
    speaking:     { amp: .06,  freq: 2.2, speed: .9,  glow: .6,  bands: .2,  bandFreq: 3, scan: 0, ripple: 1, split: 0, error: 0, scale: 1.04, rimAmt: 1.0, core: [0.16, 0.20, 0.06], rim: LIME, glowCol: LIME },
    interrupted:  { amp: .02,  freq: 5.0, speed: .2,  glow: .12, bands: 0,   bandFreq: 3, scan: 0, ripple: 0, split: 0, error: 0, scale: .9,   rimAmt: .5,  core: GRAPH,              rim: OFF,  glowCol: OFF },
    handoff:      { amp: .04,  freq: 1.6, speed: .5,  glow: .3,  bands: 0,   bandFreq: 3, scan: 0, ripple: 0, split: 1, error: 0, scale: .94,  rimAmt: .8,  core: [0.11, 0.12, 0.09], rim: SOFT, glowCol: SOFT },
    error:        { amp: .015, freq: 1.2, speed: .15, glow: .14, bands: 0,   bandFreq: 3, scan: 0, ripple: 0, split: 0, error: 1, scale: .96,  rimAmt: .6,  core: [0.09, 0.06, 0.06], rim: ERR,  glowCol: ERR }
  };

  var VERT = 'attribute vec2 a;void main(){gl_Position=vec4(a,0.,1.);}';
  var FRAG = [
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

  function compile(gl, type, src) {
    var s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s);
    if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) { var log = gl.getShaderInfoLog(s); gl.deleteShader(s); throw new Error(log); }
    return s;
  }

  function create(canvas, opts) {
    opts = opts || {};
    var reduce = window.matchMedia('(prefers-reduced-motion: reduce)');
    var gl = null;
    try { gl = canvas.getContext('webgl', { alpha: true, premultipliedAlpha: true, antialias: false, powerPreference: 'low-power' }); } catch (e) { gl = null; }
    var host = canvas.parentNode;
    var state = 'idle', level = 0, levelTarget = 0, levelSource = 'none';
    var cur = clone(P.idle), tgt = P.idle;
    var time = 0, last = 0, raf = 0, running = false, visible = true, onscreen = true, lastDraw = 0, destroyed = false;
    var frames = [], drawn = 0, sim = null, audio = null;
    var listeners = [];
    function on(t, ev, fn, o) { t.addEventListener(ev, fn, o); listeners.push([t, ev, fn, o]); }

    if (!gl) {
      host.classList.add('sphere--fallback');
      host.setAttribute('data-state', state);
      return api();
    }
    var prog = gl.createProgram();
    var vs = compile(gl, gl.VERTEX_SHADER, VERT), fs;
    try { fs = compile(gl, gl.FRAGMENT_SHADER, FRAG); } catch (e) { host.classList.add('sphere--fallback'); if (window.console) console.warn('Sphere shader failed', e.message); gl = null; return api(); }
    gl.attachShader(prog, vs); gl.attachShader(prog, fs); gl.linkProgram(prog); gl.useProgram(prog);
    var buf = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, buf);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, -1, 1, 1, -1, 1, 1]), gl.STATIC_DRAW);
    var loc = gl.getAttribLocation(prog, 'a'); gl.enableVertexAttribArray(loc); gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);
    var U = {};
    ['uRes', 'uTime', 'uAmp', 'uFreq', 'uLevel', 'uGlow', 'uBands', 'uBandFreq', 'uScan', 'uRipple', 'uSplit', 'uError', 'uScale', 'uRimAmt', 'uCore', 'uRim', 'uGlowCol'].forEach(function (n) { U[n] = gl.getUniformLocation(prog, n); });
    gl.clearColor(0, 0, 0, 0);

    function resize() {
      var dpr = Math.min(window.devicePixelRatio || 1, opts.maxDpr || 1.5);
      var w = Math.max(1, Math.round(canvas.clientWidth * dpr)), hgt = Math.max(1, Math.round(canvas.clientHeight * dpr));
      if (canvas.width !== w || canvas.height !== hgt) { canvas.width = w; canvas.height = hgt; gl.viewport(0, 0, w, hgt); }
      kick();
    }
    var ro = window.ResizeObserver ? new ResizeObserver(resize) : null;
    if (ro) ro.observe(canvas); else on(window, 'resize', resize);
    var io = window.IntersectionObserver ? new IntersectionObserver(function (es) { onscreen = es[0].isIntersecting; if (onscreen) kick(); }) : null;
    if (io) io.observe(canvas);
    on(document, 'visibilitychange', function () { visible = !document.hidden; if (visible) kick(); });
    on(canvas, 'webglcontextlost', function (e) { e.preventDefault(); stop(); host.classList.add('sphere--fallback'); });
    if (reduce.addEventListener) on(reduce, 'change', kick);

    function draw() {
      gl.clear(gl.COLOR_BUFFER_BIT);
      gl.uniform2f(U.uRes, canvas.width, canvas.height);
      gl.uniform1f(U.uTime, time);
      gl.uniform1f(U.uLevel, level);
      ['amp', 'freq', 'glow', 'bands', 'bandFreq', 'scan', 'ripple', 'split', 'error', 'scale', 'rimAmt'].forEach(function (k) { gl.uniform1f(U['u' + k.charAt(0).toUpperCase() + k.slice(1)], cur[k]); });
      gl.uniform3fv(U.uCore, cur.core); gl.uniform3fv(U.uRim, cur.rim); gl.uniform3fv(U.uGlowCol, cur.glowCol);
      gl.drawArrays(gl.TRIANGLES, 0, 6);
      drawn++;
    }

    function settled() {
      var d = 0;
      Object.keys(tgt).forEach(function (k) {
        if (Array.isArray(tgt[k])) for (var i = 0; i < 3; i++) d = Math.max(d, Math.abs(cur[k][i] - tgt[k][i]));
        else d = Math.max(d, Math.abs(cur[k] - tgt[k]));
      });
      return d < 0.002 && Math.abs(level - levelTarget) < 0.002;
    }

    function step(now) {
      raf = 0;
      if (destroyed || !gl) return;
      if (!visible || !onscreen) { running = false; return; }
      var dt = last ? Math.min(0.05, (now - last) / 1000) : 0.016;
      last = now;
      if (reduce.matches) { // static frame per change: jump to target, freeze time
        copy(cur, tgt); level = levelTarget; draw(); running = false; return;
      }
      var a = 1 - Math.exp(-dt * 6);
      Object.keys(tgt).forEach(function (k) {
        if (Array.isArray(tgt[k])) for (var i = 0; i < 3; i++) cur[k][i] += (tgt[k][i] - cur[k][i]) * a;
        else cur[k] += (tgt[k] - cur[k]) * a;
      });
      if (sim) levelTarget = sim(now);
      if (audio) levelTarget = audio.read();
      level += (levelTarget - level) * (1 - Math.exp(-dt * 18));
      time += dt * cur.speed;
      // throttle when settled and calm: ~15 fps (idle, interrupted, error, handoff at rest)
      var calm = settled() && level < 0.02 && (state === 'idle' || state === 'interrupted' || state === 'error' || state === 'handoff');
      // active states are capped at ~60 fps (no benefit drawing a soft organic form at 120/144 Hz)
      if (now - lastDraw > (calm ? 66 : 15.5)) {
        if (lastDraw) { frames.push(now - lastDraw); if (frames.length > 240) frames.shift(); }
        lastDraw = now; draw();
      }
      raf = requestAnimationFrame(step);
    }
    function kick() { if (destroyed || !gl) return; if (!raf) { running = true; last = 0; raf = requestAnimationFrame(step); } }
    function stop() { if (raf) cancelAnimationFrame(raf); raf = 0; running = false; }
    resize();

    function clone(o) { var c = {}; Object.keys(o).forEach(function (k) { c[k] = Array.isArray(o[k]) ? o[k].slice() : o[k]; }); return c; }
    function copy(dst, src) { Object.keys(src).forEach(function (k) { dst[k] = Array.isArray(src[k]) ? src[k].slice() : src[k]; }); }

    function api() {
      return {
        STATES: STATES, LABELS: LABELS,
        get state() { return state; },
        get levelSource() { return levelSource; },
        set: function (next) {
          if (STATES.indexOf(next) === -1) throw new Error('Unknown sphere state: ' + next);
          state = next; tgt = P[next]; host.setAttribute('data-state', next);
          if (opts.onState) opts.onState(next, LABELS[next]);
          kick();
        },
        setLevel: function (v) { levelTarget = Math.max(0, Math.min(1, +v || 0)); kick(); },
        /* Design-review only: a synthetic speech envelope, labelled SIMULATED in every UI that enables it. */
        useSimulatedLevel: function (onOff) {
          this.stopMicrophone();
          sim = onOff ? function (t) { var s = t / 1000; var syl = Math.max(0, Math.sin(s * 9.3) * Math.sin(s * 2.1 + 1.3)); return Math.min(1, syl * (0.55 + 0.45 * Math.sin(s * .7) * Math.sin(s * .7))); } : null;
          if (!onOff) levelTarget = 0;
          levelSource = onOff ? 'simulated' : 'none'; kick();
        },
        /* Real audio-reactive input from the local microphone (RMS of an AnalyserNode). */
        useMicrophone: function () {
          var self = this;
          sim = null;
          if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) return Promise.reject(new Error('unsupported'));
          return navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } }).then(function (stream) {
            var Ctx = window.AudioContext || window.webkitAudioContext; var ctx = new Ctx();
            var src = ctx.createMediaStreamSource(stream); var an = ctx.createAnalyser(); an.fftSize = 1024; src.connect(an);
            var data = new Float32Array(an.fftSize);
            audio = { stream: stream, ctx: ctx, read: function () { an.getFloatTimeDomainData(data); var s = 0; for (var i = 0; i < data.length; i++) s += data[i] * data[i]; return Math.min(1, Math.sqrt(s / data.length) * 6); } };
            levelSource = 'microphone'; kick();
            return self;
          });
        },
        stopMicrophone: function () {
          if (audio) { audio.stream.getTracks().forEach(function (t) { t.stop(); }); if (audio.ctx.close) audio.ctx.close(); audio = null; levelTarget = 0; levelSource = 'none'; kick(); }
        },
        /* Frame-time statistics of drawn frames (ms between consecutive draws). */
        stats: function () {
          var f = frames.slice().sort(function (a, b) { return a - b; });
          var avg = f.length ? f.reduce(function (a, b) { return a + b; }, 0) / f.length : 0;
          return { webgl: !!gl, drawn: drawn, samples: f.length, avgMs: +avg.toFixed(2), p95Ms: f.length ? +f[Math.floor(f.length * .95)].toFixed(2) : 0, running: running, canvas: [canvas.width, canvas.height] };
        },
        /* Synchronous draw-cost benchmark (forces GPU completion with a 1px readPixels per frame).
           Independent of requestAnimationFrame throttling; restores time afterwards. */
        benchmark: function (n) {
          if (!gl) return null;
          n = n || 60; var px = new Uint8Array(4), t0 = performance.now(), saved = time;
          for (var i = 0; i < n; i++) { time += 0.016 * cur.speed; draw(); gl.readPixels(0, 0, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, px); }
          var ms = (performance.now() - t0) / n; time = saved; kick();
          return { frames: n, msPerFrame: +ms.toFixed(3), canvas: [canvas.width, canvas.height], state: state };
        },
        isRunning: function () { return running; },
        destroy: function () {
          destroyed = true; stop(); this.stopMicrophone(); sim = null;
          if (ro) ro.disconnect(); if (io) io.disconnect();
          listeners.forEach(function (l) { l[0].removeEventListener(l[1], l[2], l[3]); }); listeners = [];
          if (gl) { var ext = gl.getExtension('WEBGL_lose_context'); gl.deleteBuffer(buf); gl.deleteProgram(prog); if (ext) ext.loseContext(); gl = null; }
        }
      };
    }
    var instance = api();
    host.setAttribute('data-state', state);
    window.addEventListener('pagehide', function () { instance.destroy(); }, { once: true });
    return instance;
  }

  window.SeliaOrb = { create: create, STATES: STATES, LABELS: LABELS };
})();
