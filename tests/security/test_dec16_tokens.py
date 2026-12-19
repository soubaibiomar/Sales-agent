"""Prompt 02/08 — Dec 16 Carbon/Lime design system guardrails.

Static checks (no browser): the legacy palettes are gone from the frontend, the token layer meets the
contrast targets it documents (computed from the CSS itself, not restated), Lime is never a text colour on
light surfaces, glass has opaque fallbacks, and every page loads the gated motion layer.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

FRONTEND = Path(__file__).resolve().parents[2] / "src" / "frontend"
DS = FRONTEND / "css" / "design_system.css"
PAGES = sorted(FRONTEND.glob("*.html"))
SOURCES = [p for p in FRONTEND.rglob("*") if p.suffix in {".css", ".js", ".html"} and "vendor" not in p.parts]

# Nov 25 cream/olive/terracotta family + the older forest/emerald set + the legacy list named in Prompt 02/08.
LEGACY_HEX = {
    "#5D7A2D", "#CF6639", "#F8F1E9", "#FFFBF6", "#2D1E14", "#EBCBAA", "#D0673A", "#5F7A2E", "#EBC9A8", "#E9DCCD",
    "#10B981", "#064E3B", "#0A3A2A", "#059669",
    "#C7644A", "#D28A6A", "#6B7F52", "#E5D1B8", "#F9F3EA",
}


def _root_tokens() -> dict[str, str]:
    css = DS.read_text(encoding="utf-8")
    block = css[css.index(":root {"): css.index("}", css.index(":root {"))]
    return {k: v.strip() for k, v in re.findall(r"(--[\w-]+):\s*([^;]+);", block)}


TOKENS = _root_tokens()


def _resolve(name: str) -> str:
    value = TOKENS[name]
    seen = 0
    while value.startswith("var("):
        value = TOKENS[value[4:-1].strip()]
        seen += 1
        assert seen < 10, name
    return value


def _lum(hex_: str) -> float:
    h = hex_.lstrip("#")
    c = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def contrast(a: str, b: str) -> float:
    la, lb = sorted((_lum(a), _lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def test_raw_palette_is_the_owner_approved_dec16_set():
    assert {k: TOKENS[k].upper() for k in
            ("--selia-carbon", "--selia-lime", "--selia-soft-lime", "--selia-offwhite", "--selia-graphite")} == {
        "--selia-carbon": "#0B0B0B", "--selia-lime": "#C5F536", "--selia-soft-lime": "#DFFF9A",
        "--selia-offwhite": "#F5F6F2", "--selia-graphite": "#292929"}


def test_no_legacy_palette_left_in_frontend():
    hits = []
    for path in SOURCES:
        text = path.read_text(encoding="utf-8", errors="ignore").upper()
        hits += [f"{path.relative_to(FRONTEND)}: {h}" for h in LEGACY_HEX if h in text]
    assert not hits, "legacy colours still present:\n" + "\n".join(sorted(hits))


@pytest.mark.parametrize("fg,bgs", [
    ("--s-text", ["--s-bg", "--s-surface", "--s-surface-2"]),
    ("--s-text-2", ["--s-bg", "--s-surface", "--s-surface-2"]),
    ("--s-text-3", ["--s-bg", "--s-surface", "--s-surface-2"]),
    ("--selia-lime-ink", ["--s-bg", "--s-surface", "--selia-lime-tint"]),
    ("--s-ok", ["--s-ok-bg", "--s-surface"]),
    ("--s-warn", ["--s-warn-bg", "--s-surface"]),
    ("--s-danger", ["--s-danger-bg", "--s-surface"]),
    ("--s-info", ["--s-info-bg", "--s-surface"]),
    ("--s-on-dark", ["--s-dark", "--s-dark-2"]),
    ("--s-on-dark-2", ["--s-dark", "--s-dark-2"]),
    ("--selia-lime", ["--s-dark", "--s-dark-2", "--selia-graphite"]),
    ("--selia-carbon", ["--selia-lime", "--selia-soft-lime"]),
])
def test_text_tokens_meet_aaa_on_their_surfaces(fg, bgs):
    for bg in bgs:
        ratio = contrast(_resolve(fg), _resolve(bg))
        assert ratio >= 7.0, f"{fg} on {bg} = {ratio:.2f}:1 (< 7:1)"


def test_lime_is_never_text_on_light_surfaces():
    """Lime on Off-white is 1.17:1, so `color: var(--selia-lime)` is only allowed in a dark context."""
    assert contrast(_resolve("--selia-lime"), _resolve("--s-bg")) < 1.5  # documents why the rule exists
    dark_scope = re.compile(r"sidebar|s-dark|bottom-nav|s-hero|voice-stage|login-brand|ai-promo|sheet-icon|"
                            r"aria-pressed|aria-current|aria-selected|avatar|\.fab|\.chip|\.pager|\.tabs|\.toast|ghost-dark|"
                            r"stage-won")  # stage-won sits on --brand-primary (Carbon)
    offenders = []
    for path in [DS, *sorted((FRONTEND / "css").rglob("*.css"))]:
        css = path.read_text(encoding="utf-8")
        for selector, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
            if not re.search(r"(?<![-\w])color:\s*var\(--(selia-lime|selia-soft-lime|s-on-dark-accent)\)", body):
                continue
            dark_bg = re.search(r"background(-color)?:\s*var\(--(selia-carbon|selia-graphite|s-dark[-\d]*)\)", body)
            if not dark_bg and not dark_scope.search(selector):
                offenders.append(f"{path.name}: {selector.strip()[:80]}")
    assert not offenders, "Lime used as text outside a dark context:\n" + "\n".join(offenders)


def test_glass_has_opaque_fallbacks():
    css = DS.read_text(encoding="utf-8")
    assert "@supports not ((backdrop-filter: blur(1px)) or (-webkit-backdrop-filter: blur(1px)))" in css
    assert "@media (prefers-reduced-transparency: reduce)" in css
    assert "@media (forced-colors: active)" in css
    # Data surfaces stay opaque: cards, tables and forms never get a backdrop-filter.
    for rule in (".card {", ".data-table", ".form-control {", ".kpi-card {"):
        start = css.rindex(rule)
        assert "backdrop-filter" not in css[start:css.index("}", start)], rule


def test_every_page_loads_gsap_and_the_gated_motion_layer():
    missing = [p.name for p in PAGES
               if 'src="js/vendor/gsap.min.js"' not in p.read_text(encoding="utf-8")
               or 'src="js/motion.js"' not in p.read_text(encoding="utf-8")]
    assert not missing, missing
    motion = (FRONTEND / "js" / "motion.js").read_text(encoding="utf-8")
    assert "gsap.matchMedia()" in motion
    assert "(prefers-reduced-motion: no-preference)" in motion and "(prefers-reduced-motion: reduce)" in motion
    assert "pagehide" in motion


def test_fake_state_preview_is_retired():
    assert not (FRONTEND / "preview_c08_selia_studio.html").exists()
    sphere = (FRONTEND / "js" / "ai_sphere.js").read_text(encoding="utf-8")
    assert "setInterval" not in sphere and "setTimeout" not in sphere and "requestAnimationFrame" not in sphere


def test_voice_agent_only_claims_listening_while_microphone_streams():
    """'En écoute' must not be shown for a text-only session (microphone denied or unsupported)."""
    src = (FRONTEND / "js" / "pages" / "voice_agent.js").read_text(encoding="utf-8")
    assert "function sphereReady()" in src
    assert "if (audio) { sphere.set('listening'); }" in src
    # The only other direct 'listening' transition is the real VAD speech-start event.
    direct = src.count("sphere.set('listening'")
    assert direct == 2, direct
    assert "Micro indisponible : saisie texte" in src
