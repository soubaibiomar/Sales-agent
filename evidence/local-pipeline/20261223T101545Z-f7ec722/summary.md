# Local pipeline run 20261223T101545Z-f7ec722

- **Verdict:** REJECTED
- **Commit:** `f7ec722a88dc7be4fe2c842054e0cb733992101d` on `feat/selia-commercial-production`
- **Image:** `selia/sales-ai-platform:f7ec722`

| # | Stage | Status | Exit | Duration (s) | Timeout (s) |
|---|---|---|---|---|---|
| 1 | Environment preflight | PASS | 0 | 2.6 | 180 |
| 2 | Infrastructure readiness (isolated TEST stack) | PASS | 0 | 12.4 | 300 |
| 3 | Dependency verification | PASS | 0 | 2.8 | 180 |
| 4 | Database migration validation | PASS | 0 | 2.8 | 300 |
| 5 | Code quality checks | PASS | 0 | 4.9 | 300 |
| 6 | Static security analysis (Bandit) | PASS | 0 | 3.0 | 600 |
| 7 | Dependency vulnerability scan (pip-audit, native lockfiles) | PASS | 0 | 31.0 | 900 |
| 8 | Git secret scan (full reachable history) | PASS | 0 | 0.8 | 900 |
| 9 | Full regression suite (real local AI + voice) | FAIL | 1 | 442.8 | 3600 |
| 10 | Real PostgreSQL integration (RLS, migrations, tenancy) | BLOCKED | None | 0 | 60 |
| 11 | Real Redis and MinIO integration | PASS | 0 | 2.2 | 120 |
| 12 | Real Ollama integration (4B / 9B, VRAM exclusion) | BLOCKED | None | 0 | 900 |
| 13 | RAG integration (embeddings, isolation, ACL) | BLOCKED | None | 0 | 300 |
| 14 | Voice AI integration (Piper TTS -> faster-whisper ASR) | BLOCKED | None | 0 | 900 |
| 15 | Group A exploit regression probes | PASS | 0 | 52.5 | 600 |
| 16 | Current remediation-group acceptance tests | BLOCKED | None | 0 | 60 |
| 17 | Docker image build (versioned) | BLOCKED | None | 0 | 2400 |
| 18 | Container vulnerability scan (Trivy) | BLOCKED | None | 0 | 1800 |
| 19 | SBOM generation (SPDX) | BLOCKED | None | 0 | 900 |
| 20 | Local deployment verification (ephemeral staging stack) | BLOCKED | None | 0 | 900 |
| 21 | Final acceptance report | REJECTED | | | |

## Diagnostics

### 9. Full regression suite (real local AI + voice): FAIL
```
tests/voice/test_c05_language_ivr.py::test_tenant_ivr_settings_and_language_record_on_real_postgres
  C:\Users\omar\AppData\Local\Packages\Claude_pzs8sxrjxfjjc\LocalCache\Local\selia-pipeline\snapshots\f7ec722a88dc-24368\tests\voice\test_c05_language_ivr.py:398: DeprecationWarning: 'asyncio.WindowsSelectorEventLoopPolicy' is deprecated and slated for removal in Python 3.16
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

tests/voice/test_c05_language_ivr.py::test_tenant_ivr_settings_and_language_record_on_real_postgres
  C:\Users\omar\AppData\Local\Packages\Claude_pzs8sxrjxfjjc\LocalCache\Local\selia-pipeline\snapshots\f7ec722a88dc-24368\tests\voice\test_c05_language_ivr.py:398: DeprecationWarning: 'asyncio.set_event_loop_policy' is deprecated and slated for removal in Python 3.16
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
=========================== short test summary info ===========================
FAILED tests/security/test_group_f_regressions.py::test_metrics_require_token_when_configured
1 failed, 1482 passed, 13 warnings in 431.29s (0:07:11)
Regression suite FAIL (pytest exit 1)

# finished 2026-12-23T10:24:09Z exit=1 timed_out=False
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
prerequisite stage(s) did not pass: regression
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
