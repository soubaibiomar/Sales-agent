# C08/C09 — Premium Glass UI previews: implementation report (Prompt 02/08)

Date: 2026-12-17. Branch: `feat/selia-commercial-production` (base `c0e39b6`). Status: **ready for owner visual review.
Production UI unchanged.**

## 1. Scope and boundaries
- **Isolated route.** Five interactive experiences and a hub are served at `/app/c08/` (`src/frontend/c08/`). They
  are separated from production pages: no production page links into `/c08/`, and a test enforces this.
- **Production untouched.**
  - No production HTML, CSS or JS changed. Backend, AI, voice, migrations, infra and `AGENTS.md` have zero diff.
  - The earlier uncommitted production migration is parked on the local branch `wip/p02-production-glass` (`ba7ad7c`,
    not pushed). It will be used only after approval.
- **Data honesty.**
  - All data is for demonstration. After owner feedback (2026-12-17) it is disclosed once, by an "Aperçu" chip in the
    toolbar with a tooltip, instead of repeated "synthétique"/"(fictif)" labels. The sphere-state lab keeps one
    "États simulés" badge, because it drives the sphere by hand. The provenance chips (observed / heuristic / model)
    stay, because they describe the kind of figure, not the preview.
  - Values are tagged *Observé / Score heuristique / Sortie de modèle / Synthétique*.
  - The model card states "Non calibré — aucune validation commerciale réelle".
  - The previews make no network calls (enforced by a test).
- **Commercial authority.** The quote action opens an approval dialog that states it creates nothing. An opt-out
  blocks quoting in the CRM profile.
- **Dependencies.** None added. GSAP 3.12.7 was already vendored. The sphere uses raw WebGL1 with no Three.js.

## 2. Deliverables
| # | Deliverable | Location | Status |
|---|---|---|---|
| 1 | Design research report | `reports/c08-design-research.md` | **PARTIAL**: Apple HIG and WWDC25-219 read, Scrolltide browsed; Refero/Mobbin sign-in gated, Godly TLS blocked, Awwwards only listing level |
| 2 | Design system documentation | `docs/ui-ux/C08_GLASS_SYSTEM.md` | **PASS** |
| 3 | Reusable glass components | `src/frontend/c08/css/c08-materials.css`, `c08-shell.css`, `js/c08-shell.js`, `js/c08-sphere.js`, `js/c08-charts.js` | **PASS** (preview scope) |
| 4 | Five interactive previews and hub | `src/frontend/c08/{executive,voice-studio,live-call,crm,intelligence,index}.html` | **PASS** (preview scope) |
| 5 | Screenshots | `evidence/commercial/c08-c09/screenshots/`: 61 PNG files | **PASS** |
| 6 | Motion recordings | `evidence/commercial/c08-c09/recordings/`: 5 WebM files | **PASS** |
| 7 | Accessibility results | `c08-all-report.json` → `a11y`, `media` | **PASS / PARTIAL** (automated only; no screen-reader session) |
| 8 | Performance measurements | `c08-all-report.json` → `perf` | **PASS** (desktop Chrome only) |
| 9 | Implementation report | this file | **PASS** |
| 10 | Roadmap update | `reports/commercial-roadmap-state.md` (C08, C09) | **PASS** |

### Screenshots
- **Viewport set:** 24 screenshots at exact CDP device metrics: desktop 1440×900, laptop 1280×800, tablet 834×1194
  (mobile emulation) and mobile 390×844 (mobile + touch), each for all 6 pages.
- **Full-page captures:** 12, for desktop and mobile.
- **Interaction states:** 4 — command palette, tenant popover, quote approval dialog, mobile central-action sheet.
- **Sphere states:** 9 stills, one per state, in `sphere-states/`.
- **Media preferences:** 12 stills in `media/`, covering default, reduced motion, reduced transparency, more contrast,
  forced colours and dark scheme, on the voice studio and CRM pages.

An earlier batch taken with headless `--window-size` was discarded: on Windows Chrome lays out narrow windows wider
and crops them. All retained screenshots use `Emulation.setDeviceMetricsOverride`.

### Recordings
Chrome's screencast frames were re-encoded to VP9 WebM by Chrome's own MediaRecorder; no ffmpeg was available.
| File | What it shows | Frames / duration |
|---|---|---|
| `01-page-transitions.webm` | rail navigation across the 5 experiences, with exit and progress line and staggered entry | 510 / 16.0 s |
| `02-glass-interactions.webm` | tenant popover, notifications, command palette search, adaptive toolbar while scrolling | 90 / 10.0 s (frames only on change) |
| `03-mobile-navigation.webm` | 390×844: central action sheet, dock tabs, scrolling under the dock | 317 / 13.5 s |
| `04-sphere-states.webm` | the nine sphere states in order (labelled simulated) | 681 / 16.9 s |
| `05-voice-workspace.webm` | a simulated voice turn (listening → transcribing → thinking → executing → speaking), mode switch | 798 / 15.9 s |

