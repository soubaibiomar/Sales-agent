# Selia Glass System — C08/C09 preview (design-system documentation)

Status: **preview, pending owner approval.** It lives in the isolated route `/app/c08/`. No production page uses it yet.
Source files: `src/frontend/c08/css/c08-materials.css` (tokens + materials), `c08-shell.css` (shell), `c08-pages.css`
(experiences), `js/c08-shell.js` (shell components), `js/c08-sphere.js` (AI sphere), `js/c08-charts.js` (charts).
Research behind the decisions: `reports/c08-design-research.md`.

## 1. Principle: two layers
- **Chrome layer — glass.** Navigation, toolbars, popovers, the command palette, the mobile dock and the voice
  controls float over content as glass. This follows Apple's HIG: Liquid Glass is a functional layer for controls,
  not for content.
- **Content layer — solid.** Tables, CRM records, money, forms, charts and long text sit on opaque surfaces. A figure
  or a customer record is never placed on glass.

## 1a. Brand mark (approved by the owner 2026-12-17)
- **Form:** one S-shaped ribbon whose two lobes thin to a hairline twist at the spine. The front face is Lime
  `#C5F536`, and the back face after the twist is Soft Lime `#DFFF9A`, on a Carbon tile (radius 16 on a 64 grid).
- **Geometry:** two eccentric elliptical rings (outer radius 11.6, horizontal scale 1.12, maximum thickness 9.4,
  waist 1.2, terminals cut at −30° and 150°). It is filled shapes only, no strokes, so it stays crisp from 16 px
  to 300 px. A size check is in `evidence/commercial/c08-c09/screenshots/brand-mark-sizes.png`.
- **Use:** tile version for the favicon, the mobile bar and app icons. On the Carbon rail it is drawn without the tile,
  cropped to `viewBox 9.5 9.5 45 45`, at 34 px.
- **Replaces:** the single-stroke S with a dot, which the owner rejected.

## 2. Palette and semantic tokens
| Token | Value | Role |
|---|---|---|
| `--carbon` | `#0B0B0B` | primary ink, dark surfaces, primary buttons |
| `--graphite` | `#292929` | dark secondary surfaces, chart series 2 |
| `--lime` | `#C5F536` | accent **fill** only on light surfaces; accent text/icons on dark |
| `--soft-lime` | `#DFFF9A` | highlight fill, sphere specular |
| `--offwhite` | `#F5F6F2` | canvas, text on dark |
| `--ink-2` | `#3A3C37` | secondary text |
| `--ink-3` | `#5C5F57` | captions on opaque light surfaces only |
| `--lime-ink` | `#3D5300` | Lime-family text on light |
| `--on-dark-2` / `--on-dark-3` | `#B9BCB3` / `#8E9188` | secondary / caption text on dark |
| `--ok` `--warn` `--bad` `--info` | `#18501C` `#6B3C00` `#8E1C15` `#1D4787` | status ink, always paired with a text label and glyph |

No terracotta or olive values remain. `tests/frontend/test_c08_preview.mjs` fails if a legacy hex reappears.

### Measured contrast (WCAG 2.x relative luminance, computed)
| Pair | Ratio | Rule |
|---|---|---|
| Carbon on Off-white / white | 18.13 / 19.68 | body text |
| `--ink-2` on Off-white | 10.28 | secondary text |
| `--ink-3` on Off-white | 5.99 | captions only (AA), opaque surfaces only |
| `--lime-ink` on Off-white | 7.94 | Lime-family text |
| Lime on Carbon / Graphite | 15.45 / 11.42 | accent on dark |
| Carbon on Lime / Soft Lime | 15.45 / 17.72 | active pills, primary action |
| `--on-dark-2` on Carbon | 10.22 | secondary on dark |
| `--on-dark-3` on Carbon | 6.14 | captions on opaque dark |
| Status ink on its tint (ok/warn/bad/info) | 8.21 / 7.89 / 7.19 / 7.53 | status pills (AAA) |
| **Lime on Off-white** | **1.17** | **forbidden for text, icons or thin lines** |
| **Soft Lime on Off-white** | **1.02** | **tint fill only** |
| Worst-case thick smoke (88 %) over white, `--on-dark-2` text | 7.09 | why the dock and sheet use thick smoke |
| Worst-case regular smoke (62 %) over white, `--on-dark-2` text | 2.77 | why regular smoke is used only over Carbon |

