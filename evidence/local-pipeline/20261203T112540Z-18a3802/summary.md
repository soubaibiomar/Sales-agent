# Local pipeline run 20261203T112540Z-18a3802

- **Verdict:** REJECTED
- **Commit:** `18a3802b9f7c0ba11989eb1a5ef08e592a994013` on `fix/group-a-p0-remediation`
- **Image:** `selia/sales-ai-platform:18a3802` (id `sha256:2afd44713bb4ff331174932c3180c4258f080d48a68f996da88313e5397d5977`)

| # | Stage | Status | Exit | Duration (s) | Timeout (s) |
|---|---|---|---|---|---|
| 1 | Environment preflight | PASS | 0 | 4.4 | 180 |
| 2 | Infrastructure readiness (isolated TEST stack) | PASS | 0 | 13.2 | 300 |
| 3 | Dependency verification | PASS | 0 | 3.1 | 180 |
| 4 | Database migration validation | PASS | 0 | 2.5 | 300 |
| 5 | Code quality checks | PASS | 0 | 3.6 | 300 |
| 6 | Static security analysis (Bandit) | PASS | 0 | 2.0 | 600 |
| 7 | Dependency vulnerability scan (pip-audit) | PASS | 0 | 30.5 | 900 |
| 8 | Git secret scan (full reachable history) | PASS | 0 | 0.9 | 900 |
| 9 | Full regression suite (real local AI + voice) | PASS | 0 | 624.4 | 3600 |
| 10 | Real PostgreSQL integration (RLS, migrations, tenancy) | PASS | 0 | 0.3 | 60 |
| 11 | Real Redis and MinIO integration | PASS | 0 | 1.7 | 120 |
| 12 | Real Ollama integration (4B / 9B, VRAM exclusion) | PASS | 0 | 160.1 | 900 |
| 13 | RAG integration (embeddings, isolation, ACL) | PASS | 0 | 4.4 | 300 |
| 14 | Voice AI integration (Piper TTS -> faster-whisper ASR) | PASS | 0 | 56.8 | 900 |
| 15 | Group A exploit regression probes | PASS | 0 | 9.3 | 600 |
| 16 | Current remediation-group acceptance tests | PASS | 0 | 0.2 | 60 |
| 17 | Docker image build (versioned) | PASS | 0 | 420.9 | 2400 |
| 18 | Container vulnerability scan (Trivy) | PASS | 0 | 74.9 | 1800 |
| 19 | SBOM generation (SPDX) | PASS | 0 | 11.6 | 900 |
| 20 | Local deployment verification (ephemeral staging stack) | FAIL | 1 | 65.7 | 900 |
| 21 | Final acceptance report | REJECTED | | | |

## Diagnostics

### 20. Local deployment verification (ephemeral staging stack): FAIL
```
  [OK ] 1 fresh sync copies, verifies (SHA-256) and switches selia-selftest-models-d11c3ce4: release 3ee340ede85ee505 verified (11 files, SHA-256) (copied, verified, switched atomically) [32s]
  [OK ] 2 re-sync is idempotent (verify only) selia-selftest-models-d11c3ce4: release 3ee340ede85ee505 verified (11 files, SHA-256) (already current, nothing copied) [2s]
  [OK ] 3 same-size corruption detected by SHA-256 verification apshots/536b0662742c02347bc0e980a01041f333bce120/model.bin: FAILED
sha256sum: WARNING: 1 computed checksum did NOT match
  [OK ] 4 corrupted volume of a running stack: change refused, volume untouched REFUSED: the model volume of a running stack would change; stop that stack first. selia-selftest-models-d11c3ce4: verifi
  [BAD] 5 corrupted volume repaired by a verified re-copy and atomic switch itched: cp: error reading '/src/hf/snapshots/536b0662742c02347bc0e980a01041f333bce120/model.bin': Cannot allocate memory
  [BAD] 6a interrupted copy leaves the current release intact and served 
  [BAD] 6b leftover partial copy discarded, fresh verified release switched in ading '/src/hf/snapshots/536b0662742c02347bc0e980a01041f333bce120/model.bin': Cannot allocate memory
  [OK ] 7 missing model sources refused before touching the volume model sources missing: C:\Users\omar\selia-no-such-dir / C:\Users\omar\selia-no-such-dir\models--Systran--faster-whisper
  [OK ] 8 read-only mount: writes refused ot touch '/models/current/x': No such file or directory
rc=1
Model volume self-test FAIL
FAIL: speech-model volume self-test

# finished 2026-12-03T11:50:34Z exit=1 timed_out=False
```