## 3. Key design decisions
1. **Glass is the control layer, solid is the content layer** (Apple HIG Materials). Tables, records, money and charts
   are never on glass.
2. **Thickness equals contrast.** Verification found that regular smoked glass over white content gives 2.77:1 for
   secondary text. The mobile dock and sheet therefore use thick smoke (88 %), measured at 7.09:1 in the worst case.
   Frost-toolbar secondary text moved to `--ink-2`.
3. **Editorial hierarchy instead of card grids.** Each experience opens with one sentence headline that has a single
   serif-italic word, followed by an asymmetric composition:
   - executive: a 1.65 : 1 split;
   - studio: a three-column stage;
   - intelligence: a 12-column grid.
4. **Lime is a fill, never a light-surface ink** (1.17:1). Lime-family text on light uses `--lime-ink` (7.94:1).
5. **Classification and provenance never rely on colour.** Temperature pills carry a glyph and a label, and
   provenance tags carry distinct shapes. Forced colours keep both readable (`media/crm-forcedColors.png`).
6. **The sphere is a signature, not a spinner.** It is an organic refracting form with nine visually distinct states:
   - listening: audio-reactive ripple;
   - transcribing: scan lines;
   - thinking: internal bands;
   - executing: fast bands;
   - speaking: radiating ripple;
   - interrupted: contracted and dimmed;
   - handoff: split metaball;
   - error: desaturated red tint.
7. **Mobile is composed, not shrunk.**
   - The CRM table becomes stacked records.
   - The voice sphere shrinks to 210 px so session controls stay above the dock in the first viewport.
   - The dock follows Option 05 with a curved notch and a raised Lime liquid action.

## 4. Accessibility results (automated, Chrome 159 headless)
| Check | Result |
|---|---|
| Text contrast on all visible text (939 nodes, 6 pages × desktop + mobile) | **PASS.** 2 flagged nodes are a probe false positive: the selected segment text sits on a sibling Lime thumb, confirmed by computed styles as Carbon `rgb(11,11,11)` on Lime `rgb(197,245,54)` = 15.45:1 |
| Controls without accessible name / duplicate IDs / heading skips / images without alt | **PASS**: 0 / 0 / 0 / 0 on every page |
| Landmarks | **PASS**: 1 `main`, 1 `h1`, a skip link, labelled `nav`s, `lang="fr"` on every page |
| Keyboard tab walk (20–30 stops per page, desktop) | **PASS**: every stop has a visible focus ring (Carbon + Lime halo) and is in view |
| Command palette dialog | **PASS**: Ctrl+K opens it; focus moves to the combobox; Escape closes it; focus returns to the trigger |
| Touch targets (24 page × viewport combinations) | **PASS**: no interactive element under 24×24; dock tabs 71×56, central action 62×62 |
| Horizontal overflow (24 combinations) | **PASS**: 0 |
| Charts | **PASS**: `role="img"` with a summary plus a visually hidden data table |
| `prefers-reduced-motion: reduce` | **PASS**: 0 GSAP tweens; the sphere draws one static frame per state change (4 frames in total vs 118 by default) |
| `prefers-reduced-transparency: reduce` | **PASS**: toolbar `backdrop-filter: none`, opaque `#F7F8F4` |
| `prefers-contrast: more` | **PASS**: opaque white toolbar, no blur |
| `forced-colors: active` | **PASS**: system colours, glyph + label classifications kept |
| `prefers-color-scheme: dark` | **N/A by design**: the previews use fixed per-experience light/dark compositions, with no automatic dark theme |
| Screen-reader session (NVDA/VoiceOver) | **NOT TESTED** (semantics checked statically only) |

## 5. Performance (Chrome 159 headless, RTX 4060 Laptop via ANGLE/D3D11, 144 Hz virtual display)
| Measure | Result |
|---|---|
| Frame pacing, 180 rAF frames per page | median 6.9–7.0 ms on all pages; p95 7.1–13.7 ms (at most one vsync missed); single worst frame 28.1 ms (intelligence) |
| First contentful paint (local server) | 100–116 ms |
| Transfer per page (uncompressed, including GSAP 72 KB) | 174–193 KB |
| Backdrop-filter layers per page | 9–14, never nested glass on glass |
| Sphere draw cost, forced GPU completion | 0.55–1.46 ms per frame at 420×420 (hub) and 340×340 (studio), all nine states |
| Sphere scheduling | speaking 46.5 fps (capped about 60; on 144 Hz it draws every third vsync); idle 14.3 fps; **0 frames offscreen** (loop stopped); hidden tab stops via `visibilitychange` |
| Memory over 12 navigations between sphere pages (after GC) | 3.68 MB → 3.60 MB (no growth); one live GL context per page |
| Teardown | `destroy()` → `running: false`; GL context released (`WEBGL_lose_context`), plus automatic teardown on `pagehide` |
| JS heap per page | 4.1–5.8 MB |

