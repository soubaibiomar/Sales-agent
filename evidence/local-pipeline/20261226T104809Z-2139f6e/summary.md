# Local pipeline run 20261226T104809Z-2139f6e

- **Verdict:** ACCEPTED
- **Commit:** `2139f6ed7b88f3c040bed7c29eb4b9e48bf97607` on `feat/selia-commercial-production`
- **Image:** `selia/sales-ai-platform:2139f6e` (id `sha256:8d2570d859219d541b1bf88adf60ab2f3b672c62f3b3e6b220ea32174ba3b6fe`)

| # | Stage | Status | Exit | Duration (s) | Timeout (s) |
|---|---|---|---|---|---|
| 1 | Environment preflight | PASS | 0 | 4.9 | 180 |
| 2 | Infrastructure readiness (isolated TEST stack) | PASS | 0 | 11.5 | 300 |
| 3 | Dependency verification | PASS | 0 | 1.5 | 180 |
| 4 | Database migration validation | PASS | 0 | 2.5 | 300 |
| 5 | Code quality checks | PASS | 0 | 5.0 | 300 |
| 6 | Static security analysis (Bandit) | PASS | 0 | 2.9 | 600 |
| 7 | Dependency vulnerability scan (pip-audit, native lockfiles) | PASS | 0 | 27.4 | 900 |
| 8 | Git secret scan (full reachable history) | PASS | 0 | 0.7 | 900 |
| 9 | Full regression suite (real local AI + voice) | PASS | 0 | 387.8 | 3600 |
| 10 | Real PostgreSQL integration (RLS, migrations, tenancy) | PASS | 0 | 0.2 | 60 |
| 11 | Real Redis and MinIO integration | PASS | 0 | 1.2 | 120 |
| 12 | Real Ollama integration (4B / 9B, VRAM exclusion) | PASS | 0 | 41.0 | 900 |
| 13 | RAG integration (embeddings, isolation, ACL) | PASS | 0 | 2.4 | 300 |
| 14 | Voice AI integration (Piper TTS -> faster-whisper ASR) | PASS | 0 | 14.4 | 900 |
| 15 | Group A exploit regression probes | PASS | 0 | 10.4 | 600 |
| 16 | Current remediation-group acceptance tests | PASS | 0 | 0.1 | 60 |
| 17 | Docker image build (versioned) | PASS | 0 | 4.8 | 2400 |
| 18 | Container vulnerability scan (Trivy) | PASS | 0 | 2.8 | 1800 |
| 19 | SBOM generation (SPDX) | PASS | 0 | 0.8 | 900 |
| 20 | Local deployment verification (ephemeral staging stack) | PASS | 0 | 178.2 | 900 |
| 21 | Final acceptance report | PASS | | | |
