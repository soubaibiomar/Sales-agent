"""
Public web chat checks on the release image through the Caddy proxy (stage 20, controls 16, 21, 28, 34).

In-process tests cannot see what the proxy does to a request, so these run against the real stack:
Origin reaches the application, the rate limit follows the real client address (never the proxy's and
never a forged header), and both body limits hold (64 KB in the application, 10 MB in Caddy).

The widget belongs to the disposable staging tenant and disappears with the stack.
"""
import hashlib
import json
import secrets
import subprocess

ORIGIN = "https://boutique.staging.selia.example.com"
SESSION = "/api/v1/channels/webchat/session"
SEND = "/api/v1/channels/webchat/send"
SESSIONS_PER_IP, MESSAGES_PER_SESSION = 30, 20  # docs/security/RATE_LIMIT_POLICY.md

# Runs inside the API container: a second client with its own address, still going through the proxy.
OTHER_CLIENT = """
import http.client, json, socket, ssl, sys
d = json.load(sys.stdin)
ctx = ssl._create_unverified_context()  # the CA is verified by the host-side checks
s = ctx.wrap_socket(socket.create_connection((d['proxy'], 443), 15), server_hostname='localhost')
c = http.client.HTTPSConnection('localhost', timeout=15); c.sock = s
c.request('POST', d['path'], json.dumps({'widget_id': d['widget']}), {'Content-Type': 'application/json', 'Origin': d['origin']})
print(c.getresponse().status)
"""
REDIS_KEYS = """
import asyncio, json, os, redis.asyncio as r
async def m():
    c = r.Redis.from_url(os.environ['REDIS_URL'])
    print(json.dumps([[k.decode(), int(await c.get(k) or 0), await c.ttl(k)] async for k in c.scan_iter(match='selia:rl:*:webchat-*')]))
asyncio.run(m())
"""


def _run(cmd, stdin=None):
    r = subprocess.run(cmd, input=stdin, capture_output=True, text=True, timeout=60)
    return r.returncode, (r.stdout + r.stderr).strip()


def _address(container: str) -> str:
    _, txt = _run(["docker", "inspect", "-f", "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}", container])
    return txt