Before/after for changes made during verification:
- Active sphere rendering went from 144.5 fps to about 48 fps, by capping it at about 60 fps.
- Offscreen frames went from 28 per 2 s to 0. The first test was invalid because the studio stage is sticky; it was
  re-measured on the hub, where the sphere does leave the viewport.

These are headless desktop numbers on a fast GPU. Low-end Android WebView cost is **NOT TESTED**.

## 6. Verification commands
```
python scripts/c08/c08_static_server.py src/frontend 8766            # serves /app with the production CSP (127.0.0.1)
node scripts/c08/c08_capture.mjs http://127.0.0.1:8766/app/c08/ evidence/commercial/c08-c09 all
node --test tests/frontend/*.mjs                                     # 21/21 PASS (14 new C08 tests + 7 existing)
.venv/Scripts/python.exe -m pytest tests/security tests/unit -q      # 786 passed
```
- **New node tests** (`tests/frontend/test_c08_preview.mjs`):
  - sphere: exactly nine states with labels, `set()`-only transitions, unknown state rejected, fallback without
    WebGL schedules no frames, simulated level is explicit;
  - code safety: CSP-safe pages, no HTML string building or eval;
  - isolation and data: production pages don't link to the previews, no network I/O, demonstration data disclosed once by the shell chip, no repeated synthetic labels,
    legacy palette absent;
  - shell: Option 05 dock order and notch, `gsap.matchMedia` gating with `pagehide` revert;
  - materials and server: glass fallbacks present, evidence-server CSP identical to `src/backend/main.py`.
- **Console during all runs:** 0 errors, 0 warnings, 0 CSP violations. Two issues were fixed during verification:
  GSAP empty-target warnings, now gone because the entrance runs after the page builds; and the favicon 404, fixed
  by adding an S-ribbon SVG icon.

## 7. Defects found and fixed during verification
- **GLSL compile error.** A `vec3` constructor had 3 arguments where 2 were expected, so the sphere fell back to CSS.
  Fixed; WebGL now renders.
- **Grid placement bug.** `.content` was placed in the 76 px rail column, which crushed every page. Fixed.
- **Hidden-table overflow.** Visually hidden chart tables overflowed on mobile, because tables ignore `width: 1px`.
  They are now wrapped in a hidden `div`.
- **Studio background.** The `background` shorthand reset the colour to transparent; Carbon is now restored as the
  base colour.
- **Dock and sheet contrast.** The `::before` dock body at 78 % over white measured about 5:1 → raised to 88 %
  (7.09:1). Solid, high-contrast and forced-colour fallbacks were added to the pseudo-element.
- **Sphere glow.** The glow tail produced a faint square at the canvas edge; it now fades out before the edge.
- **Mobile voice controls.** The session controls sat hidden under the dock (a CSS override-order bug). The sphere is
  now 210 px on mobile.
- **Live-call evidence.** Evidence showed double quotation marks, and derived evidence was presented as a quotation.
  Now only verbatim words render as quotes.
- **Provenance mix-up.** The intelligence page explained the *heuristic* "chaud" label with *model* contributions. It
  is retitled to the model score.
- **Overstated contrast comments.** Three token comments were corrected: `--ink-3` 6.2 → 5.99, `--ink-2` 10.6 →
  10.28, `--lime-ink` 8.6 → 7.94.

## 8. Not tested, blocked, planned
- **NOT TESTED:**
  - Android WebView (no AVD available);
  - Windows WebView2 / Tauri runtime;
  - Safari / iOS (no Apple hardware);
  - Firefox (`backdrop-filter` is supported there, but this was not checked);
  - screen readers;
  - real microphone input in these previews (`useMicrophone()` exists and is wired to a button on the hub; the browser
    pane blocks microphone access);
  - low-end GPU cost.
- **PARTIAL:** design research (see section 2). Specific Refero/Mobbin/Godly screens were not studied.
- **PLANNED (after owner approval):**
  - production migration (tokens and shell, then key screens);
  - wiring the sphere to real voice events (VAD, ASR partials, model turn, tool call, TTS playback, barge-in, handoff,
    errors), which `js/pages/voice_agent.js` already emits;
  - an automatic dark scheme, if wanted.
- **Owner decision required:** visual approval of the five-experience direction. Nothing has been committed or pushed.
