/* Login page: password + optional TOTP step-up, using SalesApi (see js/api_client.js). */
(function () {
  'use strict';
  var params = new URLSearchParams(window.location.search);
  var next = params.get('next') || 'index.html';
  // Only same-origin relative page names are accepted as a redirect target (no open redirect).
  if (!/^[a-z_]+\.html(\?[^#]*)?$/.test(next)) { next = 'index.html'; }

  if (window.SalesApi.isAuthenticated()) { window.location.replace(next); return; }

  function $(id) { return document.getElementById(id); }
  var loginForm = $('loginForm'), mfaForm = $('mfaForm'), message = $('loginMessage');
  var email = $('email'), password = $('password'), tenant = $('tenantId'), mfaCode = $('mfaCode');
  var passwordToggle = $('passwordToggle'), tenantToggle = $('tenantToggle'), tenantPanel = $('tenantPanel');
  var tempToken = null;

  // Animation is optional: without js/selia-motion.js the page works the same, unanimated.
  var motion = window.SeliaPageMotion ? window.SeliaPageMotion.create(document.body)
    : { active: function () { return false; }, enter: function () {}, reveal: function () {}, refuse: function () {}, swell: function () {}, shift: function (change) { change(); } };

  function show(text) {
    message.textContent = text || '';
    if (text) { motion.refuse(message); }
  }
  // Not a wrong password or code: saying so would send the user to change a password that works.
  function refusal(res) {
    if (res.status === 429) { return 'Trop de tentatives. Réessayez dans quelques minutes.'; }
    return res.status >= 500 ? 'Service momentanément indisponible. Réessayez dans un instant.' : '';
  }

  /** Disabled while a request runs, so neither a click nor Enter can send it twice. */
  function busy(form, button, label, on, text) {
    button.disabled = on;
    label.textContent = text;
    form.setAttribute('aria-busy', String(on));
  }
  function loginBusy(on) { busy(loginForm, $('loginSubmit'), $('loginSubmitLabel'), on, on ? 'Connexion…' : 'Se connecter'); }
  function mfaBusy(on) { busy(mfaForm, $('mfaSubmit'), $('mfaSubmitLabel'), on, on ? 'Vérification…' : 'Vérifier'); }

  function markInvalid(input, on) {
    if (on) { input.setAttribute('aria-invalid', 'true'); } else { input.removeAttribute('aria-invalid'); }
  }
  [email, password, mfaCode].forEach(function (input) {
    input.addEventListener('input', function () { markInvalid(input, false); });
  });

  function showPassword(on) {
    password.type = on ? 'text' : 'password';
    passwordToggle.setAttribute('aria-pressed', String(on));
  }
  passwordToggle.addEventListener('click', function () { showPassword(password.type === 'password'); });

  function openTenant(open) {
    if (tenantPanel.hidden === !open) { return; }
    motion.shift(function () {
      tenantPanel.hidden = !open;
      tenantToggle.setAttribute('aria-expanded', String(open));
    }, [$('loginSubmit'), message], tenantPanel);
  }
  // The value is sent with the form, so one the browser filled in must be visible.
  function openTenantIfFilled() { if (tenant.value.trim()) { openTenant(true); } }
  tenantToggle.addEventListener('click', function () { openTenant(tenantPanel.hidden); });
  tenant.addEventListener('change', openTenantIfFilled);
  window.addEventListener('pageshow', openTenantIfFilled);

  loginForm.addEventListener('submit', function (e) {
    e.preventDefault();
    if ($('loginSubmit').disabled) { return; }
    show('');
    var address = email.value.trim(), secret = password.value, tenantId = tenant.value.trim();
    markInvalid(email, !address);
    markInvalid(password, !secret);
    if (!address || !secret) {
      show('Veuillez saisir votre e-mail et votre mot de passe.');
      (address ? password : email).focus();
      return;
    }
    showPassword(false);
    loginBusy(true);
    window.SalesApi.login(address, secret, tenantId).then(function (res) {
      if (res.ok && !res.data.mfa_required) { window.location.replace(next); return; }  // stays busy until the next page
      loginBusy(false);
      if (res.ok) {
        tempToken = res.data.temp_token;
        loginForm.hidden = true; mfaForm.hidden = false;
        motion.reveal(mfaForm);
        mfaCode.focus();
      } else if (res.status === 403) {
        show('Accès restreint : compte temporairement verrouillé ou désactivé.');
      } else {
        show(refusal(res) || 'E-mail ou mot de passe incorrect.');
        if (res.status === 401) { openTenantIfFilled(); password.focus(); }
      }
    }).catch(function () {
      loginBusy(false);
      show('Service indisponible. Réessayez dans un instant.');
    });
  });

  mfaForm.addEventListener('submit', function (e) {
    e.preventDefault();
    if ($('mfaSubmit').disabled) { return; }
    show('');
    var code = mfaCode.value.trim(), valid = /^[0-9]{6}$/.test(code);
    markInvalid(mfaCode, !valid);
    if (!valid) { show('Le code doit contenir 6 chiffres.'); mfaCode.focus(); return; }
    mfaBusy(true);
    window.SalesApi.verifyMfa(tempToken, code).then(function (res) {
      if (res.ok) { window.location.replace(next); return; }
      mfaBusy(false);
      show(refusal(res) || 'Code invalide.');
      mfaCode.focus();
    }).catch(function () { mfaBusy(false); show('Service indisponible.'); });
  });

  motion.enter();
  motion.swell($('loginWave'));

  var wave = window.SeliaLoginWave, wavePause = $('wavePause');
  if (wave && motion.active()) {
    var lines = $('loginWave').querySelectorAll('path');
    var flow = motion.ambient(function (seconds) { wave.draw(lines, seconds); });
    wavePause.hidden = false;
    wavePause.addEventListener('click', function () {
      var playing = flow.toggle();
      wavePause.classList.toggle('is-paused', !playing);
      wavePause.setAttribute('aria-label', playing ? "Mettre l'animation en pause" : "Reprendre l'animation");
    });
    window.addEventListener('pagehide', function () { wavePause.hidden = true; });  // the motion ends with the page
  }
})();
