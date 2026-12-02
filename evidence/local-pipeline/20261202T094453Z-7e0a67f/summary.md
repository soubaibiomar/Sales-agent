# Local pipeline run 20261202T094453Z-7e0a67f

- **Verdict:** REJECTED
- **Commit:** `7e0a67fda10d3cb431bc94a1dfb67c431c4536a1` on `fix/group-a-p0-remediation`
- **Image:** `selia/sales-ai-platform:7e0a67f` (id `sha256:405e5628306965eb65827b51f167ed605904b6813d6b962142003f40c6b21c0f`)

| # | Stage | Status | Exit | Duration (s) | Timeout (s) |
|---|---|---|---|---|---|
| 1 | Environment preflight | PASS | 0 | 3.5 | 180 |
| 2 | Infrastructure readiness (isolated TEST stack) | PASS | 0 | 20.6 | 300 |
| 3 | Dependency verification | PASS | 0 | 5.9 | 180 |
| 4 | Database migration validation | PASS | 0 | 9.6 | 300 |
| 5 | Code quality checks | PASS | 0 | 8.0 | 300 |
| 6 | Static security analysis (Bandit) | PASS | 0 | 4.3 | 600 |
| 7 | Dependency vulnerability scan (pip-audit) | PASS | 0 | 70.7 | 900 |
| 8 | Git secret scan (full reachable history) | PASS | 0 | 39.5 | 900 |
| 9 | Full regression suite (real local AI + voice) | PASS | 0 | 465.5 | 3600 |
| 10 | Real PostgreSQL integration (RLS, migrations, tenancy) | PASS | 0 | 0.2 | 60 |
| 11 | Real Redis and MinIO integration | PASS | 0 | 1.0 | 120 |
| 12 | Real Ollama integration (4B / 9B, VRAM exclusion) | FAIL | 1 | 263.8 | 900 |
| 13 | RAG integration (embeddings, isolation, ACL) | PASS | 0 | 89.8 | 300 |
| 14 | Voice AI integration (Piper TTS -> faster-whisper ASR) | PASS | 0 | 27.5 | 900 |
| 15 | Group A exploit regression probes | PASS | 0 | 11.0 | 600 |
| 16 | Current remediation-group acceptance tests | PASS | 0 | 0.1 | 60 |
| 17 | Docker image build (versioned) | PASS | 0 | 4.3 | 2400 |
| 18 | Container vulnerability scan (Trivy) | PASS | 0 | 193.6 | 1800 |
| 19 | SBOM generation (SPDX) | PASS | 0 | 12.5 | 900 |
| 20 | Local deployment verification (ephemeral staging stack) | FAIL | 1 | 127.4 | 900 |
| 21 | Final acceptance report | REJECTED | | | |

## Diagnostics

### 12. Real Ollama integration (4B / 9B, VRAM exclusion): FAIL
```
  File "C:\Users\omar\AppData\Local\Python\pythoncore-3.14-64\Lib\http\client.py", line 1459, in getresponse
    response.begin()
    ~~~~~~~~~~~~~~^^
  File "C:\Users\omar\AppData\Local\Python\pythoncore-3.14-64\Lib\http\client.py", line 336, in begin
    version, status, reason = self._read_status()
                              ~~~~~~~~~~~~~~~~~^^
  File "C:\Users\omar\AppData\Local\Python\pythoncore-3.14-64\Lib\http\client.py", line 297, in _read_status
    line = str(self.fp.readline(_MAXLINE + 1), "iso-8859-1")
               ~~~~~~~~~~~~~~~~^^^^^^^^^^^^^^
  File "C:\Users\omar\AppData\Local\Python\pythoncore-3.14-64\Lib\socket.py", line 729, in readinto
    return self._sock.recv_into(b)
           ~~~~~~~~~~~~~~~~~~~~^^^
TimeoutError: timed out

# finished 2026-12-02T09:59:45Z exit=1 timed_out=False
```

### 20. Local deployment verification (ephemeral staging stack): FAIL
```
  [OK ] TLS certificate verifiable against the stack's local CA 
  [BAD] /health 200 503
  [BAD] /ready 200 
  [BAD] database UP with RLS enforced (least-privileged role) {}
  [BAD] shared local Ollama reachable from the stack {}
  [BAD] Selia login page served 503
  [BAD] strict CSP header (no unsafe-inline scripts) 
  [BAD] HSTS header 
  [BAD] authenticated API refuses anonymous calls 503
  [OK ] /metrics not exposed through the proxy 404
  [OK ] /api/docs not exposed through the proxy 404
  [BAD] in-container Piper TTS + faster-whisper ASR (offline, read-only models) src.backend.voice.speech_engines.SpeechEngineUnavailableError: Speech-to-text engine unavailable: File model.bin is incomplete: failed to read a buffer of size 
Staging deployment verification FAIL

# finished 2026-12-02T10:07:32Z exit=1 timed_out=False
```
