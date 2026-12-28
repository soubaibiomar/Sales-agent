# SELIA — DESIGN SYSTEM (Dec 16 Carbon / Lime, V3.0)

Owner-approved direction (2026-12-16; production rollout Prompt 02/08, 2026-12-17). Supersedes V2.0 (forest green)
and the Nov 25 cream/olive/terracotta palette. Source of truth in code: `src/frontend/css/design_system.css`
(`:root` tokens). Regression guard: `tests/security/test_dec16_tokens.py`.

## 1. Principles
- **Truth over decoration.** Every number, status or AI state on screen comes from an API or a real event. Missing data
  shows an honest empty / error / unavailable state, never a placeholder figure.
- **Selective glass.** Glass is for chrome and AI panels only. Data (tables, forms, KPIs, quotes, money) stays on
  opaque, sharp surfaces.
- **AAA text.** Normal text reaches ≥ 7:1 (AGENTS.md); status is never conveyed by colour alone.
- **Purposeful motion.** GSAP entrances and state accents only, gated by reduced-motion, torn down on `pagehide`.

## 2. Tokens

### 2.1 Raw palette
| Token | Hex | Role |
|---|---|---|
| `--selia-carbon` | `#0B0B0B` | primary ink, primary buttons, dark surfaces |
| `--selia-graphite` | `#292929` | secondary ink, dark raised surfaces |
| `--selia-lime` | `#C5F536` | accent **fill** (buttons, active pills, dock action), accent ink on dark |
| `--selia-soft-lime` | `#DFFF9A` | highlight fill / highlight ink on dark |
| `--selia-offwhite` | `#F5F6F2` | canvas, ink on dark |
| `--selia-lime-ink` | `#3D5300` | lime-family text on light surfaces (link / accent text) |
| `--selia-lime-tint` | `#EEF9C9` | lime tint fill (icon chips, selected rows) |

### 2.2 Semantic layer (names kept from earlier versions so every page inherits)
| Token | Value | Use |
|---|---|---|
| `--s-bg` | Off-white | page canvas |
| `--s-surface` / `--s-surface-2` | `#FFFFFF` / `#EEEFEA` | cards / insets, table headers |
| `--s-border` / `--s-border-strong` | `#E1E3DC` / `#C9CCC2` | dividers / inputs |
| `--s-text` / `--s-text-2` / `--s-text-3` | Carbon / Graphite / `#4A4D46` | text hierarchy |
| `--s-dark`, `--s-dark-2`, `--s-on-dark`, `--s-on-dark-2` | Carbon, `#1A1A1A`, Off-white, `#B9BCB3` | dark bands (sidebar, hero, voice stage) |
| `--s-ok` / `--s-ok-bg` | `#18501C` / `#E4F2E1` | success |
| `--s-warn` / `--s-warn-bg` | `#6B3C00` / `#FBEBD2` | warning |
| `--s-danger` / `--s-danger-bg` | `#8E1C15` / `#F9E0DD` | critical |
| `--s-info` / `--s-info-bg` | `#1D4787` / `#E2EAF6` | informational |
| `--focus-ring` | `0 0 0 2px Carbon, 0 0 0 5px Lime 85%` | focus on light |
| `--focus-ring-dark` | `0 0 0 2px Lime` | focus on dark |
| `--glass-light-bg` / `--glass-dark-bg` | Off-white 72 % / Carbon 78 % | glass fills |
| `--glass-blur` | `saturate(160%) blur(14px)` | glass backdrop |
| `--chart-cat-1..6` | `#5E8C00 #2F6FD6 #E0731F #0E9C8A #8A5CD6 #C99A00` | categorical series (validated) |
| `--chart-other` | `#9EA198` | "Autres" / non-highlighted bars |

### 2.3 Contrast (WCAG 2.x, computed; enforced by tests)
| Pair | Ratio |
|---|---|
| Carbon on Off-white | 18.13 |
| Graphite on Off-white | 13.40 |
| `#4A4D46` on Off-white | 7.93 |
| Lime on Carbon | 15.45 |
| Lime on Graphite | 11.42 |
| Carbon on Lime | 15.45 |
| Off-white on Carbon | 18.13 |
| `#B9BCB3` on Carbon / on lightest voice-stage stop `#26310F` | 10.22 / 7.14 |
| Status inks on their tints | all ≥ 7:1 |
| **Lime on Off-white** | **1.17 — forbidden as text, icon or thin line** |
| **Soft Lime on Off-white** | **1.02 — tint fill only** |

## 3. Brand
- **Logo:** rounded S-ribbon — Carbon rounded tile (rx 18/64), Lime ribbon stroke, Soft Lime dot. Rendered by
  `js/app_shell.js` (`logoMarkup`, `data-logo="s-ribbon"`), also inline in `login.html` and `quote_view.html`.
- **Typography:** Inter / system sans; page titles 800 weight, tight tracking; eyebrows uppercase 11–12 px.

## 4. Shell
- **Sidebar (desktop):** opaque Carbon, Lime active pill with Carbon text, Lime focus ring.
- **Topbar:** light glass (sticky), search, notifications, account.
- **Mobile (≤ 900 px) — Option 05 Curved Action:** floating Carbon glass dock, order
  `Accueil · Clients · [+ Créer rapidement] · Analyses · Profil`; curved notch (radial mask) holding a raised 60 px
  Lime action button; 52 px targets; `aria-current` on the active tab; safe-area insets.
