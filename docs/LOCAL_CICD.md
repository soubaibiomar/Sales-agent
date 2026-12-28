# Selia Local CI/CD

Owner decision (ADR-013): every test, scan, build and deployment of Selia runs on this machine. GitHub only stores the source and its history.

## One command

```powershell
powershell -ExecutionPolicy Bypass -File scripts/local/pipeline.ps1
```

- `-ExecutionPolicy Bypass` applies to that single process; no system policy changes.
- **Exit code 0** means the verdict is ACCEPTED: every stage passed on a clean commit.
- **Run evidence** lands in `evidence/local-pipeline/<run-id>/`:
  - `summary.md` / `summary.json`;
  - `stages.jsonl`;
  - one log per stage;
  - JUnit XML;
  - the Trivy report, the SBOM, and the Ollama, voice and staging reports.
- **The run id** is `<UTC timestamp>-<commit>`, with `-dirty` appended if the working tree had uncommitted changes. A dirty run is never ACCEPTED.
- **The pipeline never deploys.** Deployment is a separate, explicit command (see [LOCAL_PRODUCTION.md](LOCAL_PRODUCTION.md)).

## Stages

| # | Stage | Timeout | What PASS means |
|---|---|---|---|
| 1 | Environment preflight | 3 min | <ul><li>Docker CLI, engine and Compose.</li><li>GPU on the host and inside the `ollama` container.</li><li>Ollama reachable, with `qwen3.5:4b`, `qwen3.5:9b-q4_K_M` and `embeddinggemma:latest` installed.</li><li>faster-whisper-small in the Hugging Face cache; the fr/en/ar Piper voices.</li><li>`.venv`, configuration files, at least 15 GB free disk, and the test ports free.</li></ul> |
| 2 | Infrastructure readiness | 5 min | The isolated TEST stack (`selia-test`) is recreated from empty (tmpfs). PostgreSQL, Redis (AUTH + PING) and MinIO are ready within explicit deadlines. |
| 3 | Dependency verification | 3 min | <ul><li>Every pinned package in `requirements*.txt` matches what is installed in `.venv`.</li><li>`pip check` is clean.</li><li>Bandit, pip-audit and pytest-timeout are installed.</li><li>The Gitleaks and Trivy images are present locally.</li></ul> |
| 4 | Migration validation | 5 min | <ul><li>The runner builds the schema from empty.</li><li>A second run applies nothing.</li><li>`--status` is clean.</li><li>The app role is neither superuser nor BYPASSRLS.</li><li>**Every** table with a `tenant_id` has FORCE RLS.</li></ul> |
| 5 | Code quality | 5 min | <ul><li>Everything byte-compiles.</li><li>No conflict markers or breakpoints.</li><li>No inline script/style and no `alert()` in pages (strict CSP).</li><li>The production overlay publishes no data ports.</li></ul> |
| 6 | Static analysis | 10 min | `bandit -q -r src -ll` reports nothing. |
| 7 | Dependency vulnerabilities | 15 min | <ul><li>`pip-audit -r requirements.txt` reports nothing.</li><li>Trivy finds no fixable HIGH or CRITICAL vulnerability in the mobile and desktop lockfiles (npm, including dev dependencies, and cargo), and its report covers every locked package. The full JSON report is kept.</li></ul> |
| 8 | Git secret scan | 15 min | Gitleaks over **all reachable commits**, offline, redacted: one scan for regular commits and one for merge commits, which `git log` otherwise shows without changes. Fails if a scan reads no commit although there are some. Reviewed false positives are listed by exact fingerprint in `.gitleaksignore`. |
| 9 | Full regression suite | 60 min | `pytest tests` with **nothing deselected or skipped by the pipeline**, against the TEST database, the real Ollama, embeddings, Piper and faster-whisper. Each test has a 600 s timeout. Produces JUnit XML. |
| 10 | PostgreSQL integration | 1 min | Every real-PostgreSQL, RLS, tenant-isolation and tenant-switch test in the run passed. |
| 11 | Redis and MinIO | 2 min | Live checks on the TEST stack: <ul><li>**Redis:** AUTH required, TTL keys (never a ledger).</li><li>**MinIO:** private bucket, SHA-256 object round trip, tenant-prefix scoping, presigned URL expiry.</li></ul> |
| 12 | Ollama | 15 min | <ul><li>The model tests passed.</li><li>Live: 4B generates.</li><li>4B is evicted before 9B loads.</li><li>`/api/ps` never lists both (VRAM exclusion).</li><li>9B generates, then 4B is restored.</li><li>Measured TTFT and tok/s are recorded.</li></ul> |
| 13 | RAG | 5 min | <ul><li>The RAG, ACL, tenant-isolation and exfiltration tests passed.</li><li>Live embeddings are real, sensible (related > unrelated) and **run on the CPU** (`size_vram = 0`).</li></ul> |
| 14 | Voice AI | 15 min | <ul><li>The voice tests passed: WebSocket lifecycle, binary PCM, server-error close, telephony, OTP, copilot MFA.</li><li>Live: Piper → faster-whisper round trip in fr-FR, en-US and ar-MA, with measured word recall.</li></ul> |
| 15 | Exploit probes | 10 min | The inspection's 12 original exploit chains are all DEFENDED. |
| 16 | Remediation acceptance | 1 min | The acceptance tests of the current remediation groups (A, C, Selia UI, permission catalogue) passed. |
| 17 | Image build | 40 min | The image `selia/sales-ai-platform:<commit>` is built, labelled with the revision, and runs as a non-root user. The image id is recorded. |
| 18 | Container scan | 30 min | Trivy finds no fixable HIGH or CRITICAL vulnerability. The full JSON report is kept. |
| 19 | SBOM | 15 min | An SPDX JSON SBOM of the image is produced. |
| 20 | Deployment verification | 15 min | The image is deployed to an ephemeral `selia-staging` stack. Checks: <ul><li>migrations completed and the API is healthy;</li><li>`/health` and `/ready` pass (database UP with RLS enforced, shared Ollama UP);</li><li>the login page has the strict CSP and HSTS;</li><li>anonymous API calls get 401; `/metrics` and docs are not exposed;</li><li>there are no data ports, and the proxy binds 127.0.0.1;</li><li>in-container offline Piper and faster-whisper work.</li></ul> The stack is then removed. |
| 21 | Final acceptance report | — | **ACCEPTED** only if all of stages 1–20 PASS on a clean commit. |

