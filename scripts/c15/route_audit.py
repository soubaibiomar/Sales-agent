"""
Lists every HTTP route of the application by how it is protected (controls 04, 05).

    .venv/Scripts/python.exe scripts/c15/route_audit.py > <evidence>/route_audit.txt

Exit code 1 when a route needs only a login and neither checks a role nor acts on the caller's own
account. tests/security/test_control05_voice_callbacks.py enforces the same rule on every test run.
"""
import contextlib
import inspect
import io
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
with contextlib.redirect_stdout(io.StringIO()):
    from fastapi.routing import APIRoute
    from src.backend.main import app

LOGIN = {"get_security_context", "permission_checker", "_perm_dependency", "require_privileged_mfa"}
OWN = {"setup_mfa", "logout", "get_current_tenant", "switch_tenant", "get_my_profile", "update_my_profile"}
IN_BODY = re.compile(r"(_require\w*\([^\n]*\)|\"voice:copilot\" not in ctx\.permissions)")


def names(dependant):
    out = []
    for sub in dependant.dependencies:
        out += [getattr(sub.call, "__name__", str(sub.call))] + names(sub)
    return out


def walk(routes, prefix=""):
    for r in routes:
        if isinstance(r, APIRoute):
            yield sorted(r.methods)[0], prefix + r.path, r.endpoint, names(r.dependant)
        elif type(r).__name__ == "_IncludedRouter":
            sub = getattr(r, "router", None) or r.original_router
            yield from walk(sub.routes, prefix + (getattr(r, "prefix", "") or ""))


def main() -> int:
    rows = list(walk(app.routes))
    public = [x for x in rows if not LOGIN & set(x[3])]
    guarded = [x for x in rows if any("perm" in n or n == "require_privileged_mfa" for n in x[3])]
    rest = [x for x in rows if x not in public and x not in guarded]
    in_body, own, none = [], [], []
    for m, p, fn, _ in rest:
        hit = IN_BODY.search(inspect.getsource(fn))
        (in_body.append(f"{m} {p} -> {hit[1]}") if hit else own.append(f"{m} {p}") if fn.__name__ in OWN else none.append(f"{m} {p}"))
    print(f"HTTP routes {len(rows)} | login required {len(rows) - len(public)} | without login {len(public)}")
    print(f"Of the login routes: {len(guarded)} require a permission in the route declaration, {len(in_body)} check the role inside "
          f"the function, {len(own)} act on the caller's own account, {len(none)} have NO role check")
    for title, items in (("Without login (login, health, signed links and webhooks, voice-session tokens, public web chat)", [f"{m} {p}" for m, p, _, _ in public]),
                         ("Login required, role checked inside the function", in_body),
                         ("Login required, acts only on the caller's own account, session or membership", own),
                         ("Login required, NO role check", none or ["(none)"])):
        print(f"\n{title}:")
        for i in items:
            print("  " + i)
    return 1 if none else 0


if __name__ == "__main__":
    sys.exit(main())
