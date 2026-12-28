# Local pipeline run 20261226T103805Z-2139f6e

- **Verdict:** REJECTED
- **Commit:** `2139f6ed7b88f3c040bed7c29eb4b9e48bf97607` on `feat/selia-commercial-production`
- **Image:** `selia/sales-ai-platform:2139f6e` (id `sha256:8f494f14b73b4009271665eb767ece203bd6a0a1da013fed2caac23396c3420b`)

| # | Stage | Status | Exit | Duration (s) | Timeout (s) |
|---|---|---|---|---|---|
| 1 | Environment preflight | PASS | 0 | 1.9 | 180 |
| 2 | Infrastructure readiness (isolated TEST stack) | PASS | 0 | 14.2 | 300 |
| 3 | Dependency verification | PASS | 0 | 1.4 | 180 |
| 4 | Database migration validation | PASS | 0 | 2.5 | 300 |
| 5 | Code quality checks | PASS | 0 | 4.9 | 300 |
| 6 | Static security analysis (Bandit) | PASS | 0 | 2.8 | 600 |
| 7 | Dependency vulnerability scan (pip-audit, native lockfiles) | PASS | 0 | 24.8 | 900 |
| 8 | Git secret scan (full reachable history) | PASS | 0 | 0.8 | 900 |
| 9 | Full regression suite (real local AI + voice) | PASS | 0 | 382.9 | 3600 |
| 10 | Real PostgreSQL integration (RLS, migrations, tenancy) | PASS | 0 | 0.2 | 60 |
| 11 | Real Redis and MinIO integration | PASS | 0 | 1.1 | 120 |
| 12 | Real Ollama integration (4B / 9B, VRAM exclusion) | PASS | 0 | 32.0 | 900 |
| 13 | RAG integration (embeddings, isolation, ACL) | PASS | 0 | 2.3 | 300 |
| 14 | Voice AI integration (Piper TTS -> faster-whisper ASR) | PASS | 0 | 14.4 | 900 |
| 15 | Group A exploit regression probes | PASS | 0 | 9.9 | 600 |
| 16 | Current remediation-group acceptance tests | PASS | 0 | 0.1 | 60 |
| 17 | Docker image build (versioned) | PASS | 0 | 4.4 | 2400 |
| 18 | Container vulnerability scan (Trivy) | PASS | 0 | 4.1 | 1800 |
| 19 | SBOM generation (SPDX) | PASS | 0 | 0.8 | 900 |
| 20 | Local deployment verification (ephemeral staging stack) | FAIL | 1 | 58.6 | 900 |
| 21 | Final acceptance report | REJECTED | | | |

## Diagnostics

### 20. Local deployment verification (ephemeral staging stack): FAIL
```
  [BAD] 1 fresh sync copies, verifies (SHA-256) and switches selia-selftest-models-9bba86ef: copy/verify failed, nothing switched: cp: error reading '/src/hf/snapshots/536b0662742c02347bc0e980a01041f333bce120/model.bin': Cannot allocate memory [11s]
  [BAD] 2 re-sync is idempotent (verify only) selia-selftest-models-9bba86ef: release 3ee340ede85ee505 verified (11 files, SHA-256) (copied, verified, switched atomically) [13s]
  [OK ] 3 same-size corruption detected by SHA-256 verification apshots/536b0662742c02347bc0e980a01041f333bce120/model.bin: FAILED
sha256sum: WARNING: 1 computed checksum did NOT match
  [OK ] 4 corrupted volume of a running stack: change refused, volume untouched REFUSED: the model volume of a running stack would change; stop that stack first. selia-selftest-models-9bba86ef: verifi
  [OK ] 5 corrupted volume repaired by a verified re-copy and atomic switch -selftest-models-9bba86ef: release 3ee340ede85ee505 verified (11 files, SHA-256) (copied, verified, switched atomically)
  [OK ] 6a interrupted copy leaves the current release intact and served 
  [OK ] 6b leftover partial copy discarded, fresh verified release switched in a86ef: release 3ee340ede85ee505 verified (11 files, SHA-256) (copied, verified, switched atomically)
  [OK ] 7 missing model sources refused before touching the volume model sources missing: C:\Users\omar\selia-no-such-dir / C:\Users\omar\selia-no-such-dir\models--Systran--faster-whisper
  [OK ] 8 read-only mount: writes refused cannot touch '/models/current/x': Read-only file system
rc=1
Model volume self-test FAIL
FAIL: speech-model volume self-test

# finished 2026-12-26T10:47:30Z exit=1 timed_out=False
```
