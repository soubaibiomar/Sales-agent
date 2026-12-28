# ADR-013: Local-First CI/CD and Separate Development, Test and Production Environments

- **Status:** Accepted (owner decision, 2026-11-30)
- **Supersedes:** the GitHub-hosted CI release gate described in report 18 (`.github/workflows/ci.yml`)

## Context

- **Hosted runners can't run the suite.** Selia's mandatory tests depend on local AI and speech resources that GitHub-hosted runners don't have:
  - Ollama with `qwen3.5:4b` and `qwen3.5:9b-q4_K_M` on an 8 GB RTX 4060;
  - `embeddinggemma`;
  - the faster-whisper ASR models;
  - the Piper voices.
- **Hosted CI could not pass.** On GitHub, 14 model-dependent tests always fail. Earlier, a test-fixture hang held every run until the 6-hour limit (report 20).
- **Owner constraints:**
  - no self-hosted runner;
  - no cloud infrastructure;
  - no model downloads on hosted runners;
  - no skipping of tests to obtain a green status.

## Decision

1. **GitHub's role.** GitHub stores the source code, the Git history and the release documentation. It is not part of the release pipeline.
2. **Local pipeline.** The authoritative pipeline is `scripts/local/pipeline.ps1`, a 21-stage local pipeline described in [docs/LOCAL_CICD.md](../LOCAL_CICD.md). Every stage has a timeout, an exit code, a duration, a structured log and a PASS / FAIL / BLOCKED status. Only a full run on a clean commit with every stage PASS is ACCEPTED. Only an ACCEPTED run can be deployed, and only on explicit request.
3. **Hosted workflow.** The hosted workflow stays in the repository as a manual, optional check (`workflow_dispatch` only). A manual hosted run is not release evidence.
4. **Three environments,** separated by Compose project, containers, network, database, storage, ports and credentials:

| | Development | Test | Local production |
|---|---|---|---|
| Compose project | `infra` | `selia-test` | `selia-prod` |
| PostgreSQL | `sales_ai_db` on 127.0.0.1:5432 | `sales_ai_test` on 127.0.0.1:55432 | `sales_ai_db`, no host port |
| Redis / MinIO | 127.0.0.1:6379 / 9000 | 127.0.0.1:56379 / 59000 | no host ports |
| Data | named volumes (dev) | tmpfs, rebuilt by the migrations on every run | persistent named volumes `selia_prod_*` |
| Credentials | public dev defaults | public dev defaults (`infra/selia-test.env`) | generated secrets in `infra/selia-prod.env` (gitignored) |
| Network | `sales_ai_internal` | `selia_test_internal` | `selia_prod_internal` |
| Access | developer tools | pipeline only | https://localhost:8443 (proxy bound to 127.0.0.1) |

   - **Ephemeral staging:** stage 20 deploys each release candidate to a fourth, throwaway stack (`selia-staging`, tmpfs, random secrets, 127.0.0.1:18443) before it can be accepted.

5. **Shared inference.** All environments share the host's single Ollama instance. Safety comes from three things:
   - model leases and the 4B/9B exclusion of ADR-011;
   - per-request tenant scoping in the application;
   - embeddings forced onto the CPU, so they never take VRAM from the LLM.
6. **Pinned interpreter.** The pipeline runs in the project's own virtualenv `.venv`, built only from the pinned requirements. The shared global interpreter had drifted:
   - it still had the vulnerable PyJWT 2.14.0 and filelock 4.0.1;
   - an unrelated package conflicted with `click`.

## Consequences

- **The local machine is now the release gate.** If it is off, nothing is released. That is acceptable for a locally operated product.
- **Real tests and real gates.**
  - Every mandatory test, including the model and voice tests, runs against real local dependencies.
  - Gitleaks scans the complete reachable history (`--log-opts=--all`), so no commit range can go stale after a history rewrite.
  - Trivy and the SBOM run on the locally built image.
- **Not public production.** Local production is local-only. It is not a public, enterprise-scale production deployment. External payment, telephony and messaging providers remain classified separately (report 20, section 5).
