/* Selia C08 — shared preview shell: icons, DOM helper, navigation rail, glass toolbar, command palette,
   tenant / notification / profile popovers, toasts, Option 05 mobile dock, GSAP page transitions.
   Isolated preview: no API calls, no innerHTML (all text through textContent). */
(function () {
  'use strict';

  var SVGNS = 'http://www.w3.org/2000/svg';
  var ICONS = {
    home: ['M3 10.5 12 3l9 7.5', 'M5 9.5V20h5v-6h4v6h5V9.5'],
    users: ['M16 19v-1.5a3.5 3.5 0 0 0-3.5-3.5h-5A3.5 3.5 0 0 0 4 17.5V19', 'M10 11a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7Z', 'M20 19v-1.5a3.5 3.5 0 0 0-2.5-3.35', 'M15.5 4.15a3.5 3.5 0 0 1 0 6.7'],
    pipeline: ['M4 5h16', 'M4 12h11', 'M4 19h6'],
    phone: ['M5 4h3l2 5-2.5 1.5a11 11 0 0 0 6 6L15 14l5 2v3a2 2 0 0 1-2 2A16 16 0 0 1 3 6a2 2 0 0 1 2-2Z'],
    mic: ['M12 3a3 3 0 0 0-3 3v6a3 3 0 0 0 6 0V6a3 3 0 0 0-3-3Z', 'M19 11a7 7 0 0 1-14 0', 'M12 18v3'],
    micOff: ['M3 3l18 18', 'M9 9v3a3 3 0 0 0 5.1 2.1', 'M15 9.3V6a3 3 0 0 0-5.7-1.3', 'M19 11a7 7 0 0 1-1.2 3.9', 'M5 11a7 7 0 0 0 10.9 5.8', 'M12 18v3'],
    spark: ['M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8Z', 'M19 17l.7 1.8 1.8.7-1.8.7-.7 1.8-.7-1.8-1.8-.7 1.8-.7Z'],
    chart: ['M4 20V10', 'M10 20V4', 'M16 20v-7', 'M22 20H2'],
    gauge: ['M12 14l4-4', 'M3.5 17a9 9 0 1 1 17 0', 'M12 14a1 1 0 1 0 0 .01'],
    bell: ['M6 8a6 6 0 1 1 12 0c0 7 3 8 3 8H3s3-1 3-8', 'M10 20a2 2 0 0 0 4 0'],
    search: ['M11 18a7 7 0 1 0 0-14 7 7 0 0 0 0 14Z', 'M21 21l-4.3-4.3'],
    plus: ['M12 5v14', 'M5 12h14'],
    user: ['M20 21v-1.5A4.5 4.5 0 0 0 15.5 15h-7A4.5 4.5 0 0 0 4 19.5V21', 'M12 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8Z'],
    settings: ['M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6Z', 'M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1Z'],
    chevron: ['M6 9l6 6 6-6'],
    check: ['M5 12.5l4.5 4.5L19 7'],
    close: ['M6 6l12 12', 'M18 6 6 18'],
    doc: ['M7 3h7l5 5v13H7z', 'M14 3v5h5', 'M10 13h6', 'M10 17h6'],
    handoff: ['M8 12h12', 'M16 8l4 4-4 4', 'M4 5v14'],
    pause: ['M8 5v14', 'M16 5v14'],
    end: ['M4 14c4.5-4 11.5-4 16 0l-2 3-3-1v-2.5a10 10 0 0 0-6 0V16l-3 1Z'],
    volume: ['M4 9v6h4l5 4V5L8 9Z', 'M16.5 8.5a5 5 0 0 1 0 7', 'M19 6a8.5 8.5 0 0 1 0 12'],
    arrow: ['M5 12h14', 'M13 6l6 6-6 6'],
    calendar: ['M4 6h16v15H4z', 'M4 10h16', 'M9 3v4', 'M15 3v4'],
    bolt: ['M13 3 5 14h6l-1 7 8-11h-6Z'],
    flag: ['M5 21V4', 'M5 4h11l-2 4 2 4H5']
  };

  function icon(name, label) {
    var svg = document.createElementNS(SVGNS, 'svg');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('fill', 'none');
    svg.setAttribute('stroke', 'currentColor');
    svg.setAttribute('stroke-width', '1.75');
    svg.setAttribute('stroke-linecap', 'round');
    svg.setAttribute('stroke-linejoin', 'round');
    if (label) { svg.setAttribute('role', 'img'); svg.setAttribute('aria-label', label); }
    else { svg.setAttribute('aria-hidden', 'true'); svg.setAttribute('focusable', 'false'); }
    (ICONS[name] || []).forEach(function (d) {
      var p = document.createElementNS(SVGNS, 'path');
      p.setAttribute('d', d);
      svg.appendChild(p);
    });
    return svg;
  }

  /* Selia S-ribbon mark: one ribbon whose two lobes narrow to a hairline twist at the spine.
     Front face Lime, back face (after the twist) Soft Lime, on a Carbon tile. Geometry: two eccentric
     elliptical annuli, generated in docs/ui-ux/C08_GLASS_SYSTEM.md section 2a. */
  var MARK_UPPER = 'M43.25 14.78 A12.99 11.6 0 1 0 32 32.18 L32 30.98 A7.06 6.3 0 1 1 38.11 21.53 Z';
  var MARK_LOWER = 'M20.75 49.22 A12.99 11.6 0 1 0 32 31.82 L32 33.02 A7.06 6.3 0 1 1 25.89 42.47 Z';
  function logo(size, opts) {
    opts = opts || {};
    var svg = document.createElementNS(SVGNS, 'svg');
    svg.setAttribute('viewBox', opts.bare ? '9.5 9.5 45 45' : '0 0 64 64');
    svg.setAttribute('role', 'img');
    svg.setAttribute('aria-label', 'Selia');
    svg.setAttribute('data-logo', 's-ribbon');
    if (size) { svg.setAttribute('width', size); svg.setAttribute('height', size); }
    if (!opts.bare) {
      var rect = document.createElementNS(SVGNS, 'rect');
      [['width', 64], ['height', 64], ['rx', 16], ['fill', '#0B0B0B']].forEach(function (a) { rect.setAttribute(a[0], a[1]); });
      svg.appendChild(rect);
    }
    [[MARK_UPPER, '#C5F536'], [MARK_LOWER, '#DFFF9A']].forEach(function (d) {
      var path = document.createElementNS(SVGNS, 'path');
      path.setAttribute('d', d[0]); path.setAttribute('fill', d[1]);
      svg.appendChild(path);
    });
    return svg;
  }


  /* h('div.cls#id', {attrs}, children...) — text children are set through text nodes, never HTML. */
  function h(spec, attrs) {
    var m = /^([a-z0-9]+)?((?:[.#][\w-]+)*)$/i.exec(spec) || [];
    var el = document.createElement(m[1] || 'div');
    (m[2] || '').replace(/([.#])([\w-]+)/g, function (_, t, v) { if (t === '.') el.classList.add(v); else el.id = v; return ''; });
    var kids = Array.prototype.slice.call(arguments, 2);
    if (attrs && (typeof attrs !== 'object' || attrs.nodeType || Array.isArray(attrs))) { kids.unshift(attrs); attrs = null; }
    if (attrs) Object.keys(attrs).forEach(function (k) {
      var v = attrs[k];
      if (v === null || v === undefined || v === false) return;
      if (k === 'class') el.className += (el.className ? ' ' : '') + v;
      else if (k === 'text') el.textContent = v;
      else if (k.slice(0, 2) === 'on' && typeof v === 'function') el.addEventListener(k.slice(2), v);
      else el.setAttribute(k, v === true ? '' : v);
    });
    (function add(list) {
      list.forEach(function (c) {
        if (c === null || c === undefined || c === false) return;
        if (Array.isArray(c)) add(c);
        else el.appendChild(c.nodeType ? c : document.createTextNode(String(c)));
      });
    })(kids);
    return el;
  }

  function reducedMotion() { return window.matchMedia('(prefers-reduced-motion: reduce)').matches; }
  var gsap = window.gsap || null;

  var NAV = [
    { id: 'executive', href: 'executive.html', label: 'Direction commerciale', short: 'Accueil', icon: 'home' },
    { id: 'voice', href: 'voice-studio.html', label: 'Studio vocal IA', short: 'Studio', icon: 'mic' },
    { id: 'call', href: 'live-call.html', label: 'Appel en direct', short: 'Appel', icon: 'phone' },
    { id: 'crm', href: 'crm.html', label: 'Clients & pipeline', short: 'Clients', icon: 'users' },
    { id: 'intel', href: 'intelligence.html', label: 'Intelligence prédictive', short: 'Analyses', icon: 'gauge' }
  ];
  var TENANTS = [
    { id: 't1', name: 'Atelier Nord', plan: 'Plan Entreprise', mark: 'AN' },
    { id: 't2', name: 'Distribution Sud', plan: 'Plan Croissance', mark: 'DS' }
  ];

  /* ------------------------------------------------------------ popover management */
  var openPop = null, openTrigger = null;
  function closePopover(restore) {
    if (!openPop) return;
    var pop = openPop, trig = openTrigger;
    openPop = null; openTrigger = null;
    if (trig) trig.setAttribute('aria-expanded', 'false');
    var done = function () { pop.hidden = true; };
    if (gsap && !reducedMotion()) gsap.to(pop, { opacity: 0, scale: .97, duration: .12, ease: 'power1.in', onComplete: done });
    else done();
    if (restore !== false && trig) trig.focus();
  }
  function openPopover(pop, trigger, align) {
    if (openPop === pop) { closePopover(); return; }
    closePopover(false);
    pop.hidden = false;
    var r = trigger.getBoundingClientRect();
    var w = pop.offsetWidth;
    var left = align === 'right' ? Math.max(8, r.right - w) : Math.min(window.innerWidth - w - 8, Math.max(8, r.left));
    pop.style.left = left + 'px';
    pop.style.top = (r.bottom + 8) + 'px';
    pop.style.transformOrigin = (r.left + r.width / 2 - left) + 'px 0px';
    trigger.setAttribute('aria-expanded', 'true');
    openPop = pop; openTrigger = trigger;
    if (gsap && !reducedMotion()) gsap.fromTo(pop, { opacity: 0, scale: .94, filter: 'blur(6px)' }, { opacity: 1, scale: 1, filter: 'blur(0px)', duration: .26, ease: 'back.out(1.6)', clearProps: 'filter' });
    else if (gsap) gsap.fromTo(pop, { opacity: 0 }, { opacity: 1, duration: .12 });
    var first = pop.querySelector('button, a, input');
    if (first) first.focus();
  }
  document.addEventListener('click', function (e) {
    if (openPop && !openPop.contains(e.target) && openTrigger && !openTrigger.contains(e.target)) closePopover(false);
  });

  /* ------------------------------------------------------------ toasts */
  var toastHost = null;
  function toast(title, body) {
    if (!toastHost) return;
    var t = h('div.toast.mat-frost.is-thick', { role: 'status' }, icon('bell'), h('div', h('strong', { text: title }), h('p', { text: body })));
    toastHost.appendChild(t);
    while (toastHost.children.length > 3) toastHost.removeChild(toastHost.firstChild);
    if (gsap && !reducedMotion()) gsap.fromTo(t, { y: -10, opacity: 0, scale: .98 }, { y: 0, opacity: 1, scale: 1, duration: .32, ease: 'back.out(1.4)' });
    setTimeout(function () {
      if (!t.parentNode) return;
      if (gsap && !reducedMotion()) gsap.to(t, { opacity: 0, y: -6, duration: .2, onComplete: function () { t.remove(); } });
      else t.remove();
    }, 5200);
  }

  /* ------------------------------------------------------------ command palette */
  function buildPalette(pageId) {
    var scrim = h('div.scrim', { hidden: true });
    var input = h('input', { type: 'text', role: 'combobox', 'aria-expanded': 'true', 'aria-controls': 'paletteList', 'aria-autocomplete': 'list', 'aria-label': 'Rechercher une page ou une action', placeholder: 'Rechercher une page, un client, une action…', autocomplete: 'off' });
    var list = h('ul.palette-list#paletteList', { role: 'listbox', 'aria-label': 'Résultats' });
    var dlg = h('div.palette.mat-frost.is-thick', { role: 'dialog', 'aria-modal': 'true', 'aria-label': 'Palette de commandes', hidden: true },
      h('div.palette-input', icon('search'), input, h('kbd', { text: 'Échap' })),
      list,
      h('div.palette-foot', h('span', h('kbd', { text: '↑' }), ' ', h('kbd', { text: '↓' }), ' naviguer'), h('span', h('kbd', { text: 'Entrée' }), ' ouvrir')));
    var items = NAV.map(function (n) { return { group: 'Pages', label: n.label, hint: 'Aller à la page', href: n.href, icon: n.icon, current: n.id === pageId }; }).concat([
      { group: 'Actions', label: 'Préparer un devis', hint: 'Ouvre un aperçu soumis à approbation', action: 'quote', icon: 'doc' },
      { group: 'Actions', label: 'Démarrer une session vocale', hint: 'Studio vocal IA', href: 'voice-studio.html', icon: 'mic' },
      { group: 'Actions', label: 'Planifier un suivi autorisé', hint: 'Respecte la permission de contact', action: 'followup', icon: 'calendar' },
      { group: 'Organisation', label: 'Changer d’organisation', hint: 'Sélecteur d’organisation', action: 'tenant', icon: 'users' },
      { group: 'Aperçus', label: 'Matériaux et sphère IA', hint: 'Laboratoire des 9 états', href: 'index.html#sphere-lab', icon: 'spark' }
    ]);
    var active = 0, filtered = items, lastFocus = null;
    function render() {
      while (list.firstChild) list.removeChild(list.firstChild);
      var q = input.value.trim().toLowerCase();
      filtered = items.filter(function (it) { return !q || (it.label + ' ' + it.hint).toLowerCase().indexOf(q) !== -1; });
      if (active >= filtered.length) active = Math.max(0, filtered.length - 1);
      var group = null;
      filtered.forEach(function (it, i) {
        if (it.group !== group) { group = it.group; list.appendChild(h('li.group', { role: 'presentation', text: group })); }
        var li = h('li.menu-item', { role: 'option', id: 'pal-' + i, 'aria-selected': i === active ? 'true' : 'false' }, icon(it.icon), h('div', it.label, h('small', { text: it.hint })));
        li.addEventListener('mousemove', function () { if (active !== i) { active = i; render(); } });
        li.addEventListener('click', function () { run(it); });
        list.appendChild(li);
      });
      if (!filtered.length) list.appendChild(h('li.group', { role: 'presentation', text: 'Aucun résultat' }));
      input.setAttribute('aria-activedescendant', filtered.length ? 'pal-' + active : '');
      var sel = list.querySelector('[aria-selected="true"]');
      if (sel && sel.scrollIntoView) sel.scrollIntoView({ block: 'nearest' });
    }
    function run(it) {
      close();
      if (it.href) { navigate(it.href); return; }
      if (it.action === 'quote') document.dispatchEvent(new CustomEvent('c08:quote'));
      if (it.action === 'followup') toast('Suivi non planifié', 'Aperçu : la planification réelle passe par le service CRM et la permission de contact.');
      if (it.action === 'tenant') { var t = document.getElementById('tenantBtn'); if (t) t.click(); }
    }
    function open() {
      lastFocus = document.activeElement;
      scrim.hidden = false; dlg.hidden = false; input.value = ''; active = 0; render();
      if (gsap && !reducedMotion()) {
        gsap.fromTo(scrim, { opacity: 0 }, { opacity: 1, duration: .2 });
        gsap.fromTo(dlg, { opacity: 0, y: -12, scale: .97, filter: 'blur(8px)' }, { opacity: 1, y: 0, scale: 1, filter: 'blur(0px)', duration: .32, ease: 'back.out(1.5)', clearProps: 'filter' });
      }
      input.focus();
    }
    function close() {
      if (dlg.hidden) return;
      scrim.hidden = true; dlg.hidden = true;
      if (lastFocus && lastFocus.focus) lastFocus.focus();
    }
    input.addEventListener('input', function () { active = 0; render(); });
    dlg.addEventListener('keydown', function (e) {
      if (e.key === 'ArrowDown') { e.preventDefault(); active = Math.min(filtered.length - 1, active + 1); render(); }
      else if (e.key === 'ArrowUp') { e.preventDefault(); active = Math.max(0, active - 1); render(); }
      else if (e.key === 'Enter' && filtered[active]) { e.preventDefault(); run(filtered[active]); }
      else if (e.key === 'Escape') { e.preventDefault(); close(); }
      else if (e.key === 'Tab') { e.preventDefault(); input.focus(); }
    });
    scrim.addEventListener('click', close);
    document.addEventListener('keydown', function (e) {
      if ((e.ctrlKey || e.metaKey) && (e.key === 'k' || e.key === 'K')) { e.preventDefault(); if (dlg.hidden) open(); else close(); }
    });
    document.body.appendChild(scrim); document.body.appendChild(dlg);
    return { open: open, close: close };
  }

  /* ------------------------------------------------------------ page transitions */
  var leaving = false;
  function navigate(href) {
    if (leaving) return;
    var main = document.getElementById('main');
    if (!gsap || reducedMotion() || !main) { window.location.href = href; return; }
    leaving = true;
    var bar = document.querySelector('.progress-line i');
    if (bar) { gsap.set(bar.parentNode, { opacity: 1 }); gsap.fromTo(bar, { scaleX: 0 }, { scaleX: .7, duration: .18, ease: 'power1.out' }); }
    gsap.to(main, { opacity: 0, y: -8, duration: .18, ease: 'power1.in', onComplete: function () { window.location.href = href; } });
  }
  window.addEventListener('pageshow', function (e) { if (e.persisted) { leaving = false; var m = document.getElementById('main'); if (m) { m.style.opacity = ''; m.style.transform = ''; } } });

  /* ------------------------------------------------------------ mount */
  function mount(opts) {
    var pageId = opts.page;
    var dark = !!opts.dark;
    if (dark) document.body.classList.add('on-dark');
    var app = document.querySelector('.app');

    // skip link
    document.body.insertBefore(h('a.skip', { href: '#main', text: 'Aller au contenu' }), document.body.firstChild);

    // rail
    var rail = h('nav.rail', { 'aria-label': 'Navigation principale' },
      h('a.rail-logo', { href: 'index.html', 'aria-label': 'Selia — sommaire des aperçus' }, logo(null, { bare: true })),
      NAV.map(function (n) {
        return h('a', { href: n.href, 'aria-current': n.id === pageId ? 'page' : null, 'data-nav': n.id }, icon(n.icon), h('span.rail-label', { text: n.label }), h('span.sr-only', { text: n.label }));
      }),
      h('div.rail-spacer'),
      h('div.rail-sep'),
      h('a', { href: 'index.html#materials' }, icon('settings'), h('span.rail-label', { text: 'Système de matériaux' }), h('span.sr-only', { text: 'Système de matériaux' })));
    app.insertBefore(rail, app.firstChild);

    // toolbar
    var tenantBtn = h('button.tenant#tenantBtn', { type: 'button', 'aria-haspopup': 'true', 'aria-expanded': 'false', 'aria-controls': 'tenantPop' },
      h('span.tenant-mark', { text: TENANTS[0].mark }), h('span.tenant-name', h('strong', { text: TENANTS[0].name }), h('span', { text: 'Organisation' })), icon('chevron'));
    var searchBtn = h('button.search-trigger', { type: 'button', 'aria-label': 'Ouvrir la palette de commandes (Ctrl+K)' }, icon('search'), h('span', { text: 'Rechercher ou lancer une action' }), h('kbd', { text: 'Ctrl K' }));
    var bellBtn = h('button.icon-btn', { type: 'button', 'aria-label': 'Notifications (3 nouvelles)', 'aria-haspopup': 'true', 'aria-expanded': 'false', 'aria-controls': 'notifPop' }, icon('bell'), h('span.dot', { 'aria-hidden': 'true' }));
    var meBtn = h('button.icon-btn', { type: 'button', 'aria-label': 'Profil et compte', 'aria-haspopup': 'true', 'aria-expanded': 'false', 'aria-controls': 'mePop' }, h('span.avatar', { 'aria-hidden': 'true', text: 'AV' }));
    var toolbar = h('header.toolbar.mat-frost.adaptive', { class: dark ? 'is-dark-bar' : null },
      tenantBtn, searchBtn, h('div.tool-actions', h('span.preview-chip', { title: 'Aperçu de conception : données de démonstration, aucune donnée client réelle' }, 'Aperçu', h('span.sr-only', { text: ' de conception, données de démonstration' })), bellBtn, meBtn), h('div.progress-line', { 'aria-hidden': 'true' }, h('i')));
    if (dark) { toolbar.classList.remove('mat-frost'); toolbar.classList.add('mat-smoke'); }
    app.insertBefore(toolbar, rail.nextSibling);

    // popovers
    var tenantPop = h('div.popover.mat-frost.is-thick#tenantPop', { role: 'menu', 'aria-label': 'Choisir une organisation', hidden: true },
      h('h2.eyebrow', { text: 'Organisations' }),
      TENANTS.map(function (t, i) {
        return h('button.menu-item', { type: 'button', role: 'menuitemradio', 'aria-checked': i === 0 ? 'true' : 'false', onclick: function () { closePopover(); toast('Organisation inchangée', 'Aperçu : le changement réel passe par une nouvelle session authentifiée.'); } },
          h('span.tenant-mark', { text: t.mark }), h('div', t.name, h('small', { text: t.plan })), i === 0 ? icon('check') : null);
      }));
    var notifPop = h('div.popover.mat-frost.is-thick#notifPop', { role: 'dialog', 'aria-label': 'Notifications', hidden: true },
      h('h2.eyebrow', { text: 'Notifications' }),
      [['Devis en attente de décision', 'Q-2026-014 · approbation manager requise'], ['Suivi autorisé à planifier', 'Contact accepté par le prospect le 16/12'], ['Appel transféré', 'Transfert vers un conseiller terminé']].map(function (n) {
        return h('button.menu-item', { type: 'button' }, icon('bell'), h('div', n[0], h('small', { text: n[1] })));
      }));
    var mePop = h('div.popover.mat-frost.is-thick#mePop', { role: 'menu', 'aria-label': 'Compte', hidden: true },
      h('div.menu-item', { role: 'presentation' }, h('span.avatar', { text: 'AV', 'aria-hidden': 'true' }), h('div', 'Amina V.', h('small', { text: 'Directrice commerciale · MFA active' }))),
      h('button.menu-item', { type: 'button', role: 'menuitem' }, icon('user'), 'Profil'),
      h('button.menu-item', { type: 'button', role: 'menuitem' }, icon('settings'), 'Préférences d’accessibilité'));
    [tenantPop, notifPop, mePop].forEach(function (p) { document.body.appendChild(p); p.addEventListener('keydown', function (e) { if (e.key === 'Escape') closePopover(); }); });
    tenantBtn.addEventListener('click', function () { openPopover(tenantPop, tenantBtn, 'left'); });
    bellBtn.addEventListener('click', function () { openPopover(notifPop, bellBtn, 'right'); });
    meBtn.addEventListener('click', function () { openPopover(mePop, meBtn, 'right'); });

    var palette = buildPalette(pageId);
    searchBtn.addEventListener('click', palette.open);

    // toasts
    toastHost = h('div.toasts', { 'aria-live': 'polite' });
    document.body.appendChild(toastHost);

    // mobile chrome (Option 05 — Curved Action): Accueil · Clients · [action] · Analyses · Profil
    var mTop = h('header.m-top', { class: dark ? 'mat-smoke' : 'mat-frost' },
      h('a.rail-logo', { href: 'index.html', 'aria-label': 'Selia — sommaire des aperçus' }, logo()),
      h('span.m-title', { text: opts.title || 'Selia' }),
      h('button.icon-btn', { type: 'button', 'aria-label': 'Rechercher', onclick: palette.open }, icon('search')),
      h('button.icon-btn', { type: 'button', 'aria-label': 'Notifications', onclick: function (e) { openPopover(notifPop, e.currentTarget, 'right'); } }, icon('bell')));
    var actionBtn = h('button.dock-action.mat-liquid.is-accent.flex-press', { type: 'button', 'aria-label': 'Créer ou démarrer', 'aria-expanded': 'false', 'aria-controls': 'mSheet' }, icon('plus'));
    function tab(id, href, label, ic) { return h('a', { href: href, 'aria-current': id === pageId ? 'page' : null, 'data-dock-tab': label }, icon(ic), h('span', { text: label })); }
    var dock = h('nav.dock', { 'aria-label': 'Navigation mobile' },
      tab('executive', 'executive.html', 'Accueil', 'home'), tab('crm', 'crm.html', 'Clients', 'users'),
      actionBtn,
      tab('intel', 'intelligence.html', 'Analyses', 'chart'), tab('profile', 'index.html#materials', 'Profil', 'user'));
    var sheet = h('div.sheet.mat-smoke.is-thick#mSheet', { role: 'dialog', 'aria-label': 'Créer ou démarrer', hidden: true },
      h('p.eyebrow.sheet-title', { text: 'Démarrer' }),
      h('div.sheet-grid',
        h('a', { href: 'voice-studio.html' }, icon('mic'), 'Studio vocal', h('small', { text: 'Agent client ou copilote' })),
        h('a', { href: 'live-call.html' }, icon('phone'), 'Appel en direct', h('small', { text: 'Poste de travail' })),
        h('a', { href: 'crm.html' }, icon('users'), 'Nouveau prospect', h('small', { text: 'Fiche CRM' })),
        h('a', { href: '#', 'data-action': 'quote' }, icon('doc'), 'Devis', h('small', { text: 'Soumis à approbation' }))));
    function setSheet(open) {
      actionBtn.setAttribute('aria-expanded', open ? 'true' : 'false');
      if (open) {
        sheet.hidden = false;
        if (gsap && !reducedMotion()) gsap.fromTo(sheet, { y: 24, opacity: 0, scale: .96, transformOrigin: '50% 100%' }, { y: 0, opacity: 1, scale: 1, duration: .34, ease: 'back.out(1.5)' });
        var f = sheet.querySelector('a'); if (f) f.focus();
      } else { sheet.hidden = true; actionBtn.focus(); }
    }
    actionBtn.addEventListener('click', function () { setSheet(sheet.hidden); });
    sheet.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') setSheet(false);
      if (e.key === 'Tab') {
        var f = sheet.querySelectorAll('a'); var first = f[0], last = f[f.length - 1];
        if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
        else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
      }
    });
    sheet.querySelector('[data-action="quote"]').addEventListener('click', function (e) { e.preventDefault(); setSheet(false); document.dispatchEvent(new CustomEvent('c08:quote')); });
    document.body.appendChild(mTop); document.body.appendChild(sheet); document.body.appendChild(dock);

    // GSAP page transitions for internal preview links
    document.addEventListener('click', function (e) {
      var a = e.target.closest && e.target.closest('a[href]');
      if (!a || e.defaultPrevented || e.ctrlKey || e.metaKey || e.shiftKey || a.target) return;
      var href = a.getAttribute('href');
      if (!href || href.charAt(0) === '#' || /^[a-z]+:/i.test(href) || href.indexOf('#') !== -1) return;
      e.preventDefault(); navigate(href);
    });

    // adaptive toolbar: thicker material once content scrolls beneath it
    var onScroll = function () { var s = window.scrollY > 8 ? 'true' : 'false'; toolbar.setAttribute('data-scrolled', s); mTop.setAttribute('data-scrolled', s); };
    window.addEventListener('scroll', onScroll, { passive: true }); onScroll();

    // approval-gated quote preview (human approval preserved)
    var qScrim = h('div.scrim', { hidden: true });
    var qDlg = h('div.dialog#quoteDlg', { role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': 'quoteTitle', hidden: true },
      h('p.eyebrow', { text: 'Action sensible · approbation requise' }),
      h('h2.h-2#quoteTitle', { text: 'Préparer un devis' }),
      h('p.muted', { text: 'Dans Selia, les prix, remises et taxes sont calculés par le service Devis, jamais par l’IA. Le devis reste en brouillon jusqu’à l’approbation d’un manager. Cet aperçu ne crée rien.' }),
      h('div.actions', h('button.btn.btn-ghost#quoteCancel', { type: 'button', text: 'Fermer' }), h('button.btn.btn-primary#quoteGo', { type: 'button', text: 'Ouvrir le générateur de devis' })));
    document.body.appendChild(qScrim); document.body.appendChild(qDlg);
    var qLast = null;
    function quoteClose() { qScrim.hidden = true; qDlg.hidden = true; if (qLast) qLast.focus(); }
    document.addEventListener('c08:quote', function () {
      qLast = document.activeElement; qScrim.hidden = false; qDlg.hidden = false; document.getElementById('quoteCancel').focus();
      if (gsap && !reducedMotion()) gsap.fromTo(qDlg, { opacity: 0, scale: .96 }, { opacity: 1, scale: 1, duration: .24, ease: 'back.out(1.5)' });
    });
    document.getElementById('quoteCancel').addEventListener('click', quoteClose);
    document.getElementById('quoteGo').addEventListener('click', function () { quoteClose(); toast('Aperçu uniquement', 'Le générateur de devis de production reste inchangé (quote_builder.html).'); });
    qScrim.addEventListener('click', quoteClose);
    qDlg.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') quoteClose();
      if (e.key === 'Tab') { var b = qDlg.querySelectorAll('button'); if (e.shiftKey && document.activeElement === b[0]) { e.preventDefault(); b[b.length - 1].focus(); } else if (!e.shiftKey && document.activeElement === b[b.length - 1]) { e.preventDefault(); b[0].focus(); } }
    });

    // entrance motion (gsap.matchMedia gates both preferences; reverted on pagehide)
    var mm = null;
    if (gsap && gsap.matchMedia) {
      // page scripts build their [data-reveal] sections right after mount(): run once they exist, before first paint
      Promise.resolve().then(function () {
        mm = gsap.matchMedia();
        mm.add({ full: '(prefers-reduced-motion: no-preference)', reduce: '(prefers-reduced-motion: reduce)' }, function (ctx) {
          var targets = Array.prototype.slice.call(document.querySelectorAll('[data-reveal]'));
          if (ctx.conditions.full) {
            gsap.from(toolbar, { y: -14, opacity: 0, duration: .45, ease: 'power3.out' });
            gsap.from(rail, { x: -14, opacity: 0, duration: .45, ease: 'power3.out' });
            if (targets.length) gsap.from(targets, { y: 16, opacity: 0, duration: .5, ease: 'power3.out', stagger: { amount: .32 }, delay: .05, clearProps: 'transform' });
          } else if (targets.length) {
            gsap.from(targets, { opacity: 0, duration: .15 });
          }
        });
      });
      window.addEventListener('pagehide', function () { if (mm) mm.revert(); });
    }

    return { toast: toast, palette: palette, navigate: navigate };
  }

  /* Segmented control with a sliding liquid thumb. */
  function segmented(host, options, onChange) {
    var thumb = h('span.seg-thumb', { 'aria-hidden': 'true' });
    host.classList.add('seg'); host.setAttribute('role', 'tablist');
    host.appendChild(thumb);
    var btns = options.map(function (o, i) {
      var b = h('button', { type: 'button', role: 'tab', 'aria-selected': i === 0 ? 'true' : 'false', text: o.label, 'data-value': o.value });
      b.addEventListener('click', function () { select(i); });
      b.addEventListener('keydown', function (e) {
        if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') { e.preventDefault(); var n = (i + (e.key === 'ArrowRight' ? 1 : -1) + btns.length) % btns.length; select(n); btns[n].focus(); }
      });
      host.appendChild(b); return b;
    });
    function place(i, animate) {
      var b = btns[i];
      var props = { x: b.offsetLeft - 0, width: b.offsetWidth };
      if (gsap && animate && !reducedMotion()) gsap.to(thumb, Object.assign({ duration: .38, ease: 'back.out(1.3)' }, props));
      else { thumb.style.transform = 'translateX(' + props.x + 'px)'; thumb.style.width = props.width + 'px'; }
    }
    function select(i) {
      btns.forEach(function (b, j) { b.setAttribute('aria-selected', j === i ? 'true' : 'false'); b.tabIndex = j === i ? 0 : -1; });
      place(i, true);
      if (onChange) onChange(options[i].value);
    }
    btns.forEach(function (b, j) { b.tabIndex = j === 0 ? 0 : -1; });
    requestAnimationFrame(function () { place(0, false); });
    window.addEventListener('resize', function () { var i = btns.findIndex(function (b) { return b.getAttribute('aria-selected') === 'true'; }); place(Math.max(0, i), false); });
    return { select: select };
  }

  /* Temperature badge: glyph + text label + colour (never colour alone). */
  function temp(kind) {
    var map = { hot: ['CHAUD', 'M12 3c1 4 5 5.5 5 10a5 5 0 0 1-10 0c0-2.5 1.5-3.5 2-6 1 1 1.5 2 1.5 3 1-2 1.5-4.5 1.5-7Z'], warm: ['TIÈDE', 'M12 4a8 8 0 1 0 0 16Z M12 4a8 8 0 0 1 0 16'], cold: ['FROID', 'M12 4a8 8 0 1 0 0 16 8 8 0 0 0 0-16Z'], nurture: ['À NOURRIR', 'M5 19c0-8 6-13 14-14-1 8-6 14-14 14Z M5 19l7-7'], optout: ['OPPOSÉ', 'M12 4a8 8 0 1 0 0 16 8 8 0 0 0 0-16Z M6.5 6.5l11 11'] };
    var m = map[kind] || map.cold;
    var svg = document.createElementNS(SVGNS, 'svg');
    svg.setAttribute('viewBox', '0 0 24 24'); svg.setAttribute('aria-hidden', 'true');
    m[1].split(' M').forEach(function (d, i) {
      var p = document.createElementNS(SVGNS, 'path'); p.setAttribute('d', (i ? 'M' : '') + d);
      var filled = kind === 'hot' || (kind === 'warm' && i === 0);
      p.setAttribute('fill', filled ? 'currentColor' : 'none'); p.setAttribute('stroke', 'currentColor'); p.setAttribute('stroke-width', '2');
      svg.appendChild(p);
    });
    return h('span.temp.temp--' + kind, svg, m[0]);
  }

  function prov(kind) {
    var labels = { observed: 'Observé', heuristic: 'Score heuristique', model: 'Sortie de modèle', synthetic: 'Synthétique' };
    return h('span.prov.prov--' + kind, { text: labels[kind] });
  }

  window.C08 = { h: h, icon: icon, logo: logo, mount: mount, segmented: segmented, temp: temp, prov: prov, reducedMotion: reducedMotion };
})();
