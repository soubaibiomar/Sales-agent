# Local pipeline run 20261222T160313Z-c5aab69

- **Verdict:** ACCEPTED
- **Commit:** `c5aab694ab5876238d7bcaa6a3fe2edb50e6423f` on `feat/selia-commercial-production`
- **Image:** `selia/sales-ai-platform:c5aab69` (id `sha256:6fd30f84c653a58aa9c51b5332ede28ee88497aad243ff247a22c6b5c2876e99`)

| # | Stage | Status | Exit | Duration (s) | Timeout (s) |
|---|---|---|---|---|---|
| 1 | Environment preflight | PASS | 0 | 1.6 | 180 |
| 2 | Infrastructure readiness (isolated TEST stack) | PASS | 0 | 12.1 | 300 |
| 3 | Dependency verification | PASS | 0 | 1.3 | 180 |
| 4 | Database migration validation | PASS | 0 | 2.1 | 300 |
| 5 | Code quality checks | PASS | 0 | 4.1 | 300 |
| 6 | Static security analysis (Bandit) | PASS | 0 | 2.8 | 600 |
| 7 | Dependency vulnerability scan (pip-audit) | PASS | 0 | 16.1 | 900 |
| 8 | Git secret scan (full reachable history) | PASS | 0 | 0.5 | 900 |
| 9 | Full regression suite (real local AI + voice) | PASS | 0 | 282.1 | 3600 |
| 10 | Real PostgreSQL integration (RLS, migrations, tenancy) | PASS | 0 | 0.1 | 60 |
| 11 | Real Redis and MinIO integration | PASS | 0 | 0.8 | 120 |
| 12 | Real Ollama integration (4B / 9B, VRAM exclusion) | PASS | 0 | 31.0 | 900 |
| 13 | RAG integration (embeddings, isolation, ACL) | PASS | 0 | 2.2 | 300 |
| 14 | Voice AI integration (Piper TTS -> faster-whisper ASR) | PASS | 0 | 14.6 | 900 |
| 15 | Group A exploit regression probes | PASS | 0 | 9.8 | 600 |
| 16 | Current remediation-group acceptance tests | PASS | 0 | 0.1 | 60 |
| 17 | Docker image build (versioned) | PASS | 0 | 105.4 | 2400 |
| 18 | Container vulnerability scan (Trivy) | PASS | 0 | 48.0 | 1800 |
| 19 | SBOM generation (SPDX) | PASS | 0 | 6.9 | 900 |
| 20 | Local deployment verification (ephemeral staging stack) | PASS | 0 | 145.8 | 900 |
| 21 | Final acceptance report | PASS | | | |
