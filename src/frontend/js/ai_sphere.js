/**
 * SELIA — truthful AI sphere.
 *
 * The sphere ONLY reflects state that page code reports from real events (WebSocket open/close/error,
 * VAD start/stop, reply playback start/end, barge-in, handoff, request in flight). It owns no timers and
 * never advances by itself: if nothing happens, nothing animates beyond the state the page last set.
 *
 * Accessibility: the orb is decorative (aria-hidden); the state is announced by a polite role="status"
 * label. Ambient CSS animation is disabled under prefers-reduced-motion; the GSAP state-change accent is
 * registered through gsap.matchMedia() and does nothing under (prefers-reduced-motion: reduce).
 */
(function (root) {
  'use strict';

  const STATES = Object.freeze(['offline', 'connecting', 'idle', 'listening', 'thinking', 'speaking', 'interrupted', 'handoff', 'error']);
  const LABELS = Object.freeze({
    offline: 'Hors ligne',
    connecting: 'Connexion…',
    idle: 'Prêt',
    listening: 'En écoute',
    thinking: 'Analyse de la demande…',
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

  /** Renders a machine into `host` (an element with class ai-sphere). */
  function mount(host, opts) {
    const options = opts || {};
    const machine = createMachine(options.initial || 'offline');
    const doc = host.ownerDocument;
    host.classList.add('ai-sphere');
    host.innerHTML = '';
    const orb = doc.createElement('div');
    orb.className = 'ai-sphere__orb';
    orb.setAttribute('aria-hidden', 'true');
    ['halo', 'ring', 'body', 'core'].forEach(function (part) {
      const el = doc.createElement('span'); el.className = 'ai-sphere__' + part; orb.appendChild(el);
    });
    const label = doc.createElement('p');
    label.className = 'ai-sphere__label';
    label.setAttribute('role', 'status');
    label.setAttribute('aria-live', 'polite');
    host.appendChild(orb); host.appendChild(label);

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
      label.textContent = machine.label();
      if (prev && prev !== state && gsap && !reduced) {
        gsap.fromTo(orb, { scale: 0.94 }, { scale: 1, duration: 0.35, ease: 'back.out(2)', overwrite: true, clearProps: 'transform' });
      }
    }
    machine.onChange(render);
    render(machine.state, null);

    return {
      machine: machine,
      set: machine.set,
      get state() { return machine.state; },
      destroy: function () { if (mm) mm.revert(); }
    };
  }

  root.SeliaSphere = { STATES: STATES, LABELS: LABELS, createMachine: createMachine, mount: mount };
})(typeof window !== 'undefined' ? window : globalThis);
