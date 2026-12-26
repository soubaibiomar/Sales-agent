"""
C13 helper run as a SEPARATE OS process by test_c13_providers_wire.py.

  digest <hex-body>                      -> prints body_digest(body) and Python hash(body) as JSON
  optout <pg-async-url> <tenant> <channel> <recipient> <directive>
                                         -> records the STOP through NotificationOrchestrator on
                                            PostgreSQL (its own engine, its own connection) and commits
"""
import asyncio
import json
import sys


def digest(hex_body: str) -> None:
    from src.backend.integrations.providers.webhook_auth import body_digest
    body = bytes.fromhex(hex_body)
    print(json.dumps({"sha256": body_digest(body), "python_hash": hash(body)}))


async def optout(url: str, tenant: str, channel: str, recipient: str, directive: str) -> None:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
    from src.backend.core.database import bind_tenant_context
    from src.backend.notifications.orchestrator import NotificationOrchestrator
    engine = create_async_engine(url)
    try:
        async with async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)() as s:
            await bind_tenant_context(s, tenant)
            ok = await NotificationOrchestrator(s).register_opt_out(tenant, channel, recipient, directive)
            await s.commit()
        print(json.dumps({"recorded": ok}))
    finally:
        await engine.dispose()


if __name__ == "__main__":
    if sys.platform == "win32":  # psycopg async needs a selector loop
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    if sys.argv[1] == "digest":
        digest(sys.argv[2])
    elif sys.argv[1] == "optout":
        asyncio.run(optout(*sys.argv[2:7]))
