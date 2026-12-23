/**
 * SELIA — application shell (owner-approved C08 design, 2026-12-17: Carbon / Lime, twisted S-ribbon mark).
 * Renders, on every authenticated page:
 *   - the floating Carbon rail (mark, main navigation with labels on hover/focus, "Plus de modules" panel, settings, account);
 *   - the frosted-glass toolbar (command palette trigger — Ctrl/Cmd+K —, notifications, account menu);
 *   - on phones: the Option 05 "Curved Action" dock, in this exact order:
 *     Accueil · Clients · central + (curved notch) · Analyses · Profil, and the "Créer rapidement" sheet.
 * Identity comes from the authenticated session (F-20) - never hardcoded. No inline
 * handlers or styles (strict CSP); all text is escaped.
 */
(function () {
  'use strict';

  const sessionUser = (window.SalesApi && window.SalesApi.user()) || null;
  const ROLE_LABELS = {
    super_admin: 'Super administrateur', tenant_admin: 'Administrateur', sales_manager: 'Responsable commercial',
    sales_rep: 'Commercial', sales_representative: 'Commercial', inventory_manager: 'Gestionnaire stock',
    support_agent: 'Agent support', customer: 'Client'
  };
  const fullName = sessionUser ? (sessionUser.fullName || sessionUser.email || '') : '';
  const words = fullName.split(/[\s@.]+/).filter(Boolean);
  const AppState = {
    tenantId: sessionUser ? sessionUser.tenantId : '',
    currentUser: {
      name: fullName,
      firstName: words[0] || '',
      shortName: words.length > 1 ? words[0] + ' ' + words[1][0].toUpperCase() + '.' : (words[0] || ''),
      initials: words.slice(0, 2).map(w => w[0].toUpperCase()).join(''),
      email: sessionUser ? sessionUser.email : '',
      role: sessionUser ? (ROLE_LABELS[(sessionUser.roles || [])[0]] || (sessionUser.roles || [])[0] || '') : ''
    }
  };

  const esc = (v) => String(v == null ? '' : v).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const ICON = (d, size) => '<svg width="' + (size || 18) + '" height="' + (size || 18) + '" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + d + '</svg>';
  const I = {
    home: '<path d="M3 10.5 12 3l9 7.5V20a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z"/>',
    users: '<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20c.6-3.4 3.3-5.5 6.5-5.5s5.9 2.1 6.5 5.5"/><path d="M16 4.6a3.5 3.5 0 0 1 0 6.8M18 14.8c1.9.7 3.2 2.5 3.5 5.2"/>',
    target: '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><path d="M12 12l7-7M16 5h3v3"/>',
    doc: '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5M9 13h6M9 17h6"/>',
    cart: '<circle cx="9" cy="20" r="1.4"/><circle cx="18" cy="20" r="1.4"/><path d="M2 3h3l2.4 11.2a2 2 0 0 0 2 1.6h8.2a2 2 0 0 0 2-1.5L21 7H6"/>',
    calendar: '<rect x="3" y="5" width="18" height="16" rx="2.5"/><path d="M8 3v4M16 3v4M3 10h18"/>',
    chat: '<path d="M21 12a8 8 0 0 1-11.6 7.1L4 20.5l1.4-4.6A8 8 0 1 1 21 12z"/>',
    chart: '<path d="M6 20V12M12 20V6M18 20v-9"/>',
    settings: '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"/>',
    grid: '<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>',
    sparkle: '<path d="M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8z"/><path d="M19 15l.7 2 2 .7-2 .7-.7 2-.7-2-2-.7 2-.7z"/>',
    bell: '<path d="M18 9a6 6 0 0 0-12 0c0 7-3 8.5-3 8.5h18S18 16 18 9"/><path d="M13.7 21a2 2 0 0 1-3.4 0"/>',
    search: '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>',
    chevron: '<path d="m6 9 6 6 6-6"/>',
    user: '<circle cx="12" cy="8" r="4"/><path d="M4 21c.8-4 4-6 8-6s7.2 2 8 6"/>',
    plus: '<path d="M12 5v14M5 12h14"/>',
    logout: '<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4M16 17l5-5-5-5M21 12H9"/>',
    userPlus: '<circle cx="9" cy="8" r="4"/><path d="M2 21c.7-4 3.6-6 7-6 1.6 0 3 .4 4.2 1.2M19 14v6M16 17h6"/>',
    arrow: '<path d="M5 12h14M13 6l6 6-6 6"/>',
    mic: '<rect x="9" y="2" width="6" height="12" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v4"/>',
    volume: '<path d="M4 9v6h4l5 4V5L8 9z"/><path d="M16.5 8.5a5 5 0 0 1 0 7M19 6a8.5 8.5 0 0 1 0 12"/>',
    pause: '<rect x="6" y="5" width="4" height="14" rx="1"/><rect x="14" y="5" width="4" height="14" rx="1"/>',
    handoff: '<circle cx="8" cy="8" r="3.5"/><path d="M2 20c.5-3.3 3-5.5 6-5.5 1.6 0 3 .6 4 1.6"/><path d="M15 12h7M19 9l3 3-3 3"/>',
    filter: '<path d="M3 5h18l-7 8.5V20l-4-2v-4.5z"/>'
  };

  // Permission that each page's own API requires (control 05). Entries the user cannot open are left out; the server
  // still decides. tests/security/test_control05_menu_permissions.py checks this list against the real routes.
  const PAGE_PERMISSIONS = {
    'analytics_dashboard.html': 'analytics:read', 'ai_operations_dashboard.html': 'observability:read',
    'voice_observability.html': 'observability:read', 'workflow_reliability_dashboard.html': 'observability:read',
    'release_console.html': 'observability:read', 'saas_admin_dashboard.html': 'tenant:read',
    'approvals.html': 'quotes:approve', 'procurement.html': 'procurement:read', 'workflows.html': 'workflows:read',
    'notifications.html': 'notifications:manage', 'integrations.html': 'integrations:manage', 'voice_copilot.html': 'voice:copilot'
  };
  const canOpen = (href) => {
    const permission = PAGE_PERMISSIONS[href.split(/[?#]/)[0]];
    return !permission || !window.SalesApi || !window.SalesApi.can || window.SalesApi.can(permission);
  };
  const allowed = (entries) => entries.filter(([href]) => canOpen(href));

  // Main navigation (design) + the platform's other modules, folded under "Plus".
  const MAIN_NAV = allowed([
    ['index.html', 'Tableau de bord', I.home],
    ['clients.html', 'Clients', I.users],
    ['pipeline.html', 'Opportunités', I.target],
    ['quotes.html', 'Devis', I.doc],
    ['orders.html', 'Commandes', I.cart],
    ['schedule.html', 'Rendez-vous', I.calendar],
    ['inbox.html', 'Conversations', I.chat],
    ['analytics_dashboard.html', 'Analyses', I.chart]
  ]);
  const MORE_NAV = allowed([
    ['invoices.html', 'Factures'], ['catalog.html', 'Catalogue produits'], ['approvals.html', 'Approbations'],
    ['checkout.html', 'Paiements'], ['inventory.html', 'Stock & entrepôts'], ['procurement.html', 'Achats & fournisseurs'],
    ['logistics.html', 'Logistique'], ['support.html', 'Support & SAV'], ['agent_workspace.html', 'Espace agents IA'],
    ['voice_agent.html', 'Agent vocal client'], ['voice_copilot.html', 'Copilote vocal'], ['ai_governance.html', 'Gouvernance IA'],
    ['ai_operations_dashboard.html', 'Opérations IA'], ['voice_observability.html', 'Observabilité vocale'],
    ['mlops_lab.html', 'MLOps & Intelligence Prédictive'],
    ['workflows.html', 'Workflows'], ['workflow_reliability_dashboard.html', 'Fiabilité & alertes'],
    ['notifications.html', 'Notifications'], ['integrations.html', 'Intégrations'],
    ['saas_admin_dashboard.html', 'Abonnement & quotas'], ['release_console.html', 'État de la plateforme']
  ]);
  // Fourth dock tab for roles that cannot open Analyses, so the dock keeps its approved five columns.
  const DOCK_FALLBACK = ['quotes.html', 'Devis', I.doc];
  // Pages that belong to a main entry for highlighting purposes.
  const ALIASES = { 'quote_builder.html': 'quotes.html', 'quote_view.html': 'quotes.html' };

  const QUICK_CREATE = [
    ['clients.html#nouveau', 'Client', I.userPlus],
    ['pipeline.html#nouveau', 'Opportunité', I.target],
    ['quote_builder.html', 'Devis', I.doc],
    ['orders.html', 'Commande', I.cart],
    ['schedule.html#nouveau', 'Rendez-vous', I.calendar],
    ['agent_workspace.html', 'Assistant IA', I.sparkle]
  ];

  let openModules = null;
  const currentPage = () => {
    const p = window.location.pathname.split('/').pop() || 'index.html';
    return ALIASES[p] || p;
  };

  // Owner-approved twisted S-ribbon (2026-12-17): two lobes thinning to a hairline twist; Lime front face, Soft Lime back
  // face, Carbon tile. Same geometry as c08/assets/selia-mark.svg. `bare` drops the tile and crops to the mark (dark rail).
  const MARK_UPPER = 'M43.25 14.78 A12.99 11.6 0 1 0 32 32.18 L32 30.98 A7.06 6.3 0 1 1 38.11 21.53 Z';
  const MARK_LOWER = 'M20.75 49.22 A12.99 11.6 0 1 0 32 31.82 L32 33.02 A7.06 6.3 0 1 1 25.89 42.47 Z';
  function markSvg(size, bare) {
    const s = size || 30;
    return '<svg class="selia-mark" data-logo="s-ribbon" width="' + s + '" height="' + s + '" viewBox="' + (bare ? '9.5 9.5 45 45' : '0 0 64 64') + '" aria-hidden="true">' +
      (bare ? '' : '<rect width="64" height="64" rx="16" fill="#0B0B0B"/>') +
      '<path d="' + MARK_UPPER + '" fill="#C5F536"/><path d="' + MARK_LOWER + '" fill="#DFFF9A"/></svg>';
  }
  function logoMarkup(size) {
    return '<span class="selia-logo">' + markSvg(size || 30) + '<span class="selia-wordmark">Selia</span></span>';
  }

  function renderNav() {
    const host = document.querySelector('[data-app-nav]');
    if (!host) return;
    const cur = currentPage();
    const item = ([href, label, icon]) => {
      const active = href === cur;
      return '<li><a href="' + href + '" class="rail-item"' + (active ? ' aria-current="page"' : '') + '>' + ICON(icon || I.grid, 20) +
        '<span class="rail-label" aria-hidden="true">' + esc(label) + '</span><span class="visually-hidden">' + esc(label) + '</span></a></li>';
    };
    const moreActive = MORE_NAV.some(([h]) => h === cur);
    host.innerHTML =
      '<a class="rail-logo" href="index.html" aria-label="Selia — accueil">' + markSvg(34, true) + '</a>' +
      '<nav class="selia-nav" aria-label="Navigation principale"><ul class="rail-list">' + MAIN_NAV.map(item).join('') +
      '<li><button type="button" class="rail-item" id="modulesBtn" aria-haspopup="true" aria-expanded="false" aria-controls="modulesPanel"' +
      (moreActive ? ' data-active="true"' : '') + '>' + ICON(I.grid, 20) + '<span class="rail-label" aria-hidden="true">Plus de modules</span>' +
      '<span class="visually-hidden">Plus de modules</span></button></li></ul></nav>' +
      '<div class="rail-spacer"></div><div class="rail-sep"></div>' +
      '<ul class="rail-list">' + item(['profile.html', 'Paramètres', I.settings]) +
      '<li><button type="button" class="rail-item" data-account-trigger aria-haspopup="true" aria-expanded="false"><span class="user-avatar" aria-hidden="true">' +
      esc(AppState.currentUser.initials) + '</span><span class="rail-label" aria-hidden="true">' + esc(AppState.currentUser.name || 'Compte') +
      '</span><span class="visually-hidden">Compte : ' + esc(AppState.currentUser.name) + '</span></button></li></ul>';

    const panel = document.createElement('div');
    panel.id = 'modulesPanel';
    panel.className = 'modules-panel mat-frost is-thick';
    panel.setAttribute('role', 'dialog');
    panel.setAttribute('aria-label', 'Tous les modules');
    panel.hidden = true;
    const link = ([href, label]) => '<li><a href="' + href + '"' + (href === cur ? ' aria-current="page"' : '') + '>' + esc(label) + '</a></li>';
    panel.innerHTML = '<h2>Modules</h2><ul>' + MORE_NAV.map(link).join('') + '</ul>';
    document.body.appendChild(panel);
    const btn = document.getElementById('modulesBtn');
    const close = (focusBack) => { if (panel.hidden) return; panel.hidden = true; btn.setAttribute('aria-expanded', 'false'); if (focusBack) btn.focus(); };
    btn.addEventListener('click', (e) => {
      e.stopPropagation();
      if (!panel.hidden) { close(false); return; }
      document.querySelectorAll('.shell-popover').forEach(p => { p.hidden = true; });
      panel.hidden = false; btn.setAttribute('aria-expanded', 'true');
      const first = panel.querySelector('a'); if (first) first.focus();
    });
    document.addEventListener('click', (e) => { if (!panel.hidden && !panel.contains(e.target)) close(false); });
    document.addEventListener('keydown', (e) => { if (e.key === 'Escape') close(true); });
    openModules = () => btn.click();
  }

  function pageTitle() {
    const t = document.title.split(/\s+[—-]\s+/);
    return t.length > 1 ? t.slice(1).join(' — ') : 'Selia';
  }

  function renderTopbar() {
    const bar = document.querySelector('header.topbar');
    if (!bar) return;
    bar.classList.add('mat-frost', 'is-thick', 'adaptive');
    bar.innerHTML =
      '<a class="topbar-brand" href="index.html" aria-label="Selia — accueil">' + markSvg(32) + '</a>' +
      '<span class="topbar-title">' + esc(pageTitle()) + '</span>' +
      '<button type="button" class="search-trigger" id="paletteTrigger" aria-haspopup="dialog" aria-label="Rechercher ou lancer une action (Ctrl+K)">' +
      ICON(I.search, 16) + '<span>Rechercher un module ou lancer une action</span><kbd>Ctrl K</kbd></button>' +
      '<div class="topbar-actions">' +
        '<button type="button" class="icon-btn" id="notifBtn" aria-label="Notifications" aria-haspopup="true">' + ICON(I.bell, 19) + '<span class="notif-dot" hidden></span></button>' +
        '<button type="button" class="user-topbar-pill" id="accountBtn" data-account-trigger aria-haspopup="true" aria-expanded="false"><span class="user-avatar">' + esc(AppState.currentUser.initials) +
        '</span><span class="user-short">' + esc(AppState.currentUser.shortName) + '</span>' + ICON(I.chevron, 15) + '</button>' +
      '</div>';
    const onScroll = () => bar.setAttribute('data-scrolled', window.scrollY > 8 ? 'true' : 'false');
    window.addEventListener('scroll', onScroll, { passive: true });
    onScroll();
  }

  // Command palette (combobox + listbox): navigation to every module and quick-create actions. It only navigates;
  // every action it opens is the page's own form, so authorization and approvals stay with the backend.
  function setupPalette() {
    const trigger = document.getElementById('paletteTrigger');
    if (!trigger) return;
    const norm = (v) => String(v).normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
    const ITEMS = [].concat(
      MAIN_NAV.map(([href, label, icon]) => ({ group: 'Navigation', label: label, href: href, icon: icon })),
      MORE_NAV.map(([href, label]) => ({ group: 'Modules', label: label, href: href, icon: I.grid })),
      [{ group: 'Navigation', label: 'Profil et paramètres', href: 'profile.html', icon: I.settings }],
      QUICK_CREATE.map(([href, label, icon]) => ({ group: 'Créer', label: 'Créer : ' + label, href: href, icon: icon })));
    const scrim = document.createElement('div');
    scrim.className = 'palette-scrim'; scrim.hidden = true;
    const dlg = document.createElement('div');
    dlg.className = 'palette mat-frost is-thick'; dlg.hidden = true;
    dlg.setAttribute('role', 'dialog'); dlg.setAttribute('aria-modal', 'true'); dlg.setAttribute('aria-label', 'Palette de commandes');
    dlg.innerHTML = '<div class="palette-input">' + ICON(I.search, 18) +
      '<input type="text" id="paletteInput" role="combobox" aria-expanded="true" aria-controls="paletteList" aria-autocomplete="list" ' +
      'autocomplete="off" spellcheck="false" placeholder="Rechercher un module, créer un devis, un client…" aria-label="Rechercher ou lancer une action"></div>' +
      '<ul class="palette-list" id="paletteList" role="listbox" aria-label="Résultats"></ul>' +
      '<div class="palette-foot"><span><kbd>↑</kbd> <kbd>↓</kbd> naviguer</span><span><kbd>Entrée</kbd> ouvrir</span><span><kbd>Échap</kbd> fermer</span></div>';
    document.body.appendChild(scrim); document.body.appendChild(dlg);
    const input = dlg.querySelector('input');
    const list = dlg.querySelector('ul');
    let shown = [], active = 0, lastFocus = null;

    function render() {
      const q = norm(input.value.trim());
      shown = ITEMS.filter(it => !q || norm(it.label + ' ' + it.group).includes(q));
      if (q) shown.push({ group: 'Recherche', label: 'Rechercher « ' + input.value.trim() + ' » dans les clients', href: 'clients.html?q=' + encodeURIComponent(input.value.trim()), icon: I.users });
      active = Math.min(active, Math.max(0, shown.length - 1));
      let html = '', group = '';
      shown.forEach((it, i) => {
        if (it.group !== group) { group = it.group; html += '<li class="group" role="presentation">' + esc(group) + '</li>'; }
        html += '<li role="option" id="pal-' + i + '" data-index="' + i + '" aria-selected="' + (i === active) + '">' + ICON(it.icon, 18) + '<span>' + esc(it.label) + '</span></li>';
      });
      list.innerHTML = html || '<li class="palette-empty" role="presentation">Aucun résultat.</li>';
      input.setAttribute('aria-activedescendant', shown.length ? 'pal-' + active : '');
      const sel = list.querySelector('[aria-selected="true"]'); if (sel) sel.scrollIntoView({ block: 'nearest' });
    }
    function open() {
      lastFocus = document.activeElement;
      document.querySelectorAll('.shell-popover').forEach(p => { p.hidden = true; });
      scrim.hidden = false; dlg.hidden = false; input.value = ''; active = 0; render(); input.focus();
      document.dispatchEvent(new CustomEvent('selia:palette-open', { detail: { palette: dlg } }));
    }
    function close() {
      if (dlg.hidden) return;
      scrim.hidden = true; dlg.hidden = true;
      if (lastFocus && lastFocus.focus) lastFocus.focus();
    }
    function go(i) { const it = shown[i]; if (it) window.location.href = it.href; }
    trigger.addEventListener('click', open);
    scrim.addEventListener('click', close);
    input.addEventListener('input', () => { active = 0; render(); });
    input.addEventListener('keydown', (e) => {
      if (e.key === 'ArrowDown') { e.preventDefault(); active = Math.min(active + 1, shown.length - 1); render(); }
      else if (e.key === 'ArrowUp') { e.preventDefault(); active = Math.max(active - 1, 0); render(); }
      else if (e.key === 'Enter') { e.preventDefault(); go(active); }
      else if (e.key === 'Escape') { e.preventDefault(); close(); }
      else if (e.key === 'Tab') { e.preventDefault(); }
    });
    list.addEventListener('click', (e) => { const li = e.target.closest('[role="option"]'); if (li) go(Number(li.getAttribute('data-index'))); });
    document.addEventListener('keydown', (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); if (dlg.hidden) open(); else close(); }
    });
  }

  function renderMobileChrome() {
    if (!document.querySelector('.app-container') || document.querySelector('.bottom-nav')) return;
    const cur = currentPage();
    const tab = (href, label, icon) => '<a href="' + href + '" class="bottom-nav-item' + (href === cur ? ' active' : '') + '"' +
      (href === cur ? ' aria-current="page"' : '') + ' data-dock-tab><span class="icon">' + ICON(icon, 22) + '</span><span>' + esc(label) + '</span></a>';
    const nav = document.createElement('nav');
    nav.className = 'bottom-nav';
    nav.setAttribute('aria-label', 'Navigation mobile');
    nav.innerHTML = tab('index.html', 'Accueil', I.home) + tab('clients.html', 'Clients', I.users) +
      '<button type="button" class="fab mat-liquid is-accent" id="fabCreate" aria-label="Créer rapidement" aria-haspopup="dialog" aria-expanded="false" aria-controls="quickCreateSheet">' + ICON(I.plus, 26) + '</button>' +
      (canOpen('analytics_dashboard.html') ? tab('analytics_dashboard.html', 'Analyses', I.chart) : tab(...DOCK_FALLBACK)) + tab('profile.html', 'Profil', I.user);
    document.body.appendChild(nav);

    const sheet = document.createElement('div');
    sheet.className = 'sheet-backdrop';
    sheet.hidden = true;
    sheet.innerHTML = '<div class="sheet" id="quickCreateSheet" role="dialog" aria-modal="true" aria-labelledby="sheetTitle"><span class="sheet-handle" aria-hidden="true"></span>' +
      '<h2 id="sheetTitle">Créer rapidement</h2><div class="sheet-grid">' +
      QUICK_CREATE.map(([href, label, icon]) => '<a href="' + href + '" class="sheet-action"><span class="sheet-icon">' + ICON(icon, 24) + '</span>' + esc(label) + '</a>').join('') +
      '</div></div>';
    document.body.appendChild(sheet);
    const fab = document.getElementById('fabCreate');
    const open = () => {
      sheet.hidden = false; document.body.classList.add('sheet-open'); fab.setAttribute('aria-expanded', 'true');
      sheet.querySelector('.sheet-action').focus();
      document.dispatchEvent(new CustomEvent('selia:sheet-open', { detail: { sheet: sheet.querySelector('.sheet') } }));
    };
    const close = () => {
      if (sheet.hidden) return;
      sheet.hidden = true; document.body.classList.remove('sheet-open'); fab.setAttribute('aria-expanded', 'false'); fab.focus();
    };
    fab.addEventListener('click', () => { if (sheet.hidden) open(); else close(); });
    // Keep keyboard focus inside the open sheet (modal dialog).
    sheet.addEventListener('keydown', (e) => {
      if (e.key !== 'Tab') return;
      const items = Array.from(sheet.querySelectorAll('a,button'));
      const first = items[0], last = items[items.length - 1];
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
    });
    sheet.addEventListener('click', (e) => { if (e.target === sheet) close(); });
    document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && !sheet.hidden) close(); });
  }

  function popover(anchor, id, buildHtml) {
    let panel = document.getElementById(id);
    const isOpen = panel && !panel.hidden;
    document.querySelectorAll('.shell-popover').forEach(p => { p.hidden = true; });
    if (isOpen) return null;
    if (!panel) {
      panel = document.createElement('div');
      panel.id = id;
      panel.className = 'shell-popover mat-frost is-thick';
      document.body.appendChild(panel);
    }
    panel.innerHTML = buildHtml();
    const r = anchor.getBoundingClientRect();
    panel.style.top = (r.bottom + 8) + 'px';
    panel.style.right = Math.max(12, document.documentElement.clientWidth - r.right) + 'px';
    panel.hidden = false;
    return panel;
  }

  function setupMenus() {
    const notifBtn = document.getElementById('notifBtn');
    if (notifBtn) {
      notifBtn.addEventListener('click', async (e) => {
        e.stopPropagation();
        const panel = popover(notifBtn, 'notifPanel', () =>
          '<div class="popover-head"><strong>Notifications</strong></div><div class="popover-body" data-notif-body><p class="popover-empty">Chargement…</p></div>');
        if (!panel || !window.SalesViews) return;
        const res = await window.SalesViews.getJson('/api/v1/notifications/history?limit=8');
        const body = panel.querySelector('[data-notif-body]');
        const items = res.ok ? (Array.isArray(res.data) ? res.data : (res.data && res.data.items) || []) : [];
        body.innerHTML = items.length
          ? items.slice(0, 8).map(n => '<div class="popover-item"><strong>' + esc(n.subject || n.template_key || n.channel || 'Notification') +
            '</strong><span>' + esc(window.SalesViews.date(n.created_at || n.sent_at)) + '</span></div>').join('')
          : '<p class="popover-empty">' + (res.ok ? 'Aucune notification.' : 'Notifications indisponibles.') + '</p>';
      });
    }
    document.querySelectorAll('[data-account-trigger]').forEach((accountBtn) => {
      accountBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        const panel = popover(accountBtn, 'accountPanel', () =>
          '<div class="popover-head"><strong>' + esc(AppState.currentUser.name) + '</strong><span>' + esc(AppState.currentUser.email) + '</span></div>' +
          '<a class="popover-link" href="profile.html">' + ICON(I.user, 16) + 'Mon profil</a>' +
          '<a class="popover-link" href="profile.html#securite">' + ICON(I.settings, 16) + 'Paramètres</a>' +
          '<button type="button" class="popover-link popover-link--danger" data-shell-logout>' + ICON(I.logout, 16) + 'Se déconnecter</button>');
        accountBtn.setAttribute('aria-expanded', panel ? 'true' : 'false');
        if (panel && accountBtn.closest('.sidebar')) { const r = accountBtn.getBoundingClientRect(); panel.style.top = 'auto'; panel.style.bottom = Math.max(12, window.innerHeight - r.bottom) + 'px'; panel.style.right = 'auto'; panel.style.left = (r.right + 14) + 'px'; }
      });
    });
    document.addEventListener('click', (e) => {
      if (e.target.closest('[data-shell-logout]')) { window.SalesApi && window.SalesApi.logout(); return; }
      if (!e.target.closest('.shell-popover')) document.querySelectorAll('.shell-popover').forEach(p => { p.hidden = true; });
    });
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') document.querySelectorAll('.shell-popover').forEach(p => { p.hidden = true; });
    });
  }

  function renderIdentity() {
    const greeting = document.getElementById('greetingTitle');
    if (greeting) greeting.textContent = AppState.currentUser.firstName ? 'Bonjour ' + AppState.currentUser.firstName : 'Bonjour';
  }

  // Declarative icons (<button data-icon="plus">) and modal dismissal for every page.
  function setupDeclarativeUi() {
    document.querySelectorAll('[data-icon]').forEach(el => {
      if (el.querySelector('svg')) return;
      el.insertAdjacentHTML('afterbegin', ICON(I[el.getAttribute('data-icon')] || I.plus, 16));
    });
    document.querySelectorAll('.content-wrapper a[href]').forEach(a => { if (!canOpen(a.getAttribute('href'))) a.hidden = true; });
    document.addEventListener('click', (e) => {
      const closer = e.target.closest('[data-close-modal]');
      if (closer) { closer.closest('.modal-backdrop').hidden = true; return; }
      if (e.target.classList && e.target.classList.contains('modal-backdrop')) e.target.hidden = true;
    });
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') document.querySelectorAll('.modal-backdrop').forEach(m => { m.hidden = true; });
    });
  }

  function showToast(message) {
    let toast = document.getElementById('salesAiToast');
    if (!toast) {
      toast = document.createElement('div');
      toast.id = 'salesAiToast';
      toast.className = 'toast';
      toast.setAttribute('role', 'status');
      document.body.appendChild(toast);
    }
    toast.textContent = message;
    toast.classList.add('toast--visible');
    clearTimeout(showToast.t);
    showToast.t = setTimeout(() => toast.classList.remove('toast--visible'), 3200);
  }

  function addSkipLink() {
    const main = document.querySelector('main, .content-wrapper');
    if (!main || document.querySelector('.skip-link')) return;
    if (!main.id) main.id = 'contenu';
    const a = document.createElement('a');
    a.className = 'skip-link'; a.href = '#' + main.id; a.textContent = 'Aller au contenu';
    document.body.insertBefore(a, document.body.firstChild);
  }

  document.addEventListener('DOMContentLoaded', () => {
    addSkipLink();
    renderNav();
    renderTopbar();
    renderMobileChrome();
    renderIdentity();
    setupMenus();
    setupPalette();
    setupDeclarativeUi();
  });

  window.SalesAI = { state: AppState, showToast: showToast, openModal: (id) => { const m = document.getElementById(id); if (m) { m.hidden = false; const f = m.querySelector('input,select,textarea,button'); if (f) f.focus(); } }, icon: (name, size) => ICON(I[name] || I.grid, size), logo: logoMarkup, mark: markSvg, openModules: () => openModules && openModules() };
})();