## 3. Materials
| Class | Category | Tokens | Use | Never |
|---|---|---|---|---|
| `.mat-frost` / `.is-thick` | A · light frosted | `--frost-alpha` 0.66 / 0.84, `--blur-regular` 22 px, saturate 180 %, top rim + sheen | toolbar, popovers, notifications, command palette, toasts | tables, figures |
| `.mat-smoke` / `.is-thick` | B · dark smoked | `--smoke-alpha` 0.62 / 0.88 | voice workspace panels, call bar, mobile dock and sheet (thick) | regular smoke over light content |
| `.mat-liquid` (`.is-dark`, `.is-accent`) | C · elevated liquid | clear body, specular rim (masked `::before`), `--liquid-dim` 0.35 dimming, `--elev-3..4` | central mobile action, voice control dock, primary floating controls | text blocks |
| `.mat-solid`, `.mat-sunk` | D · solid | `--surface` white / `--surface-sunk` | CRM tables, records, money, forms, charts | — |
| `.adaptive[data-scrolled]` | E · adaptive | thin → thick when content scrolls under | toolbar | — |

**Thickness = contrast.** Each step up in thickness raises opacity, blur and shadow (`--elev-1..4`) together. Text on
glass that can float over arbitrary content uses the thick variant or the stronger ink (`--ink-2`, `--on-dark-2`).

### Progressive enhancement and fallbacks (all verified by emulation, see the implementation report)
| Condition | Result |
|---|---|
| no `backdrop-filter` support | every glass class and the dock body become opaque (`#F7F8F4` / `#10110F`) |
| `prefers-reduced-transparency: reduce` | opaque surfaces, no blur |
| `prefers-contrast: more` | opaque, white or black, stronger borders |
| `forced-colors: active` | system colours (`Canvas`, `CanvasText`), borders kept, notch mask removed |
| no WebGL / shader failure | sphere switches to a static CSS form (`.sphere--fallback`) |

No nested blur: glass is never stacked on glass. The CRM tools bar is the only glass surface inside content, and it
sits on the canvas, not over another glass layer.

## 4. Geometry, type, elevation
- **Radii (deliberately restrained):** 6 / 10 / 14 / 20 / 28 px and pill. Cards use 20; dense tables use 14 with square
  inner rows.
- **Type:**
  - Sans: Inter, then Segoe UI Variable, then system.
  - Editorial serif, *italic only*, for one emphasised word per headline: Iowan / Palatino / Georgia. No web font is
    downloaded; CSP `font-src 'self'`.
  - Mono: Cascadia / SF Mono for timers and keyboard hints.
- **Hierarchy:**
  - `.h-display` uses `clamp()`, 30 px on mobile up to about 48 px on desktop;
  - `.figure` is for hero numbers;
  - `.eyebrow` is 11 px, uppercase, tracked.
- **Elevation:** `--elev-0..4`. Deeper shadow means a thicker material, never a decorative glow.

## 5. Shell components (`js/c08-shell.js`)
- **Navigation rail:** 60 px Carbon, with a hover/focus label flyout.
- **Toolbar:** frost, or smoke on dark pages. It holds the tenant selector, the global search trigger (Ctrl/⌘ K),
  notifications and the profile.
- **Command palette:** a dialog combining a combobox and a listbox. Arrow keys, Enter and Escape work, and focus
  returns to its trigger.
- **Popovers:** scale from the trigger's origin (HIG "menus pop open from their button"). Escape and outside-click
  close them.
- **Toasts:** at most 3, announced through a polite live region.
- **Approval dialog:** sensitive commercial actions (quote) always show a preview, a focus trap, and an explicit
  "creates nothing" statement.
