/*! Selia web chat widget. One file, no dependency, no build step.
 *
 *   <script src="https://YOUR-SELIA/app/webchat_widget/selia-webchat.js" data-widget-id="PUBLIC_WIDGET_ID" async></script>
 *
 * Optional: data-lang="fr|en|ar" (default: the page's language, then fr), data-title, data-position="left",
 * data-api="https://YOUR-SELIA" (default: where this script comes from).
 *
 * - Runs in a Shadow DOM: the site's CSS cannot reach it and its CSS cannot leak out.
 * - Writes text with textContent only. Nothing received or typed is ever parsed as HTML.
 * - Holds no secret. The server issues a one-hour session after checking the page's origin
 *   (docs/security/WEB_CHAT_SESSIONS.md); only that token is kept, in sessionStorage, for this tab.
 * - The API has no route that returns replies to a visitor, so the panel says how the team will answer. */
(function (root) {
  'use strict';
  const doc = root.document;
  const API = '/api/v1/channels/webchat/';
  const TOKEN_HEADER = 'X-WebChat-Session-Token';
  const MAX_CHARS = 4000, MAX_BYTES = 64 * 1024;       // limits of schemas/webchat.py and api/channels.py
  const RENEW_BEFORE_S = 300, TIMEOUT_MS = 15000;

  const TEXT = {
    fr: { dir: 'ltr', open: 'Ouvrir la messagerie', close: 'Fermer la messagerie', title: 'Écrivez-nous', name: 'Votre nom (facultatif)',
      message: 'Votre message', send: 'Envoyer', retry: 'Réessayer', you: 'Vous',
      intro: 'Laissez votre message et un e-mail ou un numéro de téléphone : notre équipe vous répondra par ce moyen.',
      sending: 'Envoi…', sent: 'Transmis à l’équipe', failed: 'Non envoyé',
      tooLong: (n) => 'Message trop long : ' + n + ' caractères sur ' + MAX_CHARS + '.',
      e401: 'La session n’a pas pu être renouvelée. Réessayez.', e403: 'La messagerie n’est pas disponible sur ce site.',
      e413: 'Message trop volumineux. Raccourcissez-le.', e422: 'Ce message n’a pas été accepté. Modifiez-le puis réessayez.',
      e429: 'Vous avez envoyé beaucoup de messages.', e503: 'La messagerie est momentanément indisponible.',
      e0: 'La messagerie ne répond pas. Vérifiez votre connexion ou réessayez plus tard.', wait: (s) => ' Réessayez dans ' + s + ' s.', ready: 'Vous pouvez réessayer.' },
    en: { dir: 'ltr', open: 'Open the chat', close: 'Close the chat', title: 'Write to us', name: 'Your name (optional)',
      message: 'Your message', send: 'Send', retry: 'Try again', you: 'You',
      intro: 'Leave your message with an email address or phone number, and our team will reply to you there.',
      sending: 'Sending…', sent: 'Passed on to the team', failed: 'Not sent',
      tooLong: (n) => 'Message too long: ' + n + ' of ' + MAX_CHARS + ' characters.',
      e401: 'The session could not be renewed. Try again.', e403: 'Chat is not available on this site.',
      e413: 'This message is too large. Shorten it.', e422: 'This message was not accepted. Edit it and try again.',
      e429: 'You have sent many messages.', e503: 'Chat is temporarily unavailable.',
      e0: 'Chat is not responding. Check your connection or try again later.', wait: (s) => ' Try again in ' + s + ' s.', ready: 'You can try again.' },
    ar: { dir: 'rtl', open: 'فتح المراسلة', close: 'إغلاق المراسلة', title: 'راسلنا', name: 'اسمك (اختياري)',
      message: 'رسالتك', send: 'إرسال', retry: 'إعادة المحاولة', you: 'أنت',
      intro: 'اترك رسالتك مع بريد إلكتروني أو رقم هاتف، وسيرد عليك فريقنا من خلاله.',
      sending: 'جارٍ الإرسال…', sent: 'تم إرسالها إلى الفريق', failed: 'لم تُرسل',
      tooLong: (n) => 'الرسالة طويلة جدًا: ' + n + ' من ' + MAX_CHARS + ' حرف.',
      e401: 'تعذر تجديد الجلسة. حاول مرة أخرى.', e403: 'المراسلة غير متاحة على هذا الموقع.',
      e413: 'الرسالة كبيرة جدًا. يرجى اختصارها.', e422: 'لم تُقبل هذه الرسالة. عدّلها ثم حاول مرة أخرى.',
      e429: 'لقد أرسلت رسائل كثيرة.', e503: 'المراسلة غير متاحة مؤقتًا.',
      e0: 'المراسلة لا تستجيب. تحقق من اتصالك أو حاول لاحقًا.', wait: (s) => ' حاول بعد ' + s + ' ث.', ready: 'يمكنك المحاولة الآن.' }
  };

  const newId = () => (root.crypto && root.crypto.randomUUID ? root.crypto.randomUUID()
    : Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 12));
  /** Characters as the server counts them (code points, not UTF-16 units). */
  const countChars = (text) => Array.from(text).length;

  /* ---------------------------------------------------------------- session and transport (no DOM) */
  function createClient(options) {
    const base = String(options.api || '').replace(/\/+$/, '');
    const fetcher = options.fetch || root.fetch.bind(root);
    const store = options.storage, key = 'selia.webchat.' + options.widgetId;
    let session = null, opening = null;
    try { session = JSON.parse((store && store.getItem(key)) || 'null'); } catch (e) { session = null; }

    const now = () => Date.now() / 1000;
    const alive = () => !!(session && session.token && session.expiresAt > now() + 5);
    function keep(value) {
      session = value;
      try { if (store) { if (value) store.setItem(key, JSON.stringify(value)); else store.removeItem(key); } } catch (e) { /* storage blocked: memory only */ }
    }

    async function post(route, body, token) {
      const abort = root.AbortController ? new root.AbortController() : null;
      const timer = abort && root.setTimeout(() => abort.abort(), TIMEOUT_MS);
      try {
        const headers = { 'Content-Type': 'application/json' };
        if (token) headers[TOKEN_HEADER] = token;
        // The widget ID is in the URL because the browser's preflight has no body to carry it.
        const res = await fetcher(base + API + route + '?widget_id=' + encodeURIComponent(options.widgetId), {
          method: 'POST', mode: 'cors', credentials: 'omit', cache: 'no-store', headers: headers, body: body, signal: abort ? abort.signal : undefined });
        let data = null;
        try { data = await res.json(); } catch (e) { data = null; }
        const wait = parseInt((res.headers && res.headers.get('Retry-After')) || '', 10);
        return { ok: res.ok, status: res.status, data: data, retryAfter: wait > 0 ? Math.min(wait, 600) : 0 };
      } catch (e) {
        return { ok: false, status: 0, data: null, retryAfter: 0 };
      } finally { if (timer) root.clearTimeout(timer); }
    }

    /** One request at a time. Sending a token that is still valid renews the same conversation. */
    function open() {
      if (!opening) {
        opening = post('session', JSON.stringify({ widget_id: options.widgetId }), alive() ? session.token : null).then((res) => {
          if (res.ok && res.data && res.data.session_token) keep({ token: res.data.session_token, expiresAt: Number(res.data.expires_at) || 0 });
          else if (res.ok) return { ok: false, status: 0, data: null, retryAfter: 0 };
          return res;
        }).finally(() => { opening = null; });
      }
      return opening;
    }

    async function ready() {
      if (alive() && session.expiresAt - now() > RENEW_BEFORE_S) return { ok: true, status: 200 };
      const res = await open();
      return res.ok || !alive() ? res : { ok: true, status: 200 };   // renewal failed but the current token still works
    }

    /** message = {id, text, name}. The same id on a retry lets the server ignore a duplicate. */
    async function send(message) {
      const body = JSON.stringify(Object.assign({ message: message.text, message_id: message.id }, message.name ? { customer_name: message.name } : {}));
      if (new root.TextEncoder().encode(body).length > MAX_BYTES) return { ok: false, status: 413, data: null, retryAfter: 0 };
      let res = await ready();
      if (!res.ok) return res;
      res = await post('send', body, session.token);
      if (res.status !== 401) return res;
      keep(null);                                                    // expired or no longer accepted: one new session, one retry
      res = await open();
      return res.ok ? post('send', body, session.token) : res;
    }

    return { ready: ready, send: send };
  }

  /* ---------------------------------------------------------------- view */
  // Selia tokens (css/design_system.css), repeated here because the widget runs on other sites.
  const CSS = `
.root { --carbon: #0B0B0B; --graphite: #292929; --lime: #C5F536; --soft-lime: #DFFF9A; --offwhite: #F5F6F2; --line: #D9DCD3; --line-strong: #757970; --danger: #8E1C15; --danger-bg: #F9E0DD; }
*, *::before, *::after { box-sizing: border-box; }
.root { position: fixed; bottom: calc(20px + env(safe-area-inset-bottom)); inset-inline-end: 20px; z-index: 2147483000; color: var(--carbon); text-align: start;
  font: 400 15px/1.45 Inter, system-ui, -apple-system, "Segoe UI", Roboto, "Noto Sans Arabic", sans-serif; }
.root.left { inset-inline: 20px auto; }
[hidden] { display: none !important; }
.sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); white-space: nowrap; }
button, input, textarea { font: inherit; color: inherit; margin: 0; }
.launch { display: grid; place-items: center; width: 60px; height: 60px; margin-inline-start: auto; border: 1px solid var(--graphite); border-radius: 18px; background: var(--carbon); color: var(--lime);
  cursor: pointer; box-shadow: 0 8px 24px rgba(11, 11, 11, .24); transition: transform 150ms ease-out; }
.root.left .launch { margin-inline: 0 auto; }
.launch:hover { transform: translateY(-2px); }
.panel { display: flex; flex-direction: column; width: min(372px, calc(100vw - 40px)); max-height: min(600px, calc(100vh - 124px)); margin-bottom: 12px; background: #FFFFFF; border: 1px solid var(--line);
  border-radius: 16px; overflow: hidden; box-shadow: 0 16px 48px rgba(11, 11, 11, .22); animation: rise 170ms ease-out; }
@keyframes rise { from { opacity: 0; transform: translateY(12px); } }
header { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding-block: 8px; padding-inline: 16px 8px; background: var(--carbon); color: var(--offwhite); }
h2 { margin: 0; font-size: 16px; font-weight: 700; overflow-wrap: anywhere; }
.close { width: 44px; height: 44px; flex: none; border: 0; border-radius: 10px; background: transparent; color: var(--offwhite); cursor: pointer; display: grid; place-items: center; }
.close:hover { background: var(--graphite); }
.log { flex: 1; min-height: 96px; overflow-y: auto; overscroll-behavior: contain; padding: 16px; display: flex; flex-direction: column; gap: 10px; background: var(--offwhite); }
.intro { margin: 0; font-size: 14px; color: var(--graphite); }
.msg { align-self: flex-end; max-width: 88%; }
.msg p { margin: 0; padding: 9px 12px; border-radius: 12px; border-end-end-radius: 4px; background: var(--soft-lime); white-space: pre-wrap; overflow-wrap: anywhere; }
.msg .state { display: block; margin-top: 3px; font-size: 12.5px; color: var(--graphite); text-align: end; }
.msg.failed p { background: #FFFFFF; outline: 1px dashed var(--line-strong); }
.msg.failed .state { color: var(--danger); font-weight: 600; }
form { display: grid; gap: 10px; padding: 12px 16px 16px; border-top: 1px solid var(--line); }
label { display: grid; gap: 4px; font-size: 13px; font-weight: 600; }
input, textarea { width: 100%; min-height: 44px; padding: 10px 12px; font-size: 16px; font-weight: 400; background: #FFFFFF; border: 1px solid var(--line-strong); border-radius: 8px; }
textarea { min-height: 72px; max-height: 160px; resize: vertical; }
.alert { margin: 0; padding: 9px 12px; border-radius: 8px; background: var(--danger-bg); color: var(--danger); font-size: 13.5px; font-weight: 600; }
.primary, .retry { min-height: 44px; padding: 0 16px; border-radius: 8px; font-weight: 700; cursor: pointer; }
.primary { border: 1px solid var(--carbon); background: var(--carbon); color: var(--offwhite); }
.primary:hover { background: var(--graphite); }
.retry { margin-top: 6px; border: 1px solid var(--line-strong); background: #FFFFFF; }
.primary[aria-disabled=true], .retry[aria-disabled=true] { background: var(--offwhite); color: var(--graphite); border: 1px dashed var(--line-strong); cursor: not-allowed; }
:focus-visible { outline: 3px solid var(--carbon); outline-offset: 2px; box-shadow: 0 0 0 2px #FFFFFF; }
.close:focus-visible { outline-color: var(--lime); outline-offset: -4px; box-shadow: none; }
@media (max-width: 480px) { .root, .root.left { inset-inline: 12px; bottom: calc(12px + env(safe-area-inset-bottom)); } .panel { width: 100%; max-height: calc(100dvh - 100px); } }
@media (prefers-reduced-motion: reduce) { .panel { animation: none; } .launch { transition: none; } .launch:hover { transform: none; } }
@media (forced-colors: active) { .panel, .launch, .msg p { border: 1px solid CanvasText; } }`;

  /** Builds an element. Children are elements or text; text always becomes a text node. */
  function h(tag, attrs, children) {
    const el = doc.createElement(tag);
    Object.keys(attrs || {}).forEach((k) => {
      if (k === 'on') Object.keys(attrs.on).forEach((ev) => el.addEventListener(ev, attrs.on[ev]));
      else if (attrs[k] === true) el.setAttribute(k, '');
      else if (attrs[k] !== false && attrs[k] != null) el.setAttribute(k, attrs[k]);
    });
    (children || []).forEach((c) => el.appendChild(typeof c === 'string' ? doc.createTextNode(c) : c));
    return el;
  }
  function icon(d) {
    const NS = 'http://www.w3.org/2000/svg', svg = doc.createElementNS(NS, 'svg'), path = doc.createElementNS(NS, 'path');
    const set = { width: '24', height: '24', viewBox: '0 0 24 24', fill: 'none', stroke: 'currentColor', 'stroke-width': '2', 'stroke-linecap': 'round', 'stroke-linejoin': 'round', 'aria-hidden': 'true' };
    Object.keys(set).forEach((k) => svg.setAttribute(k, set[k]));
    path.setAttribute('d', d); svg.appendChild(path);
    return svg;
  }

  function addStyle(shadow) {
    try {                                                            // allowed even when the site's CSP forbids inline styles
      const sheet = new root.CSSStyleSheet();
      sheet.replaceSync(CSS);
      shadow.adoptedStyleSheets = [sheet];
    } catch (e) { shadow.appendChild(h('style', {}, [CSS])); }
  }

  function mount(options) {
    if (!options || !options.widgetId) throw new Error('Selia web chat: data-widget-id is missing.');
    const lang = [options.lang, doc.documentElement.lang, 'fr'].map((l) => String(l || '').slice(0, 2).toLowerCase()).find((l) => TEXT[l]);
    const t = TEXT[lang];
    let storage = null;
    try { storage = root.sessionStorage; } catch (e) { storage = null; }
    const client = createClient({ api: options.api, widgetId: options.widgetId, storage: storage });

    const host = doc.createElement('selia-webchat');
    // Inline and !important: no rule of the site can hide or move the host element.
    [['all', 'initial'], ['display', 'block'], ['position', 'static']].forEach(([k, v]) => host.style.setProperty(k, v, 'important'));
    const shadow = host.attachShadow({ mode: 'open' });
    addStyle(shadow);

    const log = h('div', { class: 'log', role: 'log', 'aria-live': 'polite', tabindex: '0', 'aria-label': options.title || t.title }, [h('p', { class: 'intro' }, [t.intro])]);
    const name = h('input', { type: 'text', autocomplete: 'name', maxlength: '200' });
    const box = h('textarea', { rows: '2', 'aria-describedby': 'alert' });
    const alert = h('p', { class: 'alert', id: 'alert', role: 'alert', hidden: true });
    const submit = h('button', { type: 'submit', class: 'primary' }, [t.send]);
    const form = h('form', { novalidate: true, on: { submit: onSubmit } }, [h('label', {}, [t.name, name]), h('label', {}, [t.message, box]), alert, submit]);
    const close = h('button', { type: 'button', class: 'close', 'aria-label': t.close, on: { click: () => toggle(false) } }, [icon('M6 6l12 12M18 6L6 18')]);
    const panel = h('section', { class: 'panel', id: 'panel', role: 'dialog', 'aria-labelledby': 'title', hidden: true },
      [h('header', {}, [h('h2', { id: 'title' }, [options.title || t.title]), close]), log, form]);
    const launch = h('button', { type: 'button', class: 'launch', 'aria-label': t.open, 'aria-expanded': 'false', 'aria-controls': 'panel', on: { click: () => toggle(panel.hidden) } },
      [icon('M21 12a8 8 0 0 1-8 8H4l1.8-3.2A8 8 0 1 1 21 12z')]);
    const frame = h('div', { class: 'root' + (options.position === 'left' ? ' left' : ''), dir: t.dir, lang: lang,
      on: { keydown: (e) => { if (e.key === 'Escape' && !panel.hidden) { e.stopPropagation(); toggle(false); } } } }, [panel, launch]);
    shadow.appendChild(frame);
    doc.body.appendChild(host);

    let busy = false, blocked = false, waiting = 0, ticker = null;
    const actions = new Set([submit]);
    const paint = () => actions.forEach((b) => b.setAttribute('aria-disabled', String(busy || blocked || waiting > 0)));
    function say(text) { alert.textContent = text || ''; alert.hidden = !text; }
    function toggle(show) {
      panel.hidden = !show;
      launch.setAttribute('aria-expanded', String(show)); launch.setAttribute('aria-label', show ? t.close : t.open);
      if (show) { box.focus(); check(); } else launch.focus();
    }
    /** Opening the panel opens the session, so a visitor learns that chat is unavailable before writing. */
    async function check() {
      if (busy || blocked || waiting) return;
      const res = await client.ready();
      if (!res.ok) explain(res);
    }
    function explain(res) {
      const text = t['e' + res.status] || (res.status >= 500 ? t.e503 : t.e0);
      if (res.status === 403) { blocked = true; say(text); paint(); return; }
      const wait = res.retryAfter || (res.status === 429 ? 60 : res.status === 503 ? 30 : 0);
      if (!wait) { say(text); return; }
      waiting = wait; say(text + t.wait(wait)); paint();             // announced once; the countdown below stays silent
      root.clearInterval(ticker);
      ticker = root.setInterval(() => { waiting -= 1; if (waiting <= 0) { root.clearInterval(ticker); waiting = 0; say(t.ready); paint(); } }, 1000);
    }

    async function deliver(item) {
      busy = true; say(''); paint();
      item.el.classList.remove('failed'); item.state.textContent = t.sending;
      if (item.retry) { actions.delete(item.retry); item.retry.remove(); item.retry = null; box.focus(); }
      const res = await client.send(item.message);
      busy = false;
      if (res.ok) item.state.textContent = t.sent;
      else {
        item.el.classList.add('failed'); item.state.textContent = t.failed;
        if (res.status !== 403) {
          item.retry = h('button', { type: 'button', class: 'retry', on: { click: () => { if (!busy && !blocked && !waiting) deliver(item); } } }, [t.retry]);
          actions.add(item.retry); item.el.appendChild(item.retry);
        }
        explain(res);
      }
      paint(); log.scrollTop = log.scrollHeight;
    }

    function onSubmit(e) {
      e.preventDefault();
      if (busy || blocked || waiting) return;
      const text = box.value.trim(), length = countChars(text);
      if (!text) { box.focus(); return; }
      if (length > MAX_CHARS) { say(t.tooLong(length)); box.focus(); return; }
      const state = h('span', { class: 'state' }, [t.sending]);
      const el = h('div', { class: 'msg' }, [h('span', { class: 'sr' }, [t.you + ' : ']), h('p', {}, [text]), state]);
      log.appendChild(el); box.value = '';
      deliver({ message: { id: newId(), text: text, name: name.value.trim() }, el: el, state: state, retry: null });
    }
    box.addEventListener('keydown', (e) => { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); onSubmit(e); } });
    box.addEventListener('input', () => { if (!blocked && !waiting) say(''); });
    return { open: () => toggle(true), close: () => toggle(false), remove: () => { root.clearInterval(ticker); host.remove(); } };
  }

  root.SeliaWebChat = { mount: mount, createClient: createClient };

  const script = doc && doc.currentScript;
  if (script && script.dataset && script.dataset.widgetId) {
    const d = script.dataset;
    const start = () => mount({ widgetId: d.widgetId, api: d.api || new URL(script.src).origin, lang: d.lang, title: d.title, position: d.position });
    if (doc.readyState === 'loading') doc.addEventListener('DOMContentLoaded', start); else start();
  }
})(window);
