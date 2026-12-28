# Local pipeline run 20261226T101025Z-e751d0b

- **Verdict:** ACCEPTED
- **Commit:** `e751d0b2d4ed3551a38cf0dd65a7c190e8f67e61` on `feat/selia-commercial-production`
- **Image:** `selia/sales-ai-platform:e751d0b` (id `sha256:16349e2255b13553b24d968473d80c696d03b68d576933f37987d664f13821e1`)

| # | Stage | Status | Exit | Duration (s) | Timeout (s) |
|---|---|---|---|---|---|
| 1 | Environment preflight | PASS | 0 | 2.1 | 180 |
| 2 | Infrastructure readiness (isolated TEST stack) | PASS | 0 | 11.9 | 300 |
| 3 | Dependency verification | PASS | 0 | 2.4 | 180 |
| 4 | Database migration validation | PASS | 0 | 2.5 | 300 |
| 5 | Code quality checks | PASS | 0 | 5.0 | 300 |
| 6 | Static security analysis (Bandit) | PASS | 0 | 2.9 | 600 |
| 7 | Dependency vulnerability scan (pip-audit, native lockfiles) | PASS | 0 | 20.8 | 900 |
| 8 | Git secret scan (full reachable history) | PASS | 0 | 0.6 | 900 |
| 9 | Full regression suite (real local AI + voice) | PASS | 0 | 399.7 | 3600 |
| 10 | Real PostgreSQL integration (RLS, migrations, tenancy) | PASS | 0 | 0.2 | 60 |
| 11 | Real Redis and MinIO integration | PASS | 0 | 1.1 | 120 |
| 12 | Real Ollama integration (4B / 9B, VRAM exclusion) | PASS | 0 | 27.7 | 900 |
| 13 | RAG integration (embeddings, isolation, ACL) | PASS | 0 | 2.5 | 300 |
| 14 | Voice AI integration (Piper TTS -> faster-whisper ASR) | PASS | 0 | 14.7 | 900 |
| 15 | Group A exploit regression probes | PASS | 0 | 9.4 | 600 |
| 16 | Current remediation-group acceptance tests | PASS | 0 | 0.1 | 60 |
| 17 | Docker image build (versioned) | PASS | 0 | 66.2 | 2400 |
| 18 | Container vulnerability scan (Trivy) | PASS | 0 | 12.5 | 1800 |
| 19 | SBOM generation (SPDX) | PASS | 0 | 6.8 | 900 |
| 20 | Local deployment verification (ephemeral staging stack) | PASS | 0 | 160.6 | 900 |
| 21 | Final acceptance report | PASS | | | |
