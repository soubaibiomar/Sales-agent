# Local pipeline run 20261223T102629Z-ebdaf12

- **Verdict:** ACCEPTED
- **Commit:** `ebdaf128d541ac64aad6c02a3657187da2d0f89a` on `feat/selia-commercial-production`
- **Image:** `selia/sales-ai-platform:ebdaf12` (id `sha256:c31b6b191138858deecf6f0e18830204094dbaf18a3eabc1a1b2f609ab5e7b0b`)

| # | Stage | Status | Exit | Duration (s) | Timeout (s) |
|---|---|---|---|---|---|
| 1 | Environment preflight | PASS | 0 | 2.6 | 180 |
| 2 | Infrastructure readiness (isolated TEST stack) | PASS | 0 | 14.9 | 300 |
| 3 | Dependency verification | PASS | 0 | 3.7 | 180 |
| 4 | Database migration validation | PASS | 0 | 3.6 | 300 |
| 5 | Code quality checks | PASS | 0 | 6.6 | 300 |
| 6 | Static security analysis (Bandit) | PASS | 0 | 4.0 | 600 |
| 7 | Dependency vulnerability scan (pip-audit, native lockfiles) | PASS | 0 | 33.1 | 900 |
| 8 | Git secret scan (full reachable history) | PASS | 0 | 0.9 | 900 |
| 9 | Full regression suite (real local AI + voice) | PASS | 0 | 410.8 | 3600 |
| 10 | Real PostgreSQL integration (RLS, migrations, tenancy) | PASS | 0 | 0.2 | 60 |
| 11 | Real Redis and MinIO integration | PASS | 0 | 1.2 | 120 |
| 12 | Real Ollama integration (4B / 9B, VRAM exclusion) | PASS | 0 | 36.0 | 900 |
| 13 | RAG integration (embeddings, isolation, ACL) | PASS | 0 | 2.6 | 300 |
| 14 | Voice AI integration (Piper TTS -> faster-whisper ASR) | PASS | 0 | 18.2 | 900 |
| 15 | Group A exploit regression probes | PASS | 0 | 10.3 | 600 |
| 16 | Current remediation-group acceptance tests | PASS | 0 | 0.2 | 60 |
| 17 | Docker image build (versioned) | PASS | 0 | 4.1 | 2400 |
| 18 | Container vulnerability scan (Trivy) | PASS | 0 | 8.8 | 1800 |
| 19 | SBOM generation (SPDX) | PASS | 0 | 6.3 | 900 |
| 20 | Local deployment verification (ephemeral staging stack) | PASS | 0 | 137.1 | 900 |
| 21 | Final acceptance report | PASS | | | |
