# Selia — C08/C09 Owner Design Review & Approval Package

- **Branch:** `feat/selia-commercial-production`
- **Status:** **READY FOR OWNER VISUAL APPROVAL** (Zero production pages modified or replaced)
- **Interactive Preview Route:** `/app/preview_c08_selia_studio.html` ([preview_c08_selia_studio.html](file:///c:/Users/omar/Documents/Sales%20agent/src/frontend/preview_c08_selia_studio.html))
- **Motion Library:** Locally bundled, version-pinned **GSAP `3.12.7`** ([gsap.min.js](file:///c:/Users/omar/Documents/Sales%20agent/src/frontend/js/vendor/gsap.min.js), `72,304` bytes, zero external CDN, strict CSP `script-src 'self'`)

---

## 1. Approved Visual Identity Tokens Applied

| Role | Token | Hex | Usage |
|---|---|---|---|
| **Carbon** | `--selia-carbon` | `#0B0B0B` | Primary dark cards, active pills, AI sphere stage, curved mobile nav bar |
| **Lime** | `--selia-lime` | `#C5F536` | High-emphasis accent KPI, active AI FAB, sphere core, live status badges |
| **Soft Lime** | `--selia-soft-lime` | `#DFFF9A` | Preview header badge, sphere specular highlight, soft tint accents |
| **Off-White** | `--selia-offwhite` | `#F5F6F2` | Main canvas surface for calm, editorial whitespace |
| **Graphite** | `--selia-graphite` | `#292929` | Secondary dark borders and high-contrast body text |

> **Scope Boundary:** Production pages (`index.html`, `pipeline.html`, `voice_agent.html`, etc.) and the shared `app_shell.js` sidebar/logo remain **untouched** until you approve one of the directions below. Once approved, the legacy terracotta/olive sidebar tokens in `app_shell.js` will be migrated cleanly to Carbon/Lime across the whole app.

---

## 2. Three Isolated Design Explorations (Interactive Switcher)

Open `/app/preview_c08_selia_studio.html` and click the top direction pills to compare all three live:

1. **Direction A — Commercial Intelligence (`direction-a`)**
   - Dense executive analytics layout prioritizing pipeline KPIs, multi-tenant SIP telephony telemetry (`/api/v1/telephony/configs`), and MLOps predictive tables.
   - AI voice sphere remains docked as a secondary operational card.
2. **Direction B — AI-First Voice (`direction-b`)**
   - Elevates the **Organic AI Voice Sphere** and live conversational state controls to the primary focal column for voice-first commercial teams and Manager Voice Copilot workflows.
   - Commercial KPIs compact into a clean top strip.
3. **Direction C — Unified Commercial OS (`direction-c`, Default Recommended)**
   - Balanced 50/50 split combining Carbon/Lime executive KPI hierarchy (`Pipeline Commercial`, `Lignes SIP Actives`, `Barge-In SIP 300.9 ms`, `Transfert Humain Bridgé`) with the live GSAP Organic AI Sphere and real-time Telephony/MLOps operational table.

---

## 3. Local GSAP 3.12.7 Motion System & Organic AI Voice Sphere

Implemented in [preview_c08_selia_studio.js](file:///c:/Users/omar/Documents/Sales%20agent/src/frontend/js/pages/preview_c08_selia_studio.js) and [preview_c08_selia_studio.css](file:///c:/Users/omar/Documents/Sales%20agent/src/frontend/css/pages/preview_c08_selia_studio.css):

- **Rounded S Ribbon Logo Entrance:** Smooth GSAP transform entrance on load (`y` + `scale`, GPU-composited only).
- **Staggered `.js-reveal` Cards:** Subtle opacity + vertical slide entrance with `power2.out`.
- **9-State Organic AI Voice Sphere:** Interactive preview of all 9 runtime voice states:
  - `idle`, `listening`, `transcribing`, `thinking`, `executing`, `speaking`, `interrupted` (Barge-In), `handoff` (Human Transfer), `error`.
  - Each state drives distinct GSAP scale, border-radius morphing, and concentric ring pulse timelines.
- **Accessibility & Lifecycle Hygiene:**
  - Respects `window.matchMedia('(prefers-reduced-motion: reduce)')` — disables continuous GSAP loops automatically when reduced motion is preferred.
  - Cleans up all GSAP timelines on `beforeunload` (`activeSphereTl.kill()`).
- **Curved Mobile Bottom Navigation (`<= 768px`):** Floating Carbon `#0B0B0B` rounded pill dock (`border-radius: 28px`) with elevated Lime `#C5F536` `IA` action button (`Accueil · Clients · IA · Analytics · Profil`).

---

## 4. Real Rendered Chrome Evidence (4 Viewports, Zero Horizontal Overflow)

Captured via headless Chrome CDP against the live `src/frontend/` assets (`evidence/commercial/screenshots/c08/capture_report.json`):

| Viewport | Direction / State | GSAP Loaded | Horizontal Overflow (`scrollWidth > innerWidth`) | Screenshot |
|---|---|---|---|---|
| **Desktop `1440×900`** | Direction C · `speaking` | `true` (`3.12.7`) | `false` (`1440 / 1440`) | [preview_desktop_1440x900.png](file:///c:/Users/omar/Documents/Sales%20agent/evidence/commercial/screenshots/c08/preview_desktop_1440x900.png) |
| **Desktop `1440×900`** | Direction B · `listening` | `true` (`3.12.7`) | `false` (`1440 / 1440`) | [preview_direction_b_ai_1440x900.png](file:///c:/Users/omar/Documents/Sales%20agent/evidence/commercial/screenshots/c08/preview_direction_b_ai_1440x900.png) |
| **Laptop `1280×800`** | Direction A · `thinking` | `true` (`3.12.7`) | `false` (`1280 / 1280`) | [preview_laptop_1280x800.png](file:///c:/Users/omar/Documents/Sales%20agent/evidence/commercial/screenshots/c08/preview_laptop_1280x800.png) |
| **Tablet `834×1194`** | Direction C · `idle` | `true` (`3.12.7`) | `false` (`834 / 834`) | [preview_tablet_834x1194.png](file:///c:/Users/omar/Documents/Sales%20agent/evidence/commercial/screenshots/c08/preview_tablet_834x1194.png) |
| **Mobile `390×844`** | Direction C · `speaking` + Curved Mobile Nav | `true` (`3.12.7`) | `false` (`390 / 390`) | [preview_mobile_390x844.png](file:///c:/Users/omar/Documents/Sales%20agent/evidence/commercial/screenshots/c08/preview_mobile_390x844.png) |

---

## 5. Automated Security, Accessibility & Motion Hygiene Verification

- **Frontend CSP, Auth & Multi-Tenant Suite:** `408/408 PASSED` (`3.64 s`) across:
  - `tests/security/test_group_e_regressions.py` (strict `script-src 'self'`, zero inline scripts/styles, `api_client.js` loaded first, zero `X-Tenant-ID`, `PUBLIC_PAGES` intact)
  - `tests/voice/test_c05_c07_normalizer_and_tenant_telephony.py` (including real-Redis multi-worker `DistributedCallAdmission`)
  - `tests/security/test_c07_telephony_admin_and_rls.py` (live PostgreSQL 16 `FORCE RLS` under `sales_app_user`)
- **GSAP Dependency Provenance & License:**
  - Package: `gsap@3.12.7` (locally bundled at `src/frontend/js/vendor/gsap.min.js`, `72,304` bytes).
  - License: Standard GreenSock "No Charge" License (permits commercial use in free/standard SaaS frontends where end users are not charged specifically for GSAP plugins; zero paid Club GSAP plugins used; zero Three.js/WebGL overhead added).
- **Simulated Preview States vs. Live Application Data (Honest Separation):**
  - *Live API-wired:* `Pipeline Commercial` (`/api/v1/analytics/overview`), `Lignes SIP Actives` & Telephony table (`/api/v1/telephony/configs`, RS256-authenticated).
  - *Verified Measured Telemetry:* `Barge-In SIP Mesuré: 300.9 ms` (`c05_c07_live_qualification.json`), `Transfert Humain PJSIP: Bridgé 1001 <-> 1002` (`c05_handoff_outbound_recovery.json`).
  - *Interactive Preview Controls:* The 9-state Organic AI Voice Sphere buttons (`idle` through `error`) and 3-direction switcher (`A / B / C`) are interactive design-review controls clearly badged `PREVIEW`; once approved, the sphere binds directly to live Voice WebSocket / AudioSocket session events.
- **Reduced Motion & Cleanup:** `window.matchMedia('(prefers-reduced-motion: reduce)')` bypasses continuous GSAP loops; `beforeunload` kills active GSAP timelines (`activeSphereTl.kill()`).
- **Reference Benchmark Patterns Inspected:** High-contrast Carbon/Lime executive fintech & AI-assistant patterns (FinCrew-style curved mobile tab bar + floating center action pill, clean bento KPI hierarchy, and ambient organic voice orb inspired by modern AI voice interfaces on Refero/Mobbin/Godly/Awwwards) adapted strictly to Selia's own brand identity without copying third-party branding.

---

## 6. Proposed Combined Direction & Owner Decision Requested

### Proposed Unified Direction (Proposal Only — Pending Owner Approval)
Rather than forcing one layout across every workflow, we propose combining the three verified directions into one cohesive design system using the approved Selia palette (`#0B0B0B`, `#C5F536`, `#DFFF9A`, `#F5F6F2`, `#292929`), rounded S ribbon logo, locally bundled GSAP `3.12.7`, and curved mobile navigation:

- **Direction C — Unified Commercial OS:** Primary application shell, navigation chrome, and overview home.
- **Direction A — Commercial Intelligence:** Executive dashboards, pipeline analytics, multi-tenant telephony tables, and MLOps/predictive intelligence views.
- **Direction B — AI-First Voice:** Immersive Customer Voice Agent, Manager Voice Copilot, and Omnichannel Inbox workspaces centered on the 9-state Organic AI Voice Sphere.

> **Approval Gate Preserved:** Zero production pages (`src/frontend/*.html`) have been migrated yet. Please confirm whether you approve **Direction A**, **Direction B**, **Direction C**, or the **Proposed Combined Direction (C shell + A analytics + B voice/AI)** before we begin the production rollout.