**Statuses:**
- **PASS:** exit 0.
- **BLOCKED:** exit 2. A prerequisite is missing (a service, model, tool or image), or an earlier stage it depends on did not pass. A blocked stage does not run.
- **FAIL:** any other exit, including a timeout. The process tree is killed and the log tail is shown in the summary.

## Partial runs (never deployable)

```powershell
powershell -ExecutionPolicy Bypass -File scripts/local/test.ps1                 # stages 1-4, 9-16
powershell -ExecutionPolicy Bypass -File scripts/local/security.ps1 -WithImage  # 1,3,5-8,15 (+17-19)
powershell -ExecutionPolicy Bypass -File scripts/local/build.ps1                # 1,3,17-19
powershell -ExecutionPolicy Bypass -File scripts/local/pipeline.ps1 -From 9     # resume
powershell -ExecutionPolicy Bypass -File scripts/local/pipeline.ps1 -Only 1,12  # selected stages
```

A partial run gets the verdict `PARTIAL_RUN` and can never be deployed.

## Workspace and pipeline ownership

Every pipeline run (full or partial) validates **committed source only**
(`scripts/local/pipeline_guard.py`):

1. It refuses to start on a dirty working tree (exit 2, lists the files).
2. It takes the exclusive lock `.git/selia-pipeline.lock` (atomic create; holder pid, commit,
   start time). A second run is refused while the holder lives; a dead holder's lock is kept
   aside as `*.stale-<utc>` and taken over.
