# Local pipeline run 20261202T092114Z-896fbb8

- **Verdict:** REJECTED
- **Commit:** `896fbb8660b94395156d3cb938d76543573744ba` on `fix/group-a-p0-remediation`
- **Image:** `selia/sales-ai-platform:896fbb8`

| # | Stage | Status | Exit | Duration (s) | Timeout (s) |
|---|---|---|---|---|---|
| 1 | Environment preflight | PASS | 0 | 7.3 | 180 |
| 2 | Infrastructure readiness (isolated TEST stack) | PASS | 0 | 22.7 | 300 |
| 3 | Dependency verification | PASS | 0 | 2.8 | 180 |
| 4 | Database migration validation | PASS | 0 | 2.3 | 300 |
| 5 | Code quality checks | PASS | 0 | 2.2 | 300 |
| 6 | Static security analysis (Bandit) | PASS | 0 | 2.2 | 600 |
| 7 | Dependency vulnerability scan (pip-audit) | PASS | 0 | 32.0 | 900 |
| 8 | Git secret scan (full reachable history) | FAIL | 1 | 32.3 | 900 |
| 9 | Full regression suite (real local AI + voice) | FAIL | 1 | 676.4 | 3600 |
| 10 | Real PostgreSQL integration (RLS, migrations, tenancy) | BLOCKED | None | 0 | 60 |
| 11 | Real Redis and MinIO integration | PASS | 0 | 9.9 | 120 |
| 12 | Real Ollama integration (4B / 9B, VRAM exclusion) | BLOCKED | None | 0 | 900 |
| 13 | RAG integration (embeddings, isolation, ACL) | BLOCKED | None | 0 | 300 |
| 14 | Voice AI integration (Piper TTS -> faster-whisper ASR) | BLOCKED | None | 0 | 900 |
| 15 | Group A exploit regression probes | PASS | 0 | 62.5 | 600 |
| 16 | Current remediation-group acceptance tests | BLOCKED | None | 0 | 60 |
| 17 | Docker image build (versioned) | BLOCKED | None | 0 | 2400 |
| 18 | Container vulnerability scan (Trivy) | BLOCKED | None | 0 | 1800 |
| 19 | SBOM generation (SPDX) | BLOCKED | None | 0 | 900 |
| 20 | Local deployment verification (ephemeral staging stack) | BLOCKED | None | 0 | 900 |
| 21 | Final acceptance report | REJECTED | | | |

## Diagnostics

### 8. Git secret scan (full reachable history): FAIL
```
$ C:\Users\omar\Documents\Sales agent\.venv\Scripts\python.exe C:\Users\omar\Documents\Sales agent\scripts\local\checks\gitleaks_scan.py --out C:\Users\omar\Documents\Sales agent\evidence\local-pipeline\20261202T092114Z-896fbb8\gitleaks.json
# started 2026-12-02T09:22:25Z timeout=900s
Scanning 70 commits reachable from all refs
[90m9:22AM[0m [32mINF[0m [1m67 commits scanned.[0m
[90m9:22AM[0m [32mINF[0m [1mscanned ~9299205 bytes (9.30 MB) in 29.4s[0m
[90m9:22AM[0m [33mWRN[0m [1mleaks found: 1[0m
FAIL: 1 finding(s) (secrets redacted):
  generic-api-key .gitleaksignore:3 commit a665019

# finished 2026-12-02T09:22:58Z exit=1 timed_out=False
```

### 9. Full regression suite (real local AI + voice): FAIL
```
.venv\Lib\site-packages\starlette\testclient.py:53
  C:\Users\omar\Documents\Sales agent\.venv\Lib\site-packages\starlette\testclient.py:53: DeprecationWarning: The anyio.abc.BlockingPortal alias is deprecated, use anyio.from_thread.BlockingPortal instead.
    _PortalFactoryType = Callable[[], AbstractContextManager[anyio.abc.BlockingPortal]]

tests/security/test_selia_ui.py::test_duplicate_key_is_a_409_not_a_500
  C:\Users\omar\Documents\Sales agent\tests\security\test_selia_ui.py:175: StarletteDeprecationWarning: 'HTTP_422_UNPROCESSABLE_ENTITY' is deprecated. Use 'HTTP_422_UNPROCESSABLE_CONTENT' instead.
    fk = await integrity_error_handler(None, IntegrityError("INSERT", {}, _OrigFk("violates foreign key fk_secret")))

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
=========================== short test summary info ===========================
FAILED tests/security/test_ai_model_governance.py::test_streaming_holds_active_generation_lease
1 failed, 949 passed, 2 warnings in 665.29s (0:11:05)
Regression suite FAIL (pytest exit 1)

# finished 2026-12-02T09:34:14Z exit=1 timed_out=False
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