- **Mobile dock (Option 05):** Accueil · Clients · central action · Analyses · Profil.
  - It has a curved notch (radial mask) and a 62 px raised Lime liquid action that opens a thick-smoke sheet.
  - It respects `env(safe-area-inset-bottom)`; tabs are 56 px tall.
- **Helpers:** `segmented()` (segmented control with a moving thumb), `temp()` (temperature pill: glyph plus label),
  `prov()` (provenance tag).

### Classification and provenance encoding (never colour alone)
- **Temperature:**
  - CHAUD: filled flame glyph on Carbon;
  - TIÈDE: half circle on Lime;
  - FROID: empty circle with an outline;
  - À NOURRIR: leaf glyph;
  - OPPOSÉ: blocked glyph.
- **Provenance:**
  - Observé: filled dot;
  - Score heuristique: empty dot;
  - Sortie de modèle: half-filled square;
  - Synthétique: dashed dot.

## 6. Motion (GSAP 3.12.7, vendored)
- **Gating:** all choreography runs inside `gsap.matchMedia()` with two queries:
  - `(prefers-reduced-motion: no-preference)`: transforms and short eases;
  - `(prefers-reduced-motion: reduce)`: opacity only, 150 ms.
  The context is reverted on `pagehide`.
- **What moves:**
  - app entry (rail, toolbar, staggered `[data-reveal]` sections);
  - page exit with a progress line;
  - popover and palette materialisation;
  - sheet rise;
  - segmented thumb;
  - toast in and out;
  - transcript lines.
  Nothing animates continuously except the sphere, and only while it is visible.
- **Durations:** 120 / 200 / 320 ms; enter `--ease-out`, press/flex `--ease-flex`. Work is never blocked: navigation
  starts after a 180 ms exit.

## 7. AI sphere (`js/c08-sphere.js`)
- **Rendering:** raw WebGL1 with one full-screen quad and one fragment shader. There is no Three.js; the brief's
  "simplest technology" rule applies.
- **Shader:** fbm deformation, pseudo-normal refraction of a procedural Carbon/Lime field, fresnel rim, two specular
  lobes, internal bands, scan lines, a metaball split, and a glow that fades out before the canvas edge.
- **States (exactly nine):** `idle · listening · transcribing · thinking · executing · speaking · interrupted ·
  handoff · error`.
  - Each state has its own parameter set and transitions are interpolated.
  - The state changes only through `set()`; an unknown state throws.
- **Audio input:**
  - `setLevel()` accepts a real level.
  - `useMicrophone()` measures the RMS of a local `AnalyserNode` (on-device, nothing is sent).
  - `useSimulatedLevel()` exists for design review only, and every UI that enables it carries the *États simulés* badge.
- **Scheduling (measured):**
  - Active states are capped at about 60 fps.
  - Calm states (idle, interrupted, handoff, error) run at about 14 fps.
  - Rendering stops entirely offscreen (IntersectionObserver) and while the tab is hidden.
  - Under reduced motion it draws one static frame per state change.
- **Teardown:** `destroy()` cancels the RAF, stops the microphone tracks, removes listeners and calls
  `WEBGL_lose_context`. It also runs automatically on `pagehide`.
- **Production wiring (planned, not implemented):**
  - VAD speech start → listening;
  - ASR partials → transcribing;
  - model turn → thinking;
  - tool call → executing;
  - TTS playback → speaking;
  - barge-in → interrupted;
  - handoff event → handoff;
  - WebSocket/ASR/TTS failure → error.
  The production voice pages already emit these events (`js/pages/voice_agent.js`).

## 8. Charts (`js/c08-charts.js`)
- **Marks:** SVG line/area and bar charts with direct labels.
  - Observed data: solid Carbon line with a Lime area fill.
  - Model output: dashed line with an interval band, never solid.
  - Negative contributions: hatched, not just a different colour.
- **Accessible alternative:** every chart has `role="img"` with a summary plus a visually hidden data table.
