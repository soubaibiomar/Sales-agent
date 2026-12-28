# C08/C09 — Design Research (Prompt 02/08, 2026-12-17)

Scope: research before the five isolated Selia previews (`/app/c08/`). The sources were opened in the built-in browser on
2026-12-17. Where a source could not be reviewed, that is stated; no screen is described that was not seen.

## 1. Source access log
| Source | Access | What was actually reviewed |
|---|---|---|
| Apple HIG — Materials | Full text read | Liquid Glass vs standard materials, regular vs clear variants, dimming guidance, thickness/vibrancy rules |
| WWDC25 219 "Meet Liquid Glass" | Transcript read (0:00–7:55) | Lensing, materialize-in/out, gel-like flex on touch, morphing controls, adaptive shadows/tint, thicker material at larger sizes |
| Scrolltide | Home page and component library browsed, screenshots taken | Component taxonomy (cards, navigation, loaders, 3D, buttons); "Slide to Confirm", "Toast Stack", "Dock Gallery", "Mull" (loader on dark), "Inlet" (navigation) thumbnails |
| Awwwards — Web & Interactive | Listing page read | Only the collection listing (titles and studios); individual sites were not opened |
| Refero | Home page only | Taxonomy only (Dashboard, Command palette, Sidebar & Drawer, Table, Line & Bar chart, Activity feed). Screens are behind sign-in; **not reviewed** |
| Mobbin | Home page only | Library positioning only. Screens are behind sign-in; **not reviewed** |
| Godly | **Blocked** | TLS certificate not trusted on this machine (`ERR_CERT_AUTHORITY_INVALID`); not opened |

Not reviewed in this session (so no claims about specific screens): premium financial SaaS products. Patterns named
below from general product knowledge are marked **(general knowledge)**.

## 2. Findings and how Selia adapts them

### 2.1 Material hierarchy (Apple HIG, WWDC25)
- **Finding.** Liquid Glass is a *functional layer* for controls and navigation that floats above content. Apple says not
  to use it in the content layer, to use it sparingly, and to use standard materials for structure inside content.
  - **Selia adaptation.** Two layers.
    - *Chrome layer:* top toolbar, navigation rail, mobile dock, command palette, popovers, the voice control dock.
      Frosted / smoked / liquid glass.
    - *Content layer:* tables, records, figures, forms. Solid surfaces. A test-like rule: `.mat-solid` is mandatory for
      `table`, forms and money.
- **Finding.** "Regular" (blur + luminosity adjustment) is for text-heavy components such as sidebars and popovers.
  "Clear" is for components over rich media, with a ~35 % dimming layer when the content is bright.
  - **Selia adaptation.** *Frost* = regular light, *Smoke* = regular dark, used for text. *Liquid* = a clearer variant,
    only on the few primary floating controls over the dark AI canvas, with a built-in dimming layer (`--liquid-dim`).
- **Finding.** Thicker materials give better contrast; thinner ones keep context.
  - **Selia adaptation.** Opacity tokens follow role. Popovers and the palette use thick frost (0.84); the toolbar
    uses regular frost (0.66); the mobile dock and sheet use thick smoke (0.88). Verification showed that regular smoke
    over white content gives only 2.77:1 for secondary text, so thick smoke is required wherever dark glass can float
    over light content (7.09:1).
- **Finding.** As text scrolls under glass, shadows become more prominent and tint adapts.
  - **Selia adaptation.** The toolbar gets `data-scrolled` after 8 px of scroll, which raises its opacity and shadow.
    This is the "adaptive glass" behaviour, done with tokens rather than per-pixel sampling.
- **Finding.** Objects materialize by modulating lensing, not by fading. Controls flex on touch. Menus "pop open" from
  their button.
  - **Selia adaptation.** Popovers and the palette scale from their trigger origin (`transform-origin` set from the
    trigger rect) with a short blur-in. Liquid controls get a press "flex" (scale 0.96 → 1 with an overshoot ease).
    Reduced motion → opacity only.
- **Finding.** Larger glass looks thicker: deeper shadows and stronger refraction.
  - **Selia adaptation.** Elevation tokens `--elev-1..4` pair shadow depth with material opacity, so a bigger surface is
    a thicker material.

### 2.2 Library patterns (Scrolltide component taxonomy, Refero taxonomy)
- **Command palette** (Refero category; Linear/Raycast-style palettes, general knowledge).
  - **Selia:** Ctrl/⌘ K opens a liquid-glass palette with navigation, commercial actions and tenant switching. Keyboard
    first, `role="dialog"` with a listbox.
- **Slide to confirm** (Scrolltide button component).
  - **Selia:** not used for money. Sensitive commercial actions keep the explicit preview + approval dialog (AGENTS.md
    human approval). Noted as rejected for financial actions because it hides the amount being confirmed.
- **Toast stack** (Scrolltide card component).
  - **Selia:** notification toasts stack in the top-right frost layer, at most 3 visible, with a polite live region.
- **Dock** (Scrolltide "Dock Gallery"; Apple floating tab bars).
  - **Selia:** the floating mobile dock with a curved notch (Option 05) and a liquid central action.
- **Dark loader on noise** (Scrolltide "Mull").
  - **Selia:** loading on dark AI surfaces uses a thin progress line under the toolbar, not spinners.

### 2.3 Composition (general knowledge, not reviewed this session)
- Financial dashboards with editorial numerals (large tabular figures, small uppercase captions, one hero metric) inform
  the Executive layout: one hero figure, then a pipeline "river", then compact lists. Not every metric becomes a card.
- Narrow icon rails with hover/focus labels (developer tools and design tools) inform the 76 px rail. It keeps the
  sidebar from dominating the commercial content.

## 3. Originality guardrails
- No proprietary brand assets, layouts or names were copied. Selia keeps its own palette, its S-ribbon and French copy.
- The sphere is Selia's own GLSL form (a deformed analytic sphere with Carbon/Lime light). It does not reproduce any
  vendor's assistant orb.
- Reference sites were viewed for patterns only; no images or code were downloaded or reused.

## 4. Open research gaps
- Refero and Mobbin screens need an owner account (sign-in). Godly needs a trusted certificate path on this machine.
- No fintech product screens were reviewed this session. Recommended next: the owner signs in to Refero/Mobbin in the
  built-in browser and allows the review to be redone on "Dashboard", "Command palette" and "Tab bar" screens.