def run(check, c, psql, tenant_id: str, api_container: str, proxy_container: str = "selia-staging-proxy") -> None:
    widget = f"wgt-{secrets.token_hex(6)}"
    code, txt = _run(psql, stdin=f"""
INSERT INTO tenant_channel_integrations (id, tenant_id, channel_type, provider_asset_id, is_active, config_json)
VALUES (gen_random_uuid()::text, '{tenant_id}', 'WEB_CHAT', '{widget}', true, '{json.dumps({"allowed_origins": [ORIGIN]})}');""")
    if code != 0:
        raise RuntimeError("could not register the staging widget: " + txt[-200:])

    # ---- Origin survives the proxy
    r = c.post(SESSION, json={"widget_id": widget}, headers={"Origin": ORIGIN})
    token = r.json().get("session_token", "") if r.status_code == 200 else ""
    check("web chat: registered origin opens a session (200)", bool(token), str(r.status_code))
    codes = [c.post(SESSION, json={"widget_id": widget}, headers=h).status_code
             for h in ({"Origin": "https://attacker.example.com"}, {})]
    check("web chat: another origin and a missing origin are refused (403)", codes == [403, 403], str(codes))

    # ---- one valid message, stored in the right tenant with an unsafe attachment
    auth = {"Origin": ORIGIN, "X-WebChat-Session-Token": token}
    r = c.post(SEND, headers=auth, json={"message": "Bonjour, avez-vous ce produit ?", "attachments": [
        {"file_name": "photo.jpg", "mime_type": "image/jpeg", "file_size": 1000, "url": "https://files.example.com/photo.jpg"}]})
    check("web chat: valid message accepted (200)", r.status_code == 200, str(r.status_code))
    msg_id = r.json().get("message_id", "") if r.status_code == 200 else "none"
    _, row = _run(psql, stdin=f"SELECT tenant_id, is_safe FROM message_attachments WHERE message_id = '{msg_id}';")
    check("web chat: stored in the widget's tenant, attachment marked unsafe", row == f"{tenant_id}|f", row.split("|")[-1][:80])

    # ---- the old request shape: tenant and session chosen by the caller
    legacy = {"tenant_id": tenant_id, "session_id": "s-1", "message": "bonjour"}
    r = c.post(SEND, headers={"Origin": ORIGIN}, json=legacy)
    check("web chat: legacy request without a session token refused (401)", r.status_code == 401, str(r.status_code))
    r = c.post(SEND, headers=auth, json=legacy)
    check("web chat: tenant_id in the body refused even with a valid token (422)", r.status_code == 422, str(r.status_code))
    r = c.post(SEND, headers={**auth, "Origin": "https://attacker.example.com"}, json={"message": "bonjour"})
    check("web chat: token used from another origin refused (403)", r.status_code == 403, str(r.status_code))

    # ---- body limits: the application's own answer is JSON, Caddy's has no JSON body
    r = c.post(SEND, headers=auth, json={"message": "x" * (70 * 1024)})
    check("web chat: 70 KB body refused by the application (413)",
          r.status_code == 413 and "too large" in r.text.lower(), str(r.status_code))
    r = c.post(SEND, headers=auth, content=b"x" * (11 * 1024 * 1024))
    check("web chat: 11 MB body refused (413)", r.status_code == 413, str(r.status_code))
    # A route that reads its whole body, so only Caddy's own limit can stop it.
    r = c.post("/api/v1/auth/login", content=b" " * (11 * 1024 * 1024), headers={"Content-Type": "application/json"})
    check("proxy: 11 MB body refused by Caddy's 10 MB limit (413)", r.status_code == 413, str(r.status_code))

    # ---- limits
    codes = []
    for _ in range(MESSAGES_PER_SESSION + 1):
        r = c.post(SEND, headers=auth, json={"message": "encore"})
        codes.append(r.status_code)
        if r.status_code != 200:
            break
    check("web chat: messages of one session are capped (429 + Retry-After)",
          codes[-1] == 429 and set(codes[:-1]) == {200} and r.headers.get("retry-after") == "60",
          f"{codes.count(200)} accepted, then {codes[-1]}")
    # A different forged address each time: trusting any of these headers would mean no limit at all.
    codes = []
    for i in range(SESSIONS_PER_IP + 1):
        spoof = f"203.0.113.{i + 1}"
        r = c.post(SESSION, json={"widget_id": widget}, headers={
            "Origin": ORIGIN, "X-Forwarded-For": spoof, "X-Real-IP": spoof, "Forwarded": f"for={spoof}"})
        codes.append(r.status_code)
        if r.status_code != 200:
            break
    check("web chat: sessions of one address are capped (429) despite forged forwarding headers",
          codes[-1] == 429 and set(codes[:-1]) == {200} and r.headers.get("retry-after") == "60",
          f"{codes.count(200)} accepted, then {codes[-1]}")
    code, txt = _run(["docker", "exec", "-i", api_container, "python", "-c", OTHER_CLIENT], stdin=json.dumps(
        {"proxy": _address(proxy_container), "path": SESSION, "widget": widget, "origin": ORIGIN}))
    check("web chat: another client address still gets a session through the proxy (200)",
          code == 0 and txt.splitlines()[-1:] == ["200"], txt[-80:])

    # ---- which addresses were counted
    _, txt = _run(["docker", "exec", api_container, "python", "-c", REDIS_KEYS])
    try:
        keys = json.loads(txt.splitlines()[-1])
    except (ValueError, IndexError):
        keys = []
    counted = {k.rsplit(":", 1)[-1] for k, _, _ in keys if ":webchat-session-ip:" in k}

    def digest(address):
        return hashlib.sha256(address.encode()).hexdigest()[:24]
    check("web chat: counters use the two real client addresses, not the proxy's or a forged one",
          len(counted) == 2 and digest(_address(api_container)) in counted and digest(_address(proxy_container)) not in counted
          and not counted & {digest(f"203.0.113.{i + 1}") for i in range(SESSIONS_PER_IP + 1)}
          and all(0 < ttl <= 60 for _, _, ttl in keys), f"{len(counted)} addresses counted")
