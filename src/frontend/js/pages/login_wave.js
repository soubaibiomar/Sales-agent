/**
 * The voice lines of the login page: speech travels in from the left and settles into straight written lines.
 * Pure geometry, no state: path(line, seconds) gives one line at one moment. login.html holds the lines at 0 s,
 * so the page is complete without this file, and the first animated frame starts exactly where the page is.
 * Decorative: it is not driven by a call or a microphone.
 */
(function (root) {
  'use strict';
  var LINES = 11, MIDDLE = 5, WIDTH = 1440, STEP = 1 / 64;
  var XS = [];
  for (var i = 0; i < 46; i++) { XS.push(i * STEP); }
  XS.push(0.76, 0.88, 1);

  function bell(x, center, spread) { var d = (x - center) / spread; return Math.exp(-d * d); }
  // Slow, uneven swelling, like phrases. Each is 1 at 0 s and stays between 0.5 and 1.1.
  function breath(t, a, b) { return 0.8 + 0.2 * Math.cos(t * a) + 0.1 * Math.sin(t * b); }

  var SHAPE = XS.map(function (x) {
    return { main: 78 * bell(x, 0.40, 0.105), left: 34 * bell(x, 0.20, 0.09) + 16 * bell(x, 0.05, 0.06),
      pinch: 1 - 0.5 * bell(x, 0.38, 0.16), voiced: 1 / (1 + Math.exp((x - 0.60) / 0.022)) };
  });

  function height(k, line, t) {
    var s = SHAPE[k], x = XS[k], offset = line - MIDDLE, phase = line * 0.17;
    var loud = s.main * breath(t, 0.9, 1.7) + s.left * breath(t, 0.7, 1.3);
    return 110 + offset * 15 * s.pinch + s.voiced * loud * (1 - 0.045 * Math.abs(offset)) *
      Math.sin(x * 52 + phase - t * 2.2) * (0.72 + 0.28 * Math.cos(x * 23 + phase * 2 - t * 0.8));
  }

  function path(line, t) {
    var y = [], d, last = XS.length - 1, k;
    for (k = 0; k <= last; k++) { y.push(height(k, line, t)); }
    function slope(n) { var a = Math.max(n - 1, 0), b = Math.min(n + 1, last); return (y[b] - y[a]) / ((XS[b] - XS[a]) * WIDTH); }
    d = 'M0 ' + y[0].toFixed(1);
    for (k = 0; k < last; k++) {
      var x0 = XS[k] * WIDTH, x1 = XS[k + 1] * WIDTH, h = (x1 - x0) / 3;
      d += k >= 44 ? 'L' + x1.toFixed(1) + ' ' + y[k + 1].toFixed(1)
        : 'C' + (x0 + h).toFixed(1) + ' ' + (y[k] + slope(k) * h).toFixed(1) + ' ' + (x1 - h).toFixed(1) + ' ' + (y[k + 1] - slope(k + 1) * h).toFixed(1) + ' ' + x1.toFixed(1) + ' ' + y[k + 1].toFixed(1);
    }
    return d;
  }

  root.SeliaLoginWave = { LINES: LINES, path: path,
    draw: function (paths, t) { for (var n = 0; n < paths.length; n++) { paths[n].setAttribute('d', path(n, t)); } } };
})(window);
