# Local pipeline run 20261203T142214Z-2361a9a

- **Verdict:** ACCEPTED
- **Commit:** `2361a9a9a414b0ac49870d494ff778578b2742f4` on `fix/group-a-p0-remediation`
- **Image:** `selia/sales-ai-platform:2361a9a` (id `sha256:b3451cb68ebe251771a4bc2e945ffe4e6b3e01ddebe2587aa4f30d07883aa3d9`)

| # | Stage | Status | Exit | Duration (s) | Timeout (s) |
|---|---|---|---|---|---|
| 1 | Environment preflight | PASS | 0 | 3.4 | 180 |
| 2 | Infrastructure readiness (isolated TEST stack) | PASS | 0 | 12.6 | 300 |
| 3 | Dependency verification | PASS | 0 | 1.8 | 180 |
| 4 | Database migration validation | PASS | 0 | 3.7 | 300 |
| 5 | Code quality checks | PASS | 0 | 2.7 | 300 |
| 6 | Static security analysis (Bandit) | PASS | 0 | 2.1 | 600 |
| 7 | Dependency vulnerability scan (pip-audit) | PASS | 0 | 28.7 | 900 |
| 8 | Git secret scan (full reachable history) | PASS | 0 | 0.9 | 900 |
| 9 | Full regression suite (real local AI + voice) | PASS | 0 | 236.7 | 3600 |
| 10 | Real PostgreSQL integration (RLS, migrations, tenancy) | PASS | 0 | 0.2 | 60 |
| 11 | Real Redis and MinIO integration | PASS | 0 | 1.0 | 120 |
| 12 | Real Ollama integration (4B / 9B, VRAM exclusion) | PASS | 0 | 32.8 | 900 |
| 13 | RAG integration (embeddings, isolation, ACL) | PASS | 0 | 3.4 | 300 |
| 14 | Voice AI integration (Piper TTS -> faster-whisper ASR) | PASS | 0 | 16.9 | 900 |
| 15 | Group A exploit regression probes | PASS | 0 | 5.2 | 600 |
| 16 | Current remediation-group acceptance tests | PASS | 0 | 0.1 | 60 |
| 17 | Docker image build (versioned) | PASS | 0 | 106.6 | 2400 |
| 18 | Container vulnerability scan (Trivy) | PASS | 0 | 19.4 | 1800 |
| 19 | SBOM generation (SPDX) | PASS | 0 | 11.2 | 900 |
| 20 | Local deployment verification (ephemeral staging stack) | PASS | 0 | 241.0 | 900 |
| 21 | Final acceptance report | PASS | | | |