- **Quick-create sheet:** glass sheet, `aria-expanded`/`aria-controls` on the action, focus trapped, Escape closes and
  returns focus.
- **Skip link** "Aller au contenu" is the first focusable element on every page.

## 5. Glass rules
- Allowed: topbar, mobile dock, quick-create sheet, popovers/menus, voice transcript panels (`.glass-panel`).
- Forbidden (test-enforced): `.card`, `.data-table`, `.form-control`, `.kpi-card`.
- Fallbacks: `@supports not (backdrop-filter)` and `prefers-reduced-transparency: reduce` → opaque surfaces;
  `forced-colors: active` → system colours, borders kept.

## 6. Truthful AI sphere (`js/ai_sphere.js`, `css/ai_sphere.css`)
States: `offline · connecting · idle · listening · thinking · speaking · interrupted · handoff · error`.
- Pure state machine; only page code calls `set(state, reason)` from real events; no timers, no self-driven activity.
- `role="status"` `aria-live="polite"` French label; the orb is `aria-hidden`.
- Voice agent wiring: start → connecting; session live with microphone streaming → listening (text-only session →
  idle "Micro indisponible : saisie texte"); `VAD_SPEECH_START` → listening; `VAD_SPEECH_STOP` / text turn → thinking;
  audio playing → speaking; `BARGE_IN_*` → interrupted; handoff → handoff; socket error / unexpected close → error;
  end → offline.
- Copilot wiring: idle → thinking while the command is in flight → idle, or error.

## 7. Motion (`js/motion.js`, vendored GSAP 3.12.7)
- `gsap.matchMedia()` with `(prefers-reduced-motion: no-preference)` (14 px rise, 0.35 s, total stagger 0.25 s, max 16
  targets) and `(prefers-reduced-motion: reduce)` (opacity only, 0.15 s).
- Reverted on `pagehide`; no-op without GSAP. Sphere accents also gated; CSS animations disabled under reduced motion.

## 8. Charts (`js/charts.js`)
- Single series: Carbon 2 px line, Lime gradient area, last point Lime with Carbon stroke.
- Categorical: `--chart-cat-*` in fixed order, colour follows the entity; > 3–5 entities fold into "Autres".
- Every chart has a visually-hidden data table; grid/axes are `aria-hidden`; legends carry values.

## 9. Layout directions
- **C — Unified Commercial OS:** shell and home (Carbon hero band, KPI bento, charts, activity).
- **A — Commercial Intelligence:** analytics (dense opaque cards).
- **B — AI-First Voice:** voice agent and copilot (dark stage with sphere, glass transcript, opaque settings).

## 10. Responsive
- ≥ 1200 px: 3-column voice layout; ≤ 1200 px: 2 columns; ≤ 900 px: single column, mobile dock, hero actions full
  width, decorative marks hidden. No horizontal overflow at 375 px (verified).

## Precision layer (C16)

Working pages are solid; glass is kept for layers that float (top bar, palette, drawer, dock, sheets) and the dark AI stage, with one blur per
stack. To move a page to this layer:

1. Load `css/selia_precision.css` right after `css/design_system.css`, and `js/precision.js` right after `js/app_shell.js`.
2. Put `class="content-wrapper px"` on `<main>`.

| Need | Use |
|---|---|
| Radius, hairline, row density, timing | `--px-r`, `--px-r-sm`, `--px-line`, `--px-row-y`, `--px-fast` (120 ms), `--px-base` (180 ms) |
| Figures, notes, history | `.px-lines`, `.px-pills`, `.px-note`, `.px-timeline`, `.section-head`, `.row-open` |
| Action the role or record does not allow | `SeliaPrecision.gate(el, permission, reason)`, `lockAttrs(reason)`: visible, focusable, explained, blocked |
| Detail panel | `SeliaPrecision.openDrawer({title, sub, body})`; in a list page, `onOpen` with `tr[data-open]` |
| Show at once, undo on refusal | `SeliaPrecision.optimistic({apply, call, commit, rollback})` |
| Failed read, 403 or outage | `SalesViews.failRow(tbody, cols, res)`, `failHtml(res)`: "Accès restreint" on 403, an error otherwise; `restrictedRow(tbody, cols)`; on flagship pages `SeliaFX.failure(res, title)` |
| Refused action | `SalesViews.actionError(res, {409: '…'})`: tells missing code, four-eyes rule and role apart |
| Second list on a page | `onSide(ctx, names)` and `ctx.<key>Res` in `SeliaList.mount`; a figure that could not be read is `—`, never 0 |
| Block with no meaning when refused | `data-panel`, hidden by the page script |
| Totals | `SalesViews.sumMad(rows, key)`: never adds two currencies |

Phase A covers the 8 commercial pages, Phase B the 20 secondary ones. `login` and `quote_view` have no shell, so they load the CSS only.
Motion stays in `js/motion.js` (shared entrances) and `js/selia-motion.js` (pages that direct their own sequence, such as
`login.html`: 460 ms entrance, `gsap.context()`): transform and opacity only, off under reduced motion.
One exception: the login page redraws its small decorative voice lines continuously (`js/pages/login_wave.js`), with a pause button.

Checks: `tests/frontend/test_c16_phase_a.mjs`, `test_c16_phase_b.mjs`, and `scripts/c16/live_ui_check.mjs` against a stack seeded by
`scripts/c16/seed_ui_stack.py`, then `seed_phase_b.py` for Phase B.
