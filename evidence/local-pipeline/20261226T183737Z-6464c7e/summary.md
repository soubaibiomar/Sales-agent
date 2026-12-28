# Local pipeline run 20261226T183737Z-6464c7e

- **Verdict:** ACCEPTED
- **Commit:** `6464c7ea8d015ade2d7015e297590591871f4e7a` on `feat/selia-commercial-production`
- **Image:** `selia/sales-ai-platform:6464c7e` (id `sha256:95c5be823e445e9a8bdc1662e48c0e6a07cc4f71560c7ec25a189b52c2207f24`)

| # | Stage | Status | Exit | Duration (s) | Timeout (s) |
|---|---|---|---|---|---|
| 1 | Environment preflight | PASS | 0 | 6.4 | 180 |
| 2 | Infrastructure readiness (isolated TEST stack) | PASS | 0 | 11.6 | 300 |
| 3 | Dependency verification | PASS | 0 | 3.0 | 180 |
| 4 | Database migration validation | PASS | 0 | 2.7 | 300 |
| 5 | Code quality checks | PASS | 0 | 7.2 | 300 |
| 6 | Static security analysis (Bandit) | PASS | 0 | 3.0 | 600 |
| 7 | Dependency vulnerability scan (pip-audit, native lockfiles) | PASS | 0 | 33.8 | 900 |
| 8 | Git secret scan (full reachable history) | PASS | 0 | 22.3 | 900 |
| 9 | Full regression suite (real local AI + voice) | PASS | 0 | 753.8 | 3600 |
| 10 | Real PostgreSQL integration (RLS, migrations, tenancy) | PASS | 0 | 0.3 | 60 |
| 11 | Real Redis and MinIO integration | PASS | 0 | 2.5 | 120 |
| 12 | Real Ollama integration (4B / 9B, VRAM exclusion) | PASS | 0 | 42.7 | 900 |
| 13 | RAG integration (embeddings, isolation, ACL) | PASS | 0 | 2.8 | 300 |
| 14 | Voice AI integration (Piper TTS -> faster-whisper ASR) | PASS | 0 | 48.1 | 900 |
| 15 | Group A exploit regression probes | PASS | 0 | 17.2 | 600 |
| 16 | Current remediation-group acceptance tests | PASS | 0 | 0.2 | 60 |
| 17 | Docker image build (versioned) | PASS | 0 | 15.0 | 2400 |
| 18 | Container vulnerability scan (Trivy) | PASS | 0 | 11.2 | 1800 |
| 19 | SBOM generation (SPDX) | PASS | 0 | 5.6 | 900 |
| 20 | Local deployment verification (ephemeral staging stack) | PASS | 0 | 171.8 | 900 |
| 21 | Final acceptance report | PASS | | | |