3. It runs in a detached git worktree of the exact commit under
   `%LOCALAPPDATA%\selia-pipeline\snapshots\`, with `.venv` linked from the checkout. Edits,
   checkouts or commits in the shared checkout during the run cannot reach the tests, image or
   evidence. Evidence is copied back to `evidence/local-pipeline/<run-id>/` with `guard.json`
   (lock, snapshot, whether the main checkout moved during the run).
4. After every stage the snapshot's HEAD and tracked files are re-verified; drift ends the run
   with verdict `INVALIDATED`. Only snapshot runs can be `ACCEPTED`.
5. The pre-commit hook (`.githooks/pre-commit`, enabled once per clone with
   `git config core.hooksPath .githooks`) refuses commits while a pipeline holds the lock.

Parallel development sessions claim the workspace before editing, so one session can never
commit another's unfinished work:

```powershell
.venv\Scripts\python.exe scripts/local/pipeline_guard.py lease-claim model-lifecycle --hours 4 --purpose "ollama lease rework"
.venv\Scripts\python.exe scripts/local/pipeline_guard.py status
.venv\Scripts\python.exe scripts/local/pipeline_guard.py lease-release model-lifecycle
```

While a lease is live, commits need `SELIA_WORKSPACE_OWNER=<owner>`. `--in-place` runs the
old way in the shared tree for quick developer checks; such runs are never `ACCEPTED`.

## The hosted GitHub workflow

- `.github/workflows/ci.yml` now runs **only when started by hand** (`workflow_dispatch`).
- It is optional and is **not** release evidence.
- Its test job still reports the model-dependent tests as failed; they are never skipped.
- A disabled or manual hosted check must never be reported as a passing check.

## Troubleshooting

| Symptom | Cause / action |
|---|---|
| Stage 1 BLOCKED "Docker engine" | Start Docker Desktop (`%LOCALAPPDATA%\Programs\DockerDesktop\Docker Desktop.exe`). |
| Stage 1 BLOCKED "Ollama model X" | Pull it once: `docker exec ollama ollama pull X`. |
| Stage 1 BLOCKED ".venv" | `powershell -ExecutionPolicy Bypass -File scripts/local/start-development.ps1 -Setup` |
| Stage 1 BLOCKED "Node.js 22 or later" | Install Node.js 22 or later. The mobile build tools use tar 8, which does not run on older versions (`engines` in `apps/mobile/package.json`). |
| Stage 3 FAIL "DRIFT" | `.venv` no longer matches the pins: re-run `start-development.ps1 -Setup`. |
| Stage 7 FAIL "FIXABLE" | Upgrade the named package in `apps/mobile` or `apps/desktop` and regenerate its lockfile. `apps/mobile/package.json` overrides `tar` and `plist` because the Capacitor 7 CLI still asks for vulnerable majors: remove an override once the CLI itself asks for a fixed version. After changing either, run `npm run cap:android` and rebuild the APK. |
| Stage 7 FAIL "COVERAGE" | Trivy did not report every locked package, so its result is not evidence. Check that `--include-dev-deps` is still passed. |
| Stage 7 BLOCKED "Trivy exited" | The vulnerability database could not be downloaded, or Docker is short of memory. The log shows Trivy's own message. |
| Stage 9 one test TIMEOUT | The stage log has the test's traceback (pytest-timeout, 600 s). |
| Stage 12 slow | A cold 9B load takes about 2 minutes on the RTX 4060 Laptop (measured): within the 15-minute timeout. |
| Stage 20 FAIL "Ollama reachable" | The containers reach Ollama through `host.docker.internal:11434`; the `ollama` container must publish 11434. |
| `localhost` connections slow on Windows | Windows tries IPv6 `::1` first. The scripts use `127.0.0.1` wherever TLS names allow. |
