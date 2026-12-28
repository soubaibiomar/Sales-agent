# Local pipeline run 20261202T101205Z-ff99859

- **Verdict:** ACCEPTED
- **Commit:** `ff9985902d65b4b3881d8e0b0a064ac9b207ffc7` on `fix/group-a-p0-remediation`
- **Image:** `selia/sales-ai-platform:ff99859` (id `sha256:8eaa9e3bae5c29ff0c2ea64ffb5fd09d53589930f58f47df3b79f3abbedeae45`)

| # | Stage | Status | Exit | Duration (s) | Timeout (s) |
|---|---|---|---|---|---|
| 1 | Environment preflight | PASS | 0 | 6.0 | 180 |
| 2 | Infrastructure readiness (isolated TEST stack) | PASS | 0 | 12.7 | 300 |
| 3 | Dependency verification | PASS | 0 | 3.8 | 180 |
| 4 | Database migration validation | PASS | 0 | 3.0 | 300 |
| 5 | Code quality checks | PASS | 0 | 3.5 | 300 |
| 6 | Static security analysis (Bandit) | PASS | 0 | 2.5 | 600 |
| 7 | Dependency vulnerability scan (pip-audit) | PASS | 0 | 29.8 | 900 |
| 8 | Git secret scan (full reachable history) | PASS | 0 | 18.7 | 900 |
| 9 | Full regression suite (real local AI + voice) | PASS | 0 | 404.3 | 3600 |
| 10 | Real PostgreSQL integration (RLS, migrations, tenancy) | PASS | 0 | 0.3 | 60 |
| 11 | Real Redis and MinIO integration | PASS | 0 | 1.8 | 120 |
| 12 | Real Ollama integration (4B / 9B, VRAM exclusion) | PASS | 0 | 133.9 | 900 |
| 13 | RAG integration (embeddings, isolation, ACL) | PASS | 0 | 5.2 | 300 |
| 14 | Voice AI integration (Piper TTS -> faster-whisper ASR) | PASS | 0 | 29.6 | 900 |
| 15 | Group A exploit regression probes | PASS | 0 | 7.2 | 600 |
| 16 | Current remediation-group acceptance tests | PASS | 0 | 0.1 | 60 |
| 17 | Docker image build (versioned) | PASS | 0 | 4.6 | 2400 |
| 18 | Container vulnerability scan (Trivy) | PASS | 0 | 2.6 | 1800 |
| 19 | SBOM generation (SPDX) | PASS | 0 | 1.2 | 900 |
| 20 | Local deployment verification (ephemeral staging stack) | PASS | 0 | 103.5 | 900 |
| 21 | Final acceptance report | PASS | | | |
