# Local pipeline run 20261222T155403Z-4a57544

- **Verdict:** REJECTED
- **Commit:** `4a575442361a87d144503b4ed89b9b3da7d5b437` on `feat/selia-commercial-production`
- **Image:** `selia/sales-ai-platform:4a57544`

| # | Stage | Status | Exit | Duration (s) | Timeout (s) |
|---|---|---|---|---|---|
| 1 | Environment preflight | PASS | 0 | 1.0 | 180 |
| 2 | Infrastructure readiness (isolated TEST stack) | PASS | 0 | 11.9 | 300 |
| 3 | Dependency verification | PASS | 0 | 2.3 | 180 |
| 4 | Database migration validation | PASS | 0 | 2.0 | 300 |
| 5 | Code quality checks | PASS | 0 | 4.7 | 300 |
| 6 | Static security analysis (Bandit) | PASS | 0 | 2.8 | 600 |
| 7 | Dependency vulnerability scan (pip-audit) | FAIL | 1 | 25.4 | 900 |
| 8 | Git secret scan (full reachable history) | PASS | 0 | 0.5 | 900 |
| 9 | Full regression suite (real local AI + voice) | FAIL | 1 | 321.5 | 3600 |
| 10 | Real PostgreSQL integration (RLS, migrations, tenancy) | BLOCKED | None | 0 | 60 |
| 11 | Real Redis and MinIO integration | PASS | 0 | 0.9 | 120 |
| 12 | Real Ollama integration (4B / 9B, VRAM exclusion) | BLOCKED | None | 0 | 900 |
| 13 | RAG integration (embeddings, isolation, ACL) | BLOCKED | None | 0 | 300 |
| 14 | Voice AI integration (Piper TTS -> faster-whisper ASR) | BLOCKED | None | 0 | 900 |
| 15 | Group A exploit regression probes | PASS | 0 | 12.1 | 600 |
| 16 | Current remediation-group acceptance tests | BLOCKED | None | 0 | 60 |
| 17 | Docker image build (versioned) | BLOCKED | None | 0 | 2400 |
| 18 | Container vulnerability scan (Trivy) | BLOCKED | None | 0 | 1800 |
| 19 | SBOM generation (SPDX) | BLOCKED | None | 0 | 900 |
| 20 | Local deployment verification (ephemeral staging stack) | BLOCKED | None | 0 | 900 |
| 21 | Final acceptance report | REJECTED | | | |

## Diagnostics

### 7. Dependency vulnerability scan (pip-audit): FAIL
```
filelock 4.2.1   CVE-2026-144349 4.3.0
filelock 4.2.1   CVE-2026-144387 4.3.0
filelock 4.2.1   CVE-2026-144405 4.2.12
filelock 4.2.1   CVE-2026-144383 4.3.0
filelock 4.2.1   CVE-2026-144384 4.3.0
filelock 4.2.1   CVE-2026-144389 4.3.0
filelock 4.2.1   CVE-2026-144392 4.3.0
filelock 4.2.1   CVE-2026-144351 4.3.0
filelock 4.2.1   CVE-2026-144339 4.3.0
filelock 4.2.1   CVE-2026-144334 4.3.0
filelock 4.2.1   CVE-2026-144338 4.3.0
filelock 4.2.1   CVE-2026-144381 4.3.0
filelock 4.2.1   CVE-2026-144388 4.3.0

# finished 2026-12-22T15:54:53Z exit=1 timed_out=False
```

### 9. Full regression suite (real local AI + voice): FAIL
```

tests/voice/test_c05_language_ivr.py::test_tenant_ivr_settings_and_language_record_on_real_postgres
  C:\Users\omar\AppData\Local\selia-pipeline\snapshots\4a575442361a-17200\tests\voice\test_c05_language_ivr.py:398: DeprecationWarning: 'asyncio.set_event_loop_policy' is deprecated and slated for removal in Python 3.16
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
=========================== short test summary info ===========================
FAILED tests/voice/test_c05_c07_live_admission_routing_dtmf.py::test_task02_audiosocket_live_redis_call_admission_quota_and_outage
FAILED tests/voice/test_task01_02_03_reliability_mfa_and_lifecycle.py::test_task01_audiosocket_graceful_shutdown_cancels_inference_and_releases_redis_lease
FAILED tests/workflows/test_workflow_api_contract.py::test_notifications_api_lifecycle
FAILED tests/workflows/test_workflow_api_contract.py::test_integrations_and_n8n_barrier_api
4 failed, 1353 passed, 2 skipped, 11 warnings in 317.74s (0:05:17)
Regression suite FAIL (pytest exit 1)

# finished 2026-12-22T16:00:15Z exit=1 timed_out=False
```

### 10. Real PostgreSQL integration (RLS, migrations, tenancy): BLOCKED
```
prerequisite stage(s) did not pass: regression
```

### 12. Real Ollama integration (4B / 9B, VRAM exclusion): BLOCKED
```
prerequisite stage(s) did not pass: regression
```

### 13. RAG integration (embeddings, isolation, ACL): BLOCKED
```
prerequisite stage(s) did not pass: regression
```

### 14. Voice AI integration (Piper TTS -> faster-whisper ASR): BLOCKED
```
prerequisite stage(s) did not pass: regression
```

### 16. Current remediation-group acceptance tests: BLOCKED
```
prerequisite stage(s) did not pass: regression
```

### 17. Docker image build (versioned): BLOCKED
```
prerequisite stage(s) did not pass: regression, sca
```

### 18. Container vulnerability scan (Trivy): BLOCKED
```
prerequisite stage(s) did not pass: build
```

### 19. SBOM generation (SPDX): BLOCKED
```
prerequisite stage(s) did not pass: build
```

### 20. Local deployment verification (ephemeral staging stack): BLOCKED
```
prerequisite stage(s) did not pass: build, trivy
```
