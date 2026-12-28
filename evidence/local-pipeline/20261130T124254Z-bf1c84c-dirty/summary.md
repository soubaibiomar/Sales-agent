# Local pipeline run 20261130T124254Z-bf1c84c-dirty

- **Verdict:** REJECTED
- **Commit:** `bf1c84c154c8253bd12ed4d38ac03b4c35e23c59` on `fix/group-a-p0-remediation` (dirty working tree)
- **Image:** `selia/sales-ai-platform:bf1c84c-dirty` (id `sha256:3be8cc5226327125849aa9131f1f642412770d9f39a2dbd995e05519938ec847`)

| # | Stage | Status | Exit | Duration (s) | Timeout (s) |
|---|---|---|---|---|---|
| 1 | Environment preflight | PASS | 0 | 1.9 | 180 |
| 2 | Infrastructure readiness (isolated TEST stack) | PASS | 0 | 13.7 | 300 |
| 3 | Dependency verification | PASS | 0 | 1.4 | 180 |
| 4 | Database migration validation | PASS | 0 | 1.9 | 300 |
| 5 | Code quality checks | PASS | 0 | 0.5 | 300 |
| 6 | Static security analysis (Bandit) | PASS | 0 | 1.8 | 600 |
| 7 | Dependency vulnerability scan (pip-audit) | PASS | 0 | 23.7 | 900 |
| 8 | Git secret scan (full reachable history) | PASS | 0 | 6.2 | 900 |
| 9 | Full regression suite (real local AI + voice) | PASS | 0 | 347.3 | 3600 |
| 10 | Real PostgreSQL integration (RLS, migrations, tenancy) | PASS | 0 | 0.2 | 60 |
| 11 | Real Redis and MinIO integration | PASS | 0 | 1.0 | 120 |
| 12 | Real Ollama integration (4B / 9B, VRAM exclusion) | PASS | 0 | 36.5 | 900 |
| 13 | RAG integration (embeddings, isolation, ACL) | PASS | 0 | 2.2 | 300 |
| 14 | Voice AI integration (Piper TTS -> faster-whisper ASR) | PASS | 0 | 14.5 | 900 |
| 15 | Group A exploit regression probes | PASS | 0 | 4.8 | 600 |
| 16 | Current remediation-group acceptance tests | PASS | 0 | 0.1 | 60 |
| 17 | Docker image build (versioned) | PASS | 0 | 66.8 | 2400 |
| 18 | Container vulnerability scan (Trivy) | FAIL | 1 | 40.8 | 1800 |
| 19 | SBOM generation (SPDX) | PASS | 0 | 7.6 | 900 |
| 20 | Local deployment verification (ephemeral staging stack) | BLOCKED | None | 0 | 900 |
| 21 | Final acceptance report | REJECTED | | | |

## Diagnostics

### 18. Container vulnerability scan (Trivy): FAIL
```
# started 2026-11-30T12:51:39Z timeout=1800s
  HIGH CVE-2025-6020 libpam-modules 1.5.2-6+deb12u2 1.5.2-6+deb12u3
  HIGH CVE-2025-6020 libpam-modules-bin 1.5.2-6+deb12u2 1.5.2-6+deb12u3
  HIGH CVE-2025-6020 libpam-runtime 1.5.2-6+deb12u2 1.5.2-6+deb12u3
  HIGH CVE-2025-6020 libpam0g 1.5.2-6+deb12u2 1.5.2-6+deb12u3
  HIGH CVE-2026-124851 libzstd1 1.5.4+dfsg2-5 1.5.4+dfsg2-5+deb12u1
  HIGH CVE-2026-85091 zlib1g 1:1.2.13.dfsg-1 1:1.2.13.dfsg-1+deb12u1
  HIGH CVE-2026-114613 msgpack 1.1.2 1.2.3
  HIGH GHSA-6v7p-g79w-8964 msgpack 1.1.2 1.2.1
  HIGH CVE-2025-47273 setuptools 70.3.0 78.1.1
  HIGH CVE-2026-97687 urllib3 2.7.0 2.8.0
  HIGH CVE-2026-97689 urllib3 2.7.0 2.8.0
FAIL: 11 fixable HIGH/CRITICAL vulnerabilities

# finished 2026-11-30T12:52:20Z exit=1 timed_out=False
```

### 20. Local deployment verification (ephemeral staging stack): BLOCKED
```
prerequisite stage(s) did not pass: trivy
```
