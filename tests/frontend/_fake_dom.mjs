/** Minimal DOM + GSAP doubles for dependency-free `node --test` runs (no jsdom, no Playwright). */
export class FakeElement {
  constructor(tag, doc) {
    this.tagName = String(tag).toUpperCase(); this.ownerDocument = doc; this.children = []; this.attributes = {};
    this.textContent = ''; this.className = '';
    const self = this;
    this.classList = {
      add: (...c) => { const s = new Set(self.className.split(' ').filter(Boolean)); c.forEach(x => s.add(x)); self.className = [...s].join(' '); },
      remove: (...c) => { self.className = self.className.split(' ').filter(x => x && !c.includes(x)).join(' '); },
      contains: (c) => self.className.split(' ').includes(c),
      toggle: (c, on) => { (on ?? !self.classList.contains(c)) ? self.classList.add(c) : self.classList.remove(c); }
    };
  }
  set innerHTML(v) { this.children = []; this._html = v; }
  get innerHTML() { return this._html || ''; }
  appendChild(c) { this.children.push(c); c.parentNode = this; return c; }
  setAttribute(k, v) { this.attributes[k] = String(v); }
  getAttribute(k) { return k in this.attributes ? this.attributes[k] : null; }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  querySelectorAll(sel) {
    const cls = sel.startsWith('.') ? sel.slice(1) : null; const out = [];
    const walk = (n) => n.children.forEach(c => { if (cls && c.classList.contains(cls)) out.push(c); walk(c); });
    walk(this); return out;
  }
}

export function fakeDocument() {
  const listeners = {};
  const doc = {
    readyState: 'complete',
    createElement: (t) => new FakeElement(t, doc),
    addEventListener: (ev, fn) => { (listeners[ev] ||= []).push(fn); },
    removeEventListener: (ev, fn) => { listeners[ev] = (listeners[ev] || []).filter(f => f !== fn); },
    dispatch: (ev, detail) => (listeners[ev] || []).forEach(fn => fn({ detail })),
    listeners,
    nodes: [],
    querySelectorAll: () => doc.nodes
  };
  return doc;
}

/** GSAP double: records tweens; matchMedia honours a fixed `reduce` preference like the real gsap.matchMedia(). */
export function fakeGsap({ reduce = false } = {}) {
  const calls = [];
  const media = [];
  const gsap = {
    calls,
    media,
    from: (t, v) => calls.push(['from', t, v]),
    fromTo: (t, a, b) => calls.push(['fromTo', t, a, b]),
    matchMedia() {
      const entry = { added: [], reverted: false, cleanups: [] };
      media.push(entry);
      return {
        add(conditions, fn) {
          entry.added.push(conditions);
          const keys = Object.keys(conditions);
          const flags = {};
          keys.forEach(k => { flags[k] = /reduce\)$/.test(conditions[k]) ? reduce : !reduce; });
          const cleanup = fn({ conditions: flags });
          if (typeof cleanup === 'function') entry.cleanups.push(cleanup);
        },
        revert() { entry.reverted = true; entry.cleanups.forEach(c => c()); }
      };
    }
  };
  return gsap;
}

/** Sandbox whose timer functions record calls, so tests can prove a module never schedules itself. */
export function timerSpy() {
  const used = [];
  const spy = (name) => (...a) => { used.push(name); return 0; };
  return { used, setTimeout: spy('setTimeout'), setInterval: spy('setInterval'), requestAnimationFrame: spy('requestAnimationFrame') };
}
