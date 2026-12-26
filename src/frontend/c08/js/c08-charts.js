/* Selia C08 — small dependency-free SVG charts with screen-reader tables.
   Light surfaces: Carbon marks, Lime only as fills (never as thin lines on light). */
(function () {
  'use strict';
  var NS = 'http://www.w3.org/2000/svg';
  function s(tag, attrs) { var e = document.createElementNS(NS, tag); Object.keys(attrs || {}).forEach(function (k) { e.setAttribute(k, attrs[k]); }); return e; }
  var h = function () { return window.C08.h.apply(null, arguments); };

  function srTable(caption, head, rows) {
    // tables ignore width:1px, so the visually-hidden wrapper is a div
    return h('div.sr-only', h('table', h('caption', { text: caption }), h('thead', h('tr', head.map(function (c) { return h('th', { scope: 'col', text: c }); }))),
      h('tbody', rows.map(function (r) { return h('tr', r.map(function (c, i) { return i ? h('td', { text: c }) : h('th', { scope: 'row', text: c }); })); }))));
  }

  /* Area line, optional forecast band (dashed, labelled as model output). */
  function area(host, o) {
    var W = 640, H = o.height || 200, pad = { l: 8, r: 8, t: 14, b: 26 };
    var all = o.values.concat(o.band ? o.band.high : []);
    var max = Math.max.apply(null, all) * 1.08, min = Math.min.apply(null, o.values.concat(o.band ? o.band.low : [])) * 0.86;
    var n = o.values.length + (o.band ? o.band.mid.length : 0);
    var x = function (i) { return pad.l + i * (W - pad.l - pad.r) / (n - 1); };
    var y = function (v) { return pad.t + (H - pad.t - pad.b) * (1 - (v - min) / (max - min)); };
    var svg = s('svg', { viewBox: '0 0 ' + W + ' ' + H, preserveAspectRatio: 'none', class: 'chart', 'aria-hidden': 'true' });
    var id = 'g' + Math.random().toString(36).slice(2, 7);
    var defs = s('defs'); var g = s('linearGradient', { id: id, x1: 0, y1: 0, x2: 0, y2: 1 });
    g.appendChild(s('stop', { offset: '0', 'stop-color': o.dark ? '#C5F536' : '#C5F536', 'stop-opacity': o.dark ? '.35' : '.55' }));
    g.appendChild(s('stop', { offset: '1', 'stop-color': '#C5F536', 'stop-opacity': '0' }));
    defs.appendChild(g); svg.appendChild(defs);
    [0.25, 0.5, 0.75].forEach(function (f) { svg.appendChild(s('line', { x1: pad.l, x2: W - pad.r, y1: pad.t + (H - pad.t - pad.b) * f, y2: pad.t + (H - pad.t - pad.b) * f, stroke: o.dark ? 'rgba(245,246,242,.08)' : 'rgba(11,11,11,.07)', 'stroke-width': 1 })); });
    var pts = o.values.map(function (v, i) { return [x(i), y(v)]; });
    var line = 'M' + pts.map(function (p) { return p[0].toFixed(1) + ',' + p[1].toFixed(1); }).join('L');
    svg.appendChild(s('path', { d: line + 'L' + pts[pts.length - 1][0] + ',' + (H - pad.b) + 'L' + pts[0][0] + ',' + (H - pad.b) + 'Z', fill: 'url(#' + id + ')' }));
    svg.appendChild(s('path', { d: line, fill: 'none', stroke: o.dark ? '#F5F6F2' : '#0B0B0B', 'stroke-width': 2, 'stroke-linejoin': 'round', 'vector-effect': 'non-scaling-stroke', class: 'chart-line' }));
    if (o.band) {
      var off = o.values.length - 1;
      var start = [x(off), y(o.values[off])];
      var hi = [start].concat(o.band.high.map(function (v, i) { return [x(off + 1 + i), y(v)]; }));
      var lo = [start].concat(o.band.low.map(function (v, i) { return [x(off + 1 + i), y(v)]; })).reverse();
      svg.appendChild(s('path', { d: 'M' + hi.concat(lo).map(function (p) { return p[0].toFixed(1) + ',' + p[1].toFixed(1); }).join('L') + 'Z', fill: o.dark ? 'rgba(223,255,154,.12)' : 'rgba(11,11,11,.06)' }));
      var mid = [start].concat(o.band.mid.map(function (v, i) { return [x(off + 1 + i), y(v)]; }));
      svg.appendChild(s('path', { d: 'M' + mid.map(function (p) { return p[0].toFixed(1) + ',' + p[1].toFixed(1); }).join('L'), fill: 'none', stroke: o.dark ? '#DFFF9A' : '#0B0B0B', 'stroke-width': 2, 'stroke-dasharray': '5 5', 'vector-effect': 'non-scaling-stroke' }));
    }
    var lp = pts[pts.length - 1];
    svg.appendChild(s('circle', { cx: lp[0], cy: lp[1], r: 5, fill: '#C5F536', stroke: '#0B0B0B', 'stroke-width': 2, 'vector-effect': 'non-scaling-stroke' }));
    var wrap = h('div.chart-wrap');
    wrap.appendChild(svg);
    var labels = o.labels.concat(o.band ? o.band.labels : []);
    var axis = h('div.chart-axis', { 'aria-hidden': 'true' }, labels.map(function (l, i) { return h('span', { text: (i % (o.every || 1) === 0 || i === labels.length - 1) ? l : '' }); }));
    wrap.appendChild(axis);
    var rows = o.values.map(function (v, i) { return [o.labels[i], String(v), 'Observé']; });
    if (o.band) o.band.mid.forEach(function (v, i) { rows.push([o.band.labels[i], v + ' (' + o.band.low[i] + '–' + o.band.high[i] + ')', 'Prévision de modèle']); });
    wrap.appendChild(srTable(o.caption, ['Période', 'Valeur (k' + (o.unit || '') + ')', 'Nature'], rows));
    host.appendChild(wrap);
  }

  /* Horizontal bars with direct labels (values in text, Carbon bars, lime highlight fill on the leader). */
  function bars(host, o) {
    var max = Math.max.apply(null, o.items.map(function (i) { return i.value; }));
    var list = h('ul.bars', { 'aria-label': o.caption });
    o.items.forEach(function (it, i) {
      var fill = h('span.bar-fill' + (o.signed && it.value < 0 ? '.is-neg' : ''));
      fill.style.width = (Math.abs(it.value) / (o.signed ? Math.max.apply(null, o.items.map(function (x) { return Math.abs(x.value); })) : max) * 100).toFixed(1) + '%';
      list.appendChild(h('li', h('span.bar-label', { text: it.label }), h('span.bar-track', { 'aria-hidden': 'true' }, fill), h('span.bar-value.num', { text: it.display || String(it.value) })));
    });
    host.appendChild(list);
  }

  window.C08Charts = { area: area, bars: bars, srTable: srTable };
})();
