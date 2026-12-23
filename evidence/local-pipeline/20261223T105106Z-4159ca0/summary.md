# Local pipeline run 20261223T105106Z-4159ca0

- **Verdict:** ACCEPTED
- **Commit:** `4159ca0cfbf4e103fa85ab3a6461f8214d197fb8` on `feat/selia-commercial-production`
- **Image:** `selia/sales-ai-platform:4159ca0` (id `sha256:6a2c76e83c128a1de0909f0a9379014d54b66a788457182bf12af451685da9a8`)

| # | Stage | Status | Exit | Duration (s) | Timeout (s) |
|---|---|---|---|---|---|
| 1 | Environment preflight | PASS | 0 | 2.4 | 180 |
| 2 | Infrastructure readiness (isolated TEST stack) | PASS | 0 | 12.1 | 300 |
| 3 | Dependency verification | PASS | 0 | 2.4 | 180 |
| 4 | Database migration validation | PASS | 0 | 2.7 | 300 |
| 5 | Code quality checks | PASS | 0 | 5.2 | 300 |
| 6 | Static security analysis (Bandit) | PASS | 0 | 2.8 | 600 |
| 7 | Dependency vulnerability scan (pip-audit, native lockfiles) | PASS | 0 | 29.7 | 900 |
| 8 | Git secret scan (full reachable history) | PASS | 0 | 0.7 | 900 |
| 9 | Full regression suite (real local AI + voice) | PASS | 0 | 526.4 | 3600 |
| 10 | Real PostgreSQL integration (RLS, migrations, tenancy) | PASS | 0 | 0.2 | 60 |
| 11 | Real Redis and MinIO integration | PASS | 0 | 2.0 | 120 |
| 12 | Real Ollama integration (4B / 9B, VRAM exclusion) | PASS | 0 | 42.8 | 900 |
| 13 | RAG integration (embeddings, isolation, ACL) | PASS | 0 | 2.7 | 300 |
| 14 | Voice AI integration (Piper TTS -> faster-whisper ASR) | PASS | 0 | 20.6 | 900 |
| 15 | Group A exploit regression probes | PASS | 0 | 11.1 | 600 |
| 16 | Current remediation-group acceptance tests | PASS | 0 | 0.2 | 60 |
| 17 | Docker image build (versioned) | PASS | 0 | 6.0 | 2400 |
| 18 | Container vulnerability scan (Trivy) | PASS | 0 | 12.4 | 1800 |
| 19 | SBOM generation (SPDX) | PASS | 0 | 7.2 | 900 |
| 20 | Local deployment verification (ephemeral staging stack) | PASS | 0 | 160.2 | 900 |
| 21 | Final acceptance report | PASS | | | |
