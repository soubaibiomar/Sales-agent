# Selia Local Testing

The TEST environment exists only for automated testing: regression, security, synthetic tenants, integration, AI evaluation and failure injection.

## Isolated test infrastructure

```powershell
.venv\Scripts\python scripts\local\selia_local.py test-env up      # or: status / down
```

- **Compose project:** `selia-test` (`infra/docker-compose.yml` plus `infra/docker-compose.test.yml`).
- **Configuration:** `infra/selia-test.env`. It is committed on purpose and contains only the public development defaults.
- **Services:**
  - PostgreSQL `sales_ai_test` on 127.0.0.1:55432;
  - Redis on :56379;
  - MinIO on :59000;
  - network `selia_test_internal`.
- **Data on tmpfs:** every recreate starts from an empty database, which only the versioned migrations build. No volume is ever deleted, and no test can reach development or production data.
- **Database target:** tests find the database through `tests/pg_target.py`, from the environment variables `SELIA_TEST_PG_HOST`, `SELIA_TEST_PG_PORT` and `SELIA_TEST_PG_DB`. The pipeline sets them to the TEST stack. Without them, the tests fall back to the development database, as before.

## Running

```powershell
powershell -ExecutionPolicy Bypass -File scripts/local/test.ps1            # all test stages
powershell -ExecutionPolicy Bypass -File scripts/local/pipeline.ps1        # full release pipeline
```

## Nothing is weakened

- The **whole** suite runs, including the tests that need the real local AI and voice stack:
  - real embeddings, RAG ingestion and retrieval, cross-tenant RAG isolation and document ACLs;
  - Qwen 4B and 9B inference, context limits and streaming generation leases;
  - Piper synthesis and ASR;
  - the voice agent, the WebSocket lifecycle, binary PCM streaming, WebSocket error handling and database-connection cleanup (the fixes of `5e3d8ba` and `8fb0e00`).
- The pipeline never passes `-k`, `-m`, `--deselect` or `--ignore`.
- A skipped mandatory test counts as **not passed** in stages 10 to 16.
- Each test has a 600-second timeout, so a hang fails with its traceback instead of stalling the run.

## Known suite characteristic

- **Run order matters.** `tests/integration/test_step03_real_postgres.py` passes inside the full suite, but fails when run on its own on Windows.
  - When run alone, psycopg rejects the default Proactor event loop.
  - In the full run, an earlier module installs a compatible loop first.
  - This predates the local pipeline. Run the directory or the full suite rather than that file alone.

## Measured on this host

- Measured values for each run are in `evidence/local-pipeline/<run>/ollama_probe.json` and `voice_probe.json`.
- They are measurements on this laptop, not SLO targets (AGENTS.md section 6).
