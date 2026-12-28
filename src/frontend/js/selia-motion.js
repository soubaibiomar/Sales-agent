/**
 * SELIA — reusable page motion on the vendored GSAP (js/vendor/gsap.min.js, 3.12.7), for pages that direct their
 * own sequence. js/motion.js keeps the shared entrance of cards, sheets and drawers; do not mark one element for both.
 *
 *   <script src="js/selia-motion.js"></script>          in <head>, NOT deferred, after the page's stylesheet
 *   var motion = SeliaPageMotion.create(rootElement);
 *   motion.enter();                                     staggers [data-enter] once, 460 ms in all
 *   motion.shift(change, followers, revealed);          runs change(), then slides followers from where they were
 *   motion.reveal(element);                             short rise + fade for something that just appeared
 *   motion.refuse(element);                             short sideways settle for a refusal or an error
 *   motion.swell(element);                             once, 600 ms: a flat line opens into its full height
 *   motion.ambient(frame).toggle();                    calls frame(seconds) until paused; give the user a pause button
 *   motion.revert();                                    also called on pagehide
 *
 * Rules: transform and opacity only (ambient may redraw one small decorative SVG), clearProps when done, everything inside one gsap.context() and gated by
 * gsap.matchMedia(). Under prefers-reduced-motion: reduce, or without GSAP, no tween is created: the change is
 * applied at once and the end state is the same.
 *
 * lazy: false because GSAP otherwise writes the start values one tick later, and that frame would show the end state.
 *
 * Loaded in <head>, it marks <html> with .motion-pending so that [data-enter] elements are not painted and then
 * hidden again. enter() removes the mark, and DOMContentLoaded removes it in every other case (script failure included).
 */
(function (root) {
  'use strict';

  var FULL = '(prefers-reduced-motion: no-preference)';
  var REDUCE = '(prefers-reduced-motion: reduce)';
  var ENTER = { duration: 0.32, stagger: 0.14, y: 12 };   // seconds; stagger is the total spread
  var PENDING = 'motion-pending';
  var CLEAR = 'transform,opacity';
  var doc = root.document;

  function release() { doc.documentElement.classList.remove(PENDING); }
  function list(els) { return els ? Array.prototype.slice.call(els.length != null && !els.nodeType ? els : [els]) : []; }

  function create(scope) {
    var gsap = root.gsap;
    var full = false, ctx = null, mm = null, tickers = [];

    if (gsap && typeof gsap.context === 'function' && typeof gsap.matchMedia === 'function') {
      ctx = gsap.context(function () {
        mm = gsap.matchMedia();
        // Re-evaluated by GSAP when the preference changes while the page is open.
        mm.add({ full: FULL, reduce: REDUCE }, function (c) {
          full = !!c.conditions.full && !c.conditions.reduce;
          return function () { full = false; };
        });
      }, scope);
    }

    /** Ends what is running on these elements, so a quick second action measures their resting position. */
    function settle(els) { gsap.killTweensOf(els); gsap.set(els, { clearProps: CLEAR }); }
    function rise(els, y, duration) {
      gsap.fromTo(els, { y: y, opacity: 0 }, { y: 0, opacity: 1, duration: duration, ease: 'power2.out', lazy: false, clearProps: CLEAR });
    }

    var api = {
      active: function () { return full; },
      enter: function () {
        release();
        if (!full) { return; }
        var els = list(scope.querySelectorAll('[data-enter]'));
        if (!els.length) { return; }
        ctx.add(function () {
          gsap.fromTo(els, { y: ENTER.y, opacity: 0 }, { y: 0, opacity: 1, duration: ENTER.duration, ease: 'power3.out',
            stagger: { amount: ENTER.stagger }, lazy: false, clearProps: CLEAR });
        });
      },
      shift: function (change, followers, revealed) {
        if (!full) { change(); return; }
        var moving = list(followers), shown = list(revealed);
        settle(moving.concat(shown));
        var before = moving.map(function (el) { return el.getBoundingClientRect().top; });
        change();
        ctx.add(function () {
          moving.forEach(function (el, i) {
            var delta = before[i] - el.getBoundingClientRect().top;
            if (delta) { gsap.fromTo(el, { y: delta }, { y: 0, duration: 0.24, ease: 'power3.out', lazy: false, clearProps: CLEAR }); }
          });
          if (shown.length && !shown[0].hidden) { rise(shown, -8, 0.24); }
        });
      },
      reveal: function (el) {
        if (!full || !el) { return; }
        settle([el]);
        ctx.add(function () { rise([el], -6, 0.22); });
      },
      refuse: function (el) {
        if (!full || !el) { return; }
        settle([el]);
        ctx.add(function () {
          gsap.fromTo(el, { x: -8, opacity: 0 }, { x: 0, opacity: 1, duration: 0.28, ease: 'back.out(3)', lazy: false, clearProps: CLEAR });
        });
      },
      swell: function (el) {
        if (!full || !el) { return; }
        ctx.add(function () {
          gsap.fromTo(el, { scaleY: 0.06, opacity: 0 }, { scaleY: 1, opacity: 1, duration: 0.6, ease: 'power3.out', lazy: false, clearProps: CLEAR });
        });
      },
      /** Time stands still while paused, in a hidden tab, or once reduced motion is asked for. */
      ambient: function (frame) {
        var seconds = 0, playing = false;
        function tick(time, delta) {
          if (!full) { return; }
          seconds += Math.min(delta, 50) / 1000;
          frame(seconds);
        }
        function toggle() {
          playing = !playing && full;
          if (playing) { gsap.ticker.add(tick); } else if (gsap) { gsap.ticker.remove(tick); }
          return playing;
        }
        tickers.push(tick);
        toggle();
        return { toggle: toggle };
      },
      revert: function () {
        full = false;
        tickers.forEach(function (tick) { if (gsap) { gsap.ticker.remove(tick); } });
        if (mm) { mm.revert(); }
        if (ctx) { ctx.revert(); }
      }
    };
    root.addEventListener('pagehide', function () { api.revert(); }, { once: true });
    return api;
  }

  root.SeliaPageMotion = { create: create };

  if (doc && doc.readyState === 'loading') {
    if (root.matchMedia && root.matchMedia(FULL).matches) { doc.documentElement.classList.add(PENDING); }
    doc.addEventListener('DOMContentLoaded', release, { once: true });
  }
})(window);
