# Selia — Native Moroccan Darija (`ary`) TTS Research & Licensing Evaluation (Task 08)

- **Branch:** `feat/selia-commercial-production`
- **Current Disposition:** **`PARTIAL` (Existing Piper Fallback Preserved — Native Moroccan Darija TTS Not Yet Qualified)**
- **Evaluation Date:** 2026-12-13

---

## 1. Hardware & Architectural Constraints (Invariant 9)

- **Host Envelope:** Intel Core i7-13620H, NVIDIA RTX 4060 Laptop (8 GB VRAM), 16 GB DDR5 RAM.
- **Strict VRAM Rule:** `qwen3.5:4b` (default) and `qwen3.5:9b-q4_K_M` (on-demand) own GPU VRAM exclusively. Auxiliary TTS models **must run on CPU** with low latency (target `< 500 ms` per sentence chunk for streaming RTP) and must carry a **verified commercially permissive license** (MIT / Apache 2.0 / BSD).

---

## 2. Candidate Evaluation Matrix

| Candidate | Dialect Coverage (`ary`) | FR–Darija Code-Switching | Local CPU Inference | License | Commercial Verdict |
|---|---|---|---|---|---|
| **Piper (`ar_JO-kareem-medium` + `fr_FR-siwis-medium`)** *(Current Baseline)* | MSA / Levantine Arabic (`pronunciation_approximate` for Darija) | Split by language segment (`fr-FR` vs `ar-MA`) | **Verified (`PASS`)** — ONNX CPU `< 300 ms/sentence` | **MIT** | **PRESERVED FALLBACK** (Production-safe license & latency) |
| **Meta MMS-TTS (`facebook/mms-tts-ara`)** | Primarily MSA (VITS) | Poor | CPU-feasible (VITS) | **`CC-BY-NC-4.0`** (Non-Commercial) | **REJECTED** — Non-commercial license prohibits SaaS deployment |
| **AtlasIA (`atlasia/moulsot`, `Transliteration-Moroccan-Darija`)** | Native Moroccan Darija (`ary`) — **ASR & Transliteration only** (no dedicated production TTS checkpoint published) | Strong on ASR/NLP | CPU-feasible (on-demand RAM) | Open-source per repo | **COMPLEMENTARY** — Useful for Darija ASR/transliteration, not TTS |
| **Community Darija Fine-tunes (`oddadmix/lahgtna-omnivoice-v2`, `Oussamamaat/golha-darija-tts`)** | Explicitly targets Moroccan Darija (`ary`) | Promising FR-Darija code-switching | **NOT TESTED** (Transformer/diffusion backbones may exceed CPU real-time budget or require GPU VRAM) | Community repos (per-model & base-weight license audit required) | **CANDIDATE FOR FUTURE BENCHMARK** — Do not adopt until license, CPU latency, and audio intelligibility are empirically verified |

---

## 3. Acceptance Gate Before Claiming Native Moroccan Darija TTS

Before upgrading C03 from `PARTIAL` to `PASS` for Moroccan Darija TTS, a candidate model must pass all 5 gates:
1. **Verified Commercial License:** Both base weights and fine-tune adapters confirmed MIT / Apache 2.0 (zero `CC-BY-NC` contamination).
2. **CPU-Only Execution:** Runs strictly on host CPU (`0 MB` GPU VRAM used, preserving Invariant 9).
3. **Streaming Latency:** First sentence synthesized in `< 1,000 ms` on Intel i7-13620H CPU.
4. **Commercial Vocabulary & Code-Switching:** Intelligible pronunciation of Moroccan commercial terms (*devis, dirhams, panneau solaire, livraison, Casablanca, commande*) in Arabic-script Darija and FR–Darija code-switching.
5. **Audio Evidence:** Recorded `.wav` samples verified by human listening and ASR round-trip intelligibility.
