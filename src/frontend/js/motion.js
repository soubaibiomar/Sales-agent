/**
 * SELIA — shared motion layer (GSAP 3.12, vendored; CSP-safe, no inline styles in markup).
 *
 * Motion is purposeful only: page/card entrance, the quick-create sheet, the detail drawer and the palette.
 * Tweens last 120-200 ms and touch transform/opacity only; table rows and blur are never animated.
 * Every animation is registered through gsap.matchMedia() with BOTH reduced-motion queries:
 *   - (prefers-reduced-motion: no-preference) -> short transform + opacity entrances;
 *   - (prefers-reduced-motion: reduce)        -> opacity only, near-instant.
 * Everything is reverted on `pagehide` (gsap.matchMedia().revert() also reverts its contexts).
 * When GSAP is absent the module is a no-op and the page renders statically.
 */
(function (root) {
  'use strict';

  const QUERIES = {
    full: '(prefers-reduced-motion: no-preference)',
    reduce: '(prefers-reduced-motion: reduce)'
  };
  const ENTRANCE = '[data-reveal], .page-header, .kpi-card, .card, .s-hero';

  function create(gsap, doc) {
    if (!gsap || typeof gsap.matchMedia !== 'function') {
      return { enabled: false, queries: QUERIES, revert: function () {}, reveal: function () {} };
    }
    const mm = gsap.matchMedia();
    const state = { enabled: true, reduced: null, queries: QUERIES };

    mm.add({ full: QUERIES.full, reduce: QUERIES.reduce }, function (ctx) {
      const reduce = !!ctx.conditions.reduce;
      state.reduced = reduce;
      const targets = doc ? Array.prototype.slice.call(doc.querySelectorAll(ENTRANCE), 0, 16) : [];
      if (targets.length) {
        if (reduce) {
          gsap.from(targets, { autoAlpha: 0, duration: 0.15, ease: 'none', clearProps: 'opacity,visibility' });
        } else {
          gsap.from(targets, { autoAlpha: 0, y: 14, duration: 0.2, ease: 'power2.out', stagger: { amount: 0.12 },
            clearProps: 'transform,opacity,visibility' });
        }
      }
      // The three openings below start at 0.01, not 0: autoAlpha 0 sets visibility:hidden, and the browser then takes
      // the focus away from the field that was just focused (typing in the palette did nothing).
      // Sheet entrance, triggered by app_shell.js only when the user opens it.
      const onSheet = function (e) {
        const el = e && e.detail && e.detail.sheet;
        if (!el) return;
        if (reduce) gsap.fromTo(el, { autoAlpha: 0.01 }, { autoAlpha: 1, duration: 0.12, clearProps: 'opacity,visibility' });
        else gsap.fromTo(el, { y: 48, autoAlpha: 0.4 }, { y: 0, autoAlpha: 1, duration: 0.2, ease: 'power3.out', clearProps: 'transform,opacity,visibility' });
      };
      // Detail drawer (js/precision.js): slides from the edge it is attached to.
      const onDrawer = function (e) {
        const el = e && e.detail && e.detail.drawer;
        if (!el) return;
        if (reduce) { gsap.fromTo(el, { autoAlpha: 0.01 }, { autoAlpha: 1, duration: 0.12, clearProps: 'opacity,visibility' }); return; }
        const phone = !!(root.matchMedia && root.matchMedia('(max-width: 760px)').matches);
        gsap.fromTo(el, { x: phone ? 0 : 32, y: phone ? 32 : 0, autoAlpha: 0.01 },
          { x: 0, y: 0, autoAlpha: 1, duration: 0.18, ease: 'power3.out', clearProps: 'transform,opacity,visibility' });
      };
      // Command palette: opacity only, its centring uses a CSS transform.
      const onPalette = function (e) {
        const el = e && e.detail && e.detail.palette;
        if (el) gsap.fromTo(el, { autoAlpha: 0.01 }, { autoAlpha: 1, duration: 0.12, clearProps: 'opacity,visibility' });
      };
      const wired = { 'selia:sheet-open': onSheet, 'selia:drawer-open': onDrawer, 'selia:palette-open': onPalette };
      if (doc) Object.keys(wired).forEach(function (k) { doc.addEventListener(k, wired[k]); });
      return function cleanup() { if (doc) Object.keys(wired).forEach(function (k) { doc.removeEventListener(k, wired[k]); }); };
    });

    state.revert = function () { mm.revert(); state.enabled = false; };
    // Entrance for content rendered later (live API data): same gating, no layout thrash (transform/opacity only).
    state.reveal = function (els) {
      if (!state.enabled || !els) return;
      const list = Array.prototype.slice.call(els.length != null ? els : [els], 0, 24);
      if (!list.length) return;
      if (state.reduced) gsap.from(list, { autoAlpha: 0, duration: 0.12, clearProps: 'opacity,visibility' });
      else gsap.from(list, { autoAlpha: 0, y: 10, duration: 0.18, ease: 'power2.out', stagger: 0.02, clearProps: 'transform,opacity,visibility' });
    };
    return state;
  }

  root.SeliaMotion = { create: create, QUERIES: QUERIES };

  if (root.document && root.gsap) {
    const start = function () {
      const motion = create(root.gsap, root.document);
      root.SeliaMotion.active = motion;
      root.addEventListener('pagehide', function () { motion.revert(); }, { once: true });
    };
    if (root.document.readyState === 'loading') root.document.addEventListener('DOMContentLoaded', start);
    else start();
  }
})(typeof window !== 'undefined' ? window : globalThis);
