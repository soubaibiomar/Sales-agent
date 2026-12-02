# Selia Local Development

The DEVELOPMENT environment is for implementation, debugging, fixtures and experiments. It never shares a database, storage or credentials with TEST or LOCAL PRODUCTION (see [ADR-013](adr/ADR-013-local-first-cicd-and-environments.md)).

## Machine

- **Hardware:** Windows 11, Intel i7-13620H, 16 GB RAM, NVIDIA RTX 4060 Laptop (8 GB VRAM).
- **Docker Desktop:** WSL2 backend.
- **Ollama:** runs in the `ollama` container with the GPU, published on 127.0.0.1:11434.

| Model | Role | Where |
|---|---|---|
| `qwen3.5:4b` | default LLM, resident during interactive turns | GPU |
| `qwen3.5:9b-q4_K_M` | reasoning, loaded on demand, never at the same time as 4B | GPU |
| `embeddinggemma:latest` | RAG embeddings | **CPU** (`num_gpu: 0`) |
| faster-whisper `small` (int8) | speech-to-text | CPU, Hugging Face cache `%USERPROFILE%\.cache\huggingface\hub` |
| Piper `fr_FR-siwis-medium`, `en_US-lessac-medium`, `ar_JO-kareem-medium` | text-to-speech | CPU, `%LOCALAPPDATA%\sales-ai\piper-voices` |

## First-time setup

```powershell
powershell -ExecutionPolicy Bypass -File scripts/local/start-development.ps1 -Setup
```

This creates `.venv`, the project virtualenv, which is gitignored. It contains exactly the pinned `requirements.txt` and `requirements-dev.txt`. Always use it: the global Python had drifted to vulnerable versions of PyJWT and filelock.

## Daily use

```powershell
powershell -ExecutionPolicy Bypass -File scripts/local/start-development.ps1        # infra + migrations
powershell -ExecutionPolicy Bypass -File scripts/local/start-development.ps1 -Api   # ... and the API on :8765
powershell -ExecutionPolicy Bypass -File scripts/local/start-development.ps1 -Stop  # stop (volumes kept)
```

- **Infrastructure:**
  - Compose project `infra`;
  - PostgreSQL `sales_ai_db` on 127.0.0.1:5432;
  - Redis on :6379, MinIO on :9000 / console :9001.
  - Public development credentials, defaults of `infra/docker-compose.yml`.
- **API:** runs on http://127.0.0.1:8765 as the least-privileged role `sales_app_user`, so RLS applies exactly as in production. The UI is at http://127.0.0.1:8765/app/login.html.
- **Ad-hoc tests:** `.venv\Scripts\python -m pytest tests/...` targets the development database by default. For the isolated test database, use the pipeline (`scripts/local/test.ps1`) or set `SELIA_TEST_PG_PORT=55432` and `SELIA_TEST_PG_DB=sales_ai_test` after `selia_local.py test-env up`.

## Rules

- **Fixtures:** development data is disposable, but never copy it into production.
- **Migrations:** schema changes are new numbered files in `src/backend/migrations/`, mirrored in `infra/init-db.sql`. Never edit a migration that has been applied.
- **Line endings:** migration checksums ignore CRLF/LF, so Windows and Linux checkouts agree. A real edit is still rejected.
- **Commits:** no Claude co-author trailers. Do not force-push. Do not modify `main` without the owner's approval.
