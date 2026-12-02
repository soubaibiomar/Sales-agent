# Local pipeline run 20261202T090532Z-a665019

- **Verdict:** REJECTED
- **Commit:** `a6650191e42368e97f3adbca13b595802887f67e` on `fix/group-a-p0-remediation`
- **Image:** `selia/sales-ai-platform:a665019`

| # | Stage | Status | Exit | Duration (s) | Timeout (s) |
|---|---|---|---|---|---|
| 1 | Environment preflight | PASS | 0 | 9.0 | 180 |
| 2 | Infrastructure readiness (isolated TEST stack) | PASS | 0 | 26.2 | 300 |
| 3 | Dependency verification | PASS | 0 | 6.3 | 180 |
| 4 | Database migration validation | PASS | 0 | 12.9 | 300 |
| 5 | Code quality checks | PASS | 0 | 3.0 | 300 |
| 6 | Static security analysis (Bandit) | PASS | 0 | 1.9 | 600 |
| 7 | Dependency vulnerability scan (pip-audit) | PASS | 0 | 27.7 | 900 |
| 8 | Git secret scan (full reachable history) | FAIL | 1 | 12.4 | 900 |
| 9 | Full regression suite (real local AI + voice) | FAIL | 1 | 717.9 | 3600 |
| 10 | Real PostgreSQL integration (RLS, migrations, tenancy) | BLOCKED | None | 0 | 60 |
| 11 | Real Redis and MinIO integration | PASS | 0 | 5.4 | 120 |
| 12 | Real Ollama integration (4B / 9B, VRAM exclusion) | BLOCKED | None | 0 | 900 |
| 13 | RAG integration (embeddings, isolation, ACL) | BLOCKED | None | 0 | 300 |
| 14 | Voice AI integration (Piper TTS -> faster-whisper ASR) | BLOCKED | None | 0 | 900 |
| 15 | Group A exploit regression probes | PASS | 0 | 39.9 | 600 |
| 16 | Current remediation-group acceptance tests | BLOCKED | None | 0 | 60 |
| 17 | Docker image build (versioned) | BLOCKED | None | 0 | 2400 |
| 18 | Container vulnerability scan (Trivy) | BLOCKED | None | 0 | 1800 |
| 19 | SBOM generation (SPDX) | BLOCKED | None | 0 | 900 |
| 20 | Local deployment verification (ephemeral staging stack) | BLOCKED | None | 0 | 900 |
| 21 | Final acceptance report | REJECTED | | | |

## Diagnostics

### 8. Git secret scan (full reachable history): FAIL
```
$ C:\Users\omar\Documents\Sales agent\.venv\Scripts\python.exe C:\Users\omar\Documents\Sales agent\scripts\local\checks\gitleaks_scan.py --out C:\Users\omar\Documents\Sales agent\evidence\local-pipeline\20261202T090532Z-a665019\gitleaks.json
# started 2026-12-02T09:06:59Z timeout=900s
Scanning 69 commits reachable from all refs
[90m9:07AM[0m [32mINF[0m [1m66 commits scanned.[0m
[90m9:07AM[0m [32mINF[0m [1mscanned ~9101436 bytes (9.10 MB) in 11.8s[0m
[90m9:07AM[0m [33mWRN[0m [1mleaks found: 1[0m
FAIL: 1 finding(s) (secrets redacted):
  generic-api-key .gitleaksignore:3 commit a665019

# finished 2026-12-02T09:07:11Z exit=1 timed_out=False
```

### 9. Full regression suite (real local AI + voice): FAIL
```
tests/security/test_selia_ui.py::test_duplicate_key_is_a_409_not_a_500
  C:\Users\omar\Documents\Sales agent\tests\security\test_selia_ui.py:175: StarletteDeprecationWarning: 'HTTP_422_UNPROCESSABLE_ENTITY' is deprecated. Use 'HTTP_422_UNPROCESSABLE_CONTENT' instead.
    fk = await integrity_error_handler(None, IntegrityError("INSERT", {}, _OrigFk("violates foreign key fk_secret")))

tests/voice/test_voice_websocket_streaming.py::test_voice_websocket_reports_server_failure_instead_of_hanging
  <sys>:0: SAWarning: The garbage collector is trying to clean up non-checked-in connection <AdaptedConnection <aiosqlite.core.Connection object at 0x000001F0182D0CD0>>, which will be terminated.  Please ensure that SQLAlchemy pooled connections are returned to the pool explicitly, either by calling ``close()`` or by using appropriate context managers to manage their lifecycle.

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
=========================== short test summary info ===========================
FAILED tests/security/test_ai_model_governance.py::test_enforce_4096_context_limit_for_9b
FAILED tests/security/test_local_pipeline_guards.py::test_test_database_target_is_configurable_and_defaults_to_dev
2 failed, 948 passed, 3 warnings in 702.63s (0:11:42)
Regression suite FAIL (pytest exit 1)

# finished 2026-12-02T09:19:09Z exit=1 timed_out=False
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
prerequisite stage(s) did not pass: regression, gitleaks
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
