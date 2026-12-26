/* Selia — flagship screen helpers (ported from the approved /app/c08/ previews, production data only).
 *  - h(): tiny DOM builder; every text goes through textContent (no HTML injection).
 *  - prov(): provenance badge — Observé / Score heuristique / Sortie de modèle (shape + text, never colour alone).
 *  - temp(): prospect temperature badge — glyph + text label + colour.
 *  - area(), bars(): dependency-free SVG charts, each with a visually hidden data table for screen readers.
 * Colour rules: Carbon marks on light, Lime only as a fill (never as a thin line or text on light). Series are
 * told apart by line style (solid = observed, dashed = model output) and by direct labels, so the charts stay
 * readable for colour-blind users and in grayscale. */
(function (root) {
  'use strict';
  const SVGNS = 'http://www.w3.org/2000/svg';

  function h(spec) {
    const m = String(spec).match(/^([a-z0-9]+)((?:[.#][\w-]+)*)$/i);
    const el = document.createElement(m ? m[1] : 'div');
    if (m && m[2]) m[2].replace(/([.#])([\w-]+)/g, (_, k, v) => { if (k === '.') el.classList.add(v); else el.id = v; });
    for (let i = 1; i < arguments.length; i++) append(el, arguments[i]);
    return el;
  }
  function append(el, a) {
    if (a == null || a === false) return;
    if (Array.isArray(a)) { a.forEach(x => append(el, x)); return; }
    if (a instanceof Node) { el.appendChild(a); return; }
    if (typeof a === 'object') {
      Object.keys(a).forEach(k => {
        const v = a[k];
        if (v == null || v === false) return;
        if (k === 'text') el.textContent = v;
        else if (k === 'class') String(v).split(/\s+/).filter(Boolean).forEach(c => el.classList.add(c));
        else if (k.indexOf('on') === 0 && typeof v === 'function') el.addEventListener(k.slice(2), v);
        else el.setAttribute(k, v === true ? '' : String(v));
      });
      return;
    }
    el.appendChild(document.createTextNode(String(a)));
  }
  function svg(tag, attrs) { const e = document.createElementNS(SVGNS, tag); Object.keys(attrs || {}).forEach(k => e.setAttribute(k, attrs[k])); return e; }

  const PROV = { observed: 'Observé', heuristic: 'Score heuristique', model: 'Sortie de modèle' };
  const PROV_HELP = {
    observed: 'Donnée enregistrée dans Selia (commandes, devis, comptes).',
    heuristic: 'Classement calculé par des règles explicites, pas une probabilité.',
    model: 'Prévision statistique indicative ; jamais une décision commerciale.'
  };
  function prov(kind) { return h('span.prov.prov--' + kind, { text: PROV[kind], title: PROV_HELP[kind] }); }

  /* Temperature from the lead qualification score (0-100, written by post-call qualification) with the default
     playbook thresholds (HOT >= 70, WARM >= 45). A lead still NEW has not been evaluated: "Non évalué". */
  const TEMP = {
    hot: ['CHAUD', 'M12 3c1 4 5 5.5 5 10a5 5 0 0 1-10 0c0-2.5 1.5-3.5 2-6 1 1 1.5 2 1.5 3 1-2 1.5-4.5 1.5-7Z', true],
    warm: ['TIÈDE', 'M12 4a8 8 0 1 0 0 16Z|M12 4a8 8 0 0 1 0 16', 'half'],
    cold: ['FROID', 'M12 4a8 8 0 1 0 0 16 8 8 0 0 0 0-16Z', false],
    unrated: ['NON ÉVALUÉ', 'M12 4a8 8 0 1 0 0 16 8 8 0 0 0 0-16Z|M9.5 10a2.5 2.5 0 1 1 3.5 2.3c-.6.3-1 .8-1 1.5|M12 17h.01', false],
    optout: ['DISQUALIFIÉ', 'M12 4a8 8 0 1 0 0 16 8 8 0 0 0 0-16Z|M6.5 6.5l11 11', false]
  };
  const HOT_MIN = 70, WARM_MIN = 45;
  function tempOf(lead) {
    if (!lead) return 'unrated';
    const st = String(lead.status || '').toUpperCase();
    if (st === 'DISQUALIFIED' || st === 'LOST') return 'optout';
    if (st === 'NEW' || lead.score == null) return 'unrated';
    return lead.score >= HOT_MIN ? 'hot' : lead.score >= WARM_MIN ? 'warm' : 'cold';
  }
  function temp(kind) {
    const m = TEMP[kind] || TEMP.unrated;
    const icon = svg('svg', { viewBox: '0 0 24 24', 'aria-hidden': 'true' });
    m[1].split('|').forEach((d, i) => {
      const filled = m[2] === true || (m[2] === 'half' && i === 0);
      icon.appendChild(svg('path', { d: d, fill: filled ? 'currentColor' : 'none', stroke: 'currentColor', 'stroke-width': '2', 'stroke-linecap': 'round' }));
    });
    return h('span.temp.temp--' + kind, icon, m[0]);
  }

  function state(kind, title, text) {
    return h('p.fx-state' + (kind === 'error' || kind === 'restricted' ? '.fx-state--' + kind : ''), { role: kind === 'error' ? 'alert' : 'status' }, h('span', h('strong', { text: title }), text || ''));
  }

  /** A failed read: a refusal (403) says "Accès restreint" and is not styled as a fault; anything else is an error. */
  function failure(res, title) {
    if (res && res.status === 403) return state('restricted', 'Accès restreint', 'Votre rôle ne permet pas de consulter ces données.');
    return state('error', title, res ? root.SalesViews.errorText(res) : '');
  }

  function srTable(caption, head, rows) {
    // tables ignore width:1px, so the visually-hidden wrapper is a div
    return h('div.visually-hidden', h('table', h('caption', { text: caption }),
      h('thead', h('tr', head.map(c => h('th', { scope: 'col', text: c })))),
      h('tbody', rows.map(r => h('tr', r.map((c, i) => i ? h('td', { text: c }) : h('th', { scope: 'row', text: c })))))));
  }

  /* Area/line chart. o = { values:[number], labels:[string], band?:{mid,low,high,labels}, caption, unit, every, height, fmt } */
  function area(host, o) {
    const W = 640, H = o.height || 200, pad = { l: 6, r: 10, t: 14, b: 8 };
    const band = o.band && o.band.mid && o.band.mid.length ? o.band : null;
    const all = o.values.concat(band ? band.high : []);
    const lows = o.values.concat(band ? band.low : []);
    let max = Math.max.apply(null, all), min = Math.min(0, Math.min.apply(null, lows));
    if (max <= min) max = min + 1;
    max *= 1.08;
    const n = o.values.length + (band ? band.mid.length : 0);
    const x = i => pad.l + (n > 1 ? i * (W - pad.l - pad.r) / (n - 1) : (W - pad.l - pad.r) / 2);
    const y = v => pad.t + (H - pad.t - pad.b) * (1 - (v - min) / (max - min));
    const root = svg('svg', { viewBox: '0 0 ' + W + ' ' + H, preserveAspectRatio: 'none', class: 'chart', 'aria-hidden': 'true', focusable: 'false' });
    root.style.height = H + 'px';
    const id = 'g' + Math.random().toString(36).slice(2, 8);
    const defs = svg('defs'), g = svg('linearGradient', { id: id, x1: 0, y1: 0, x2: 0, y2: 1 });
    g.appendChild(svg('stop', { offset: '0', 'stop-color': '#C5F536', 'stop-opacity': o.dark ? '.30' : '.55' }));
    g.appendChild(svg('stop', { offset: '1', 'stop-color': '#C5F536', 'stop-opacity': '0' }));
    defs.appendChild(g); root.appendChild(defs);
    [0.25, 0.5, 0.75].forEach(f => root.appendChild(svg('line', { x1: pad.l, x2: W - pad.r, y1: pad.t + (H - pad.t - pad.b) * f, y2: pad.t + (H - pad.t - pad.b) * f,
      stroke: o.dark ? 'rgba(245,246,242,.08)' : 'rgba(11,11,11,.07)', 'stroke-width': 1, 'vector-effect': 'non-scaling-stroke' })));
    const pts = o.values.map((v, i) => [x(i), y(v)]);
    const path = p => 'M' + p.map(q => q[0].toFixed(1) + ',' + q[1].toFixed(1)).join('L');
    if (pts.length) {
      root.appendChild(svg('path', { d: path(pts) + 'L' + pts[pts.length - 1][0].toFixed(1) + ',' + y(min).toFixed(1) + 'L' + pts[0][0].toFixed(1) + ',' + y(min).toFixed(1) + 'Z', fill: 'url(#' + id + ')' }));
      root.appendChild(svg('path', { d: path(pts), fill: 'none', stroke: o.dark ? '#F5F6F2' : '#0B0B0B', 'stroke-width': 2, 'stroke-linejoin': 'round', 'vector-effect': 'non-scaling-stroke' }));
    }
    if (band && pts.length) {
      const off = o.values.length - 1, start = pts[pts.length - 1];
      const hi = [start].concat(band.high.map((v, i) => [x(off + 1 + i), y(v)]));
      const lo = [start].concat(band.low.map((v, i) => [x(off + 1 + i), y(v)])).reverse();
      root.appendChild(svg('path', { d: path(hi.concat(lo)) + 'Z', fill: o.dark ? 'rgba(223,255,154,.12)' : 'rgba(11,11,11,.08)' }));
      root.appendChild(svg('path', { d: path([start].concat(band.mid.map((v, i) => [x(off + 1 + i), y(v)]))), fill: 'none', stroke: o.dark ? '#DFFF9A' : '#0B0B0B',
        'stroke-width': 2, 'stroke-dasharray': '5 5', 'vector-effect': 'non-scaling-stroke' }));
    }
    const wrap = h('div.chart-wrap');
    wrap.appendChild(root);
    if (pts.length) { // last observed point marker (HTML so it stays round under preserveAspectRatio="none")
      const lp = pts[pts.length - 1];
      const dot = h('span.chart-dot', { 'aria-hidden': 'true' });
      dot.style.left = (lp[0] / W * 100).toFixed(2) + '%'; dot.style.top = lp[1].toFixed(1) + 'px';
      wrap.appendChild(dot);
    }
    const labels = o.labels.concat(band ? band.labels : []);
    const every = o.every || Math.max(1, Math.ceil(labels.length / 7));
    wrap.appendChild(h('div.chart-axis', { 'aria-hidden': 'true' }, labels.map((l, i) => { const last = labels.length - 1; return h('span', { text: (i === last || (i % every === 0 && last - i >= Math.ceil(every / 2))) ? l : '' }); })));
    const fmt = o.fmt || (v => String(v));
    const rows = o.values.map((v, i) => [o.labels[i], fmt(v), 'Observé']);
    if (band) band.mid.forEach((v, i) => rows.push([band.labels[i], fmt(v) + ' (intervalle ' + fmt(band.low[i]) + ' – ' + fmt(band.high[i]) + ')', 'Sortie de modèle']));
    wrap.appendChild(srTable(o.caption, ['Période', 'Valeur' + (o.unit ? ' (' + o.unit + ')' : ''), 'Nature'], rows));
    host.appendChild(wrap);
    return wrap;
  }

  /* Horizontal bars with direct value labels. items = [{label, value, display}] */
  function bars(host, o) {
    const max = Math.max.apply(null, o.items.map(i => Math.abs(i.value)).concat([1]));
    const list = h('ul.bars', { 'aria-label': o.caption });
    o.items.forEach(it => {
      const fill = h('span.bar-fill');
      fill.style.width = Math.max(2, Math.abs(it.value) / max * 100).toFixed(1) + '%';
      list.appendChild(h('li', h('span.bar-label', { text: it.label, title: it.label }), h('span.bar-track', { 'aria-hidden': 'true' }, fill), h('span.bar-value', { text: it.display || String(it.value) })));
    });
    host.appendChild(list);
    return list;
  }

  function initials(name) {
    return String(name || '?').trim().split(/\s+/).slice(0, 2).map(w => w.charAt(0)).join('').toUpperCase() || '?';
  }
  const nf = new Intl.NumberFormat('fr-FR');
  function fmtInt(n) { return nf.format(Math.round(n || 0)); }
  /* cents -> "12 450" (MAD) without decimals; "1,2 M" above a million for figures */
  function mad(cents) { return fmtInt((cents || 0) / 100); }
  function madShort(cents) {
    const v = (cents || 0) / 100;
    if (Math.abs(v) >= 1e6) return (v / 1e6).toLocaleString('fr-FR', { maximumFractionDigits: 1 }) + ' M';
    if (Math.abs(v) >= 1e4) return (v / 1e3).toLocaleString('fr-FR', { maximumFractionDigits: 0 }) + ' k';
    return fmtInt(v);
  }
  function deltaBadge(cur, prev, suffix) {
    if (!prev) return null; // no previous value: a trend would be invented
    const pct = (cur - prev) / Math.abs(prev) * 100;
    const kind = Math.abs(pct) < 0.5 ? 'flat' : pct > 0 ? 'up' : 'down';
    const sign = kind === 'up' ? '+' : kind === 'down' ? '−' : '±';
    return h('span.delta.delta--' + kind, { text: (kind === 'up' ? '↑ ' : kind === 'down' ? '↓ ' : '') + sign + Math.abs(pct).toLocaleString('fr-FR', { maximumFractionDigits: 1 }) + ' %' + (suffix || '') });
  }

  root.SeliaFX = { h, svg, prov, temp, tempOf, HOT_MIN, WARM_MIN, state, failure, srTable, area, bars, initials, fmtInt, mad, madShort, deltaBadge };
})(typeof window !== 'undefined' ? window : globalThis);
