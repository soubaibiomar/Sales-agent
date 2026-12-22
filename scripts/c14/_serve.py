"""Runs the production FastAPI app under uvicorn on a selector event loop (psycopg async on Windows).
Usage: python scripts/c14/_serve.py PORT   (configuration comes from the environment)."""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import uvicorn  # noqa: E402

from src.backend.main import app  # noqa: E402

if __name__ == "__main__":
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=int(sys.argv[1]), log_level="warning",
                                           access_log=False))
    asyncio.run(server.serve(), loop_factory=asyncio.SelectorEventLoop)
