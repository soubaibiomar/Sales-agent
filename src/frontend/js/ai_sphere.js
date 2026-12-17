/**
 * SELIA — truthful AI sphere (state machine + accessible label).
 *
 * The sphere ONLY reflects state that page code reports from real events. It owns no timers and never
 * advances by itself: if nothing happens, nothing changes. Drawing is delegated to js/sphere_renderer.js
 * (organic WebGL sphere, Canvas 2D fallback); without it, the CSS orb in css/ai_sphere.css is shown.
 *
 * States — two session-lifecycle states, then the nine voice/AI states:
 *   offline, connecting          no session / opening the WebSocket or the request
 *   idle                         session open, nothing in progress (or text-only: microphone unavailable)
 *   listening                    the granted microphone is streaming, or the server reports VAD speech start
 *   transcribing                 an audio turn was closed by server VAD and is being transcribed and answered
 *   thinking                     a text turn / Copilot request is in flight
 *   executing                    a confirmed sensitive Copilot action is being executed by the backend
 *   speaking                     the synthesized reply is actually playing (audio element "playing")
 *   interrupted                  barge-in confirmed by the server, playback stopped
 *   handoff                      human handoff accepted by the backend
 *   error                        socket error/close, server ERROR frame, refused request
 *
 * Accessibility: the orb is decorative (aria-hidden); the state is announced by a polite role="status"
 * label. The GSAP state-change accent is registered through gsap.matchMedia() and does nothing under
 * (prefers-reduced-motion: reduce); the renderer draws one static frame per change in that mode.
 */
(function (root) {
  'use strict';

  const STATES = Object.freeze(['offline', 'connecting', 'idle', 'listening', 'transcribing', 'thinking', 'executing', 'speaking', 'interrupted', 'handoff', 'error']);
  const LABELS = Object.freeze({
    offline: 'Hors ligne',
    connecting: 'Connexion…',
    idle: 'Prêt',
    listening: 'En écoute',
    transcribing: 'Transcription de l’audio…',
    thinking: 'Analyse de la demande…',
    executing: 'Exécution de l’action confirmée…',
    speaking: 'Réponse en cours',
    interrupted: 'Réponse interrompue',
    handoff: 'Transfert vers un conseiller',
    error: 'Connexion perdue'
  });

  /** Pure state machine: no DOM, no timers. */
  function createMachine(initial) {
    let state = STATES.indexOf(initial) >= 0 ? initial : 'offline';
    let reason = '';
    const listeners = [];
    return {
      get state() { return state; },
      get reason() { return reason; },
      label: function () { return reason || LABELS[state]; },
      set: function (next, why) {
        if (STATES.indexOf(next) < 0) throw new Error('Unknown sphere state: ' + next);
        const nextReason = why ? String(why) : '';
        if (next === state && nextReason === reason) return false;
        const prev = state;
        state = next; reason = nextReason;
        listeners.forEach(function (fn) { fn(state, prev, reason); });
        return true;
      },
      onChange: function (fn) { listeners.push(fn); }
    };
  }

  /**
   * Renders a machine into `host`. With js/sphere_renderer.js loaded, the orb is a canvas drawn by the
   * organic renderer; otherwise a CSS orb. opts: { initial, gsap, label (element to use as status label),
   * onLevel(level) (real microphone level per drawn frame), maxDpr }.
   */
  function mount(host, opts) {
    const options = opts || {};
    const machine = createMachine(options.initial || 'offline');
    const doc = host.ownerDocument;
    host.classList.add('ai-sphere');
    host.innerHTML = '';
    const orb = doc.createElement('div');
    orb.className = 'ai-sphere__orb';
    orb.setAttribute('aria-hidden', 'true');
    let renderer = null;
    const R = root.SeliaSphereRenderer;
    if (R && typeof R.create === 'function') {
      const canvas = doc.createElement('canvas');
      orb.appendChild(canvas);
      try { renderer = R.create(canvas, { state: machine.state, onLevel: options.onLevel, maxDpr: options.maxDpr }); } catch (e) { renderer = null; }
      if (!renderer || renderer.stats().renderer === 'none') { orb.removeChild(canvas); renderer = null; }
    }
    if (renderer) orb.classList.add('ai-sphere__orb--canvas');
    else ['halo', 'ring', 'body', 'core'].forEach(function (part) { const el = doc.createElement('span'); el.className = 'ai-sphere__' + part; orb.appendChild(el); });
    let label = options.label || null;
    if (!label) { label = doc.createElement('p'); label.className = 'ai-sphere__label'; }
    label.setAttribute('role', 'status');
    label.setAttribute('aria-live', 'polite');
    host.appendChild(orb);
    if (!options.label) host.appendChild(label);

    // Optional GSAP accent on genuine state changes only, gated by reduced-motion.
    const gsap = options.gsap === undefined ? root.gsap : options.gsap;
    let reduced = true; let mm = null;
    if (gsap && typeof gsap.matchMedia === 'function') {
      mm = gsap.matchMedia();
      mm.add({ full: '(prefers-reduced-motion: no-preference)', reduce: '(prefers-reduced-motion: reduce)' }, function (ctx) {
        reduced = !!ctx.conditions.reduce;
      });
    }

    function render(state, prev) {
      host.setAttribute('data-state', state);
      label.setAttribute('data-state', state);
      label.textContent = machine.label();
      if (renderer) renderer.set(state);
      if (prev && prev !== state && gsap && !reduced && !renderer) {
        gsap.fromTo(orb, { scale: 0.94 }, { scale: 1, duration: 0.35, ease: 'back.out(2)', overwrite: true, clearProps: 'transform' });
      }
    }
    machine.onChange(render);
    render(machine.state, null);

    return {
      machine: machine,
      set: machine.set,
      get state() { return machine.state; },
      /** Feed the renderer from a real audio level function (AnalyserNode RMS); null detaches it. */
      setLevelSource: function (fn) { if (renderer) renderer.setLevelSource(fn); },
      renderer: renderer,
      destroy: function () { if (mm) mm.revert(); if (renderer) renderer.destroy(); }
    };
  }

  root.SeliaSphere = { STATES: STATES, LABELS: LABELS, createMachine: createMachine, mount: mount };
})(typeof window !== 'undefined' ? window : globalThis);
