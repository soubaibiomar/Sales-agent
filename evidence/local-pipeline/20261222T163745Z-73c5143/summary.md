# Local pipeline run 20261222T163745Z-73c5143

- **Verdict:** ACCEPTED
- **Commit:** `73c5143a03fa6438ddbbb84e7790a10bb5dd23ae` on `feat/selia-commercial-production`
- **Image:** `selia/sales-ai-platform:73c5143` (id `sha256:162a4180030a67c6c37b2df51a9eea7f0fee365dc3b2fce98f1b1f528e0b2961`)

| # | Stage | Status | Exit | Duration (s) | Timeout (s) |
|---|---|---|---|---|---|
| 1 | Environment preflight | PASS | 0 | 3.9 | 180 |
| 2 | Infrastructure readiness (isolated TEST stack) | PASS | 0 | 12.3 | 300 |
| 3 | Dependency verification | PASS | 0 | 1.6 | 180 |
| 4 | Database migration validation | PASS | 0 | 2.8 | 300 |
| 5 | Code quality checks | PASS | 0 | 6.0 | 300 |
| 6 | Static security analysis (Bandit) | PASS | 0 | 3.2 | 600 |
| 7 | Dependency vulnerability scan (pip-audit) | PASS | 0 | 27.6 | 900 |
| 8 | Git secret scan (full reachable history) | PASS | 0 | 2.0 | 900 |
| 9 | Full regression suite (real local AI + voice) | PASS | 0 | 597.3 | 3600 |
| 10 | Real PostgreSQL integration (RLS, migrations, tenancy) | PASS | 0 | 0.4 | 60 |
| 11 | Real Redis and MinIO integration | PASS | 0 | 6.9 | 120 |
| 12 | Real Ollama integration (4B / 9B, VRAM exclusion) | PASS | 0 | 58.1 | 900 |
| 13 | RAG integration (embeddings, isolation, ACL) | PASS | 0 | 2.3 | 300 |
| 14 | Voice AI integration (Piper TTS -> faster-whisper ASR) | PASS | 0 | 20.3 | 900 |
| 15 | Group A exploit regression probes | PASS | 0 | 10.7 | 600 |
| 16 | Current remediation-group acceptance tests | PASS | 0 | 0.1 | 60 |
| 17 | Docker image build (versioned) | PASS | 0 | 5.8 | 2400 |
| 18 | Container vulnerability scan (Trivy) | PASS | 0 | 4.1 | 1800 |
| 19 | SBOM generation (SPDX) | PASS | 0 | 0.7 | 900 |
| 20 | Local deployment verification (ephemeral staging stack) | PASS | 0 | 158.2 | 900 |
| 21 | Final acceptance report | PASS | | | |
