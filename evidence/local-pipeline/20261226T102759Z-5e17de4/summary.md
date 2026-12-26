# Local pipeline run 20261226T102759Z-5e17de4

- **Verdict:** REJECTED
- **Commit:** `5e17de458e82b2cde35efe2cd704219f65bfb131` on `feat/selia-commercial-production`
- **Image:** `selia/sales-ai-platform:5e17de4`

| # | Stage | Status | Exit | Duration (s) | Timeout (s) |
|---|---|---|---|---|---|
| 1 | Environment preflight | PASS | 0 | 2.8 | 180 |
| 2 | Infrastructure readiness (isolated TEST stack) | PASS | 0 | 12.5 | 300 |
| 3 | Dependency verification | PASS | 0 | 1.7 | 180 |
| 4 | Database migration validation | PASS | 0 | 2.4 | 300 |
| 5 | Code quality checks | PASS | 0 | 5.3 | 300 |
| 6 | Static security analysis (Bandit) | PASS | 0 | 2.9 | 600 |
| 7 | Dependency vulnerability scan (pip-audit, native lockfiles) | PASS | 0 | 28.4 | 900 |
| 8 | Git secret scan (full reachable history) | PASS | 0 | 0.6 | 900 |
| 9 | Full regression suite (real local AI + voice) | FAIL | 1 | 389.6 | 3600 |
| 10 | Real PostgreSQL integration (RLS, migrations, tenancy) | BLOCKED | None | 0 | 60 |
| 11 | Real Redis and MinIO integration | PASS | 0 | 1.3 | 120 |
| 12 | Real Ollama integration (4B / 9B, VRAM exclusion) | BLOCKED | None | 0 | 900 |
| 13 | RAG integration (embeddings, isolation, ACL) | BLOCKED | None | 0 | 300 |
| 14 | Voice AI integration (Piper TTS -> faster-whisper ASR) | BLOCKED | None | 0 | 900 |
| 15 | Group A exploit regression probes | PASS | 0 | 12.3 | 600 |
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
  C:\Users\omar\AppData\Local\Packages\Claude_pzs8sxrjxfjjc\LocalCache\Local\selia-pipeline\snapshots\5e17de458e82-16788\tests\voice\test_c05_language_ivr.py:398: DeprecationWarning: 'asyncio.set_event_loop_policy' is deprecated and slated for removal in Python 3.16
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

tests/voice/test_voice_websocket_streaming.py::test_voice_websocket_reports_server_failure_instead_of_hanging
  <sys>:0: SAWarning: The garbage collector is trying to clean up non-checked-in connection <AdaptedConnection <aiosqlite.core.Connection object at 0x00000292A33F44D0>>, which will be terminated.  Please ensure that SQLAlchemy pooled connections are returned to the pool explicitly, either by calling ``close()`` or by using appropriate context managers to manage their lifecycle.

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
=========================== short test summary info ===========================
FAILED tests/voice/test_multilingual_voice_matrix.py::test_transcribe_audio_chunk_empty_vs_valid
1 failed, 2491 passed, 14 warnings in 384.87s (0:06:24)
Regression suite FAIL (pytest exit 1)

# finished 2026-12-26T10:35:25Z exit=1 timed_out=False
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
