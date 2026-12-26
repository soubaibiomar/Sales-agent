"""
C13 local wire lab: real-socket provider stand-ins on ephemeral loopback ports.

* WireStub - a threaded HTTP/1.1 server (stdlib http.server) with programmable routes. Every
  request is recorded (method, path, query, headers, body). Nothing is mocked inside the client:
  the adapters open real TCP connections, send real HTTP and parse real responses.
* ProviderStubs - Stripe-, Meta Graph-, Twilio- and n8n-shaped behaviour on one WireStub,
  including Idempotency-Key replay, scripted 429/503 responses and slow (timeout) responses.
* SmtpSink - a minimal ESMTP server (stdlib socketserver) that captures the raw MIME message.

No external network is touched; every socket binds 127.0.0.1:0 and is closed by stop().
"""
from __future__ import annotations

import base64
import json
import socketserver
import threading
import time
import urllib.parse
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, List, Optional, Tuple

Response = Tuple[int, Dict[str, str], bytes]


class WireStub:
    def __init__(self) -> None:
        self.requests: List[Dict[str, Any]] = []
        self._routes: List[Tuple[str, str, Callable[[Dict[str, Any]], Response]]] = []
        self._lock = threading.Lock()
        stub = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_a):  # keep test output clean
                return

            def _serve(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                parsed = urllib.parse.urlsplit(self.path)
                req = {"method": self.command, "path": parsed.path,
                       "query": dict(urllib.parse.parse_qsl(parsed.query)),
                       "headers": {k: v for k, v in self.headers.items()}, "body": body, "at": time.time()}
                with stub._lock:
                    stub.requests.append(req)
                status, headers, payload = stub._dispatch(req)
                try:
                    self.send_response(status)
                    for k, v in headers.items():
                        self.send_header(k, v)
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    pass  # the client gave up (timeout drills)

            do_GET = do_POST = _serve

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def route(self, method: str, prefix: str, fn: Callable[[Dict[str, Any]], Response]) -> None:
        self._routes.append((method, prefix, fn))

    def _dispatch(self, req: Dict[str, Any]) -> Response:
        best = None
        for method, prefix, fn in self._routes:
            if method == req["method"] and req["path"].startswith(prefix):
                if best is None or len(prefix) > len(best[0]):
                    best = (prefix, fn)
        if best is None:
            return 404, {"Content-Type": "application/json"}, b'{"error":"no route"}'
        return best[1](req)

    def start(self) -> "WireStub":
        self._thread.start()
        return self

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self._thread.join(timeout=5)

    def matching(self, method: str, prefix: str) -> List[Dict[str, Any]]:
        with self._lock:
            return [r for r in self.requests if r["method"] == method and r["path"].startswith(prefix)]


def _json(status: int, obj: Any, headers: Optional[Dict[str, str]] = None) -> Response:
    h = {"Content-Type": "application/json"}
    h.update(headers or {})
    return status, h, json.dumps(obj).encode("utf-8")


class ProviderStubs:
    """Stripe / Graph / Twilio / n8n behaviour. `script[name]` holds queued fault responses."""

    def __init__(self, stub: WireStub, *, twilio_sid: str, twilio_token: str, graph_version: str = "v21.0",
                 phone_number_id: str = "pn_wire", n8n_secret: str = "n8n_wire_secret") -> None:
        self.stub = stub
        self.script: Dict[str, List[Any]] = {"graph": [], "twilio": [], "stripe_create": [], "stripe_refund": [],
                                             "stripe_refund_list": [], "n8n": []}
        self.slow: Dict[str, List[float]] = {"stripe_create": [], "stripe_refund": []}
        self.intents: Dict[str, Dict[str, Any]] = {}
        self.refunds: Dict[str, Dict[str, Any]] = {}
        self.idem: Dict[str, Response] = {}
        self.side_effects: Dict[str, int] = {"graph": 0, "twilio": 0, "stripe_intent": 0, "stripe_refund": 0, "n8n": 0}
        self.twilio_sid, self.twilio_token = twilio_sid, twilio_token
        self.n8n_secret = n8n_secret
        self.n8n_signature_valid: List[bool] = []
        self.refund_status = "succeeded"
        stub.route("POST", f"/{graph_version}/{phone_number_id}/messages", self._graph)
        stub.route("POST", f"/2010-04-01/Accounts/{twilio_sid}/Messages.json", self._twilio)
        stub.route("POST", "/v1/payment_intents", self._stripe_create)
        stub.route("GET", "/v1/payment_intents/search", self._stripe_search)
        stub.route("POST", "/v1/refunds", self._stripe_refund)
        stub.route("GET", "/v1/refunds", self._stripe_list_refunds)
        stub.route("POST", "/webhook/selia", self._n8n)

    # -- helpers ---------------------------------------------------------------
    def _scripted(self, name: str) -> Optional[Response]:
        if self.script[name]:
            status, headers = self.script[name].pop(0)
            return _json(status, {"error": {"message": f"scripted {status}"}}, headers)
        return None

    def _idempotent(self, req, name: str, make: Callable[[], Response]) -> Response:
        key = req["headers"].get("Idempotency-Key")
        if key and f"{name}:{key}" in self.idem:
            return self.idem[f"{name}:{key}"]
        resp = make()
        if key and 200 <= resp[0] < 300:
            self.idem[f"{name}:{key}"] = resp
        return resp

    # -- Meta Graph ------------------------------------------------------------
    def _graph(self, req) -> Response:
        if req["headers"].get("Authorization") != "Bearer wa_wire_token":
            return _json(401, {"error": {"message": "invalid token"}})
        fault = self._scripted("graph")
        if fault:
            return fault

        def make():
            self.side_effects["graph"] += 1
            return _json(200, {"messaging_product": "whatsapp", "contacts": [{"wa_id": json.loads(req["body"])["to"]}],
                               "messages": [{"id": f"wamid.{uuid.uuid4().hex}"}]}, {"x-fb-trace-id": uuid.uuid4().hex[:10]})
        return self._idempotent(req, "graph", make)

    # -- Twilio ----------------------------------------------------------------
    def _twilio(self, req) -> Response:
        expected = "Basic " + base64.b64encode(f"{self.twilio_sid}:{self.twilio_token}".encode()).decode()
        if req["headers"].get("Authorization") != expected:
            return _json(401, {"code": 20003, "message": "Authenticate"})
        fault = self._scripted("twilio")
        if fault:
            return fault

        def make():
            self.side_effects["twilio"] += 1
            form = dict(urllib.parse.parse_qsl(req["body"].decode()))
            return _json(201, {"sid": f"SM{uuid.uuid4().hex}", "status": "queued", "to": form.get("To")},
                         {"Twilio-Request-Id": f"RQ{uuid.uuid4().hex[:12]}"})
        return self._idempotent(req, "twilio", make)

    # -- Stripe ----------------------------------------------------------------
    def _stripe_auth(self, req) -> bool:
        return req["headers"].get("Authorization") == "Bearer sk_test_wire_lab"

    def _stripe_create(self, req) -> Response:
        if not self._stripe_auth(req):
            return _json(401, {"error": {"message": "auth"}})
        fault = self._scripted("stripe_create")
        if fault:
            return fault

        def make():
            form = dict(urllib.parse.parse_qsl(req["body"].decode()))
            pid = f"pi_{uuid.uuid4().hex[:20]}"
            obj = {"id": pid, "object": "payment_intent", "amount": int(form["amount"]), "currency": form["currency"],
                   "status": "requires_payment_method", "client_secret": f"{pid}_secret_{uuid.uuid4().hex[:8]}",
                   "metadata": {"selia_ref": form.get("metadata[selia_ref]")}}
            self.intents[pid] = obj
            self.side_effects["stripe_intent"] += 1
            return _json(200, obj)
        resp = self._idempotent(req, "stripe_create", make)
        if self.slow["stripe_create"]:
            time.sleep(self.slow["stripe_create"].pop(0))  # processed, but the answer arrives too late
        return resp

    def _stripe_search(self, req) -> Response:
        query = req["query"].get("query", "")
        ref = query.split(":'", 1)[-1].rstrip("'") if ":'" in query else ""
        data = [o for o in self.intents.values() if o["metadata"].get("selia_ref") == ref]
        return _json(200, {"object": "search_result", "data": data})

    def _stripe_refund(self, req) -> Response:
        if not self._stripe_auth(req):
            return _json(401, {"error": {"message": "auth"}})
        fault = self._scripted("stripe_refund")
        if fault:
            return fault

        def make():
            form = dict(urllib.parse.parse_qsl(req["body"].decode()))
            rid = f"re_{uuid.uuid4().hex[:20]}"
            obj = {"id": rid, "object": "refund", "amount": int(form["amount"]), "status": self.refund_status,
                   "payment_intent": form["payment_intent"], "metadata": {"selia_ref": form.get("metadata[selia_ref]")}}
            self.refunds[rid] = obj
            self.side_effects["stripe_refund"] += 1
            return _json(200, obj)
        resp = self._idempotent(req, "stripe_refund", make)
        if self.slow["stripe_refund"]:
            time.sleep(self.slow["stripe_refund"].pop(0))
        return resp

    def _stripe_list_refunds(self, req) -> Response:
        fault = self._scripted("stripe_refund_list")
        if fault:
            return fault
        pi = req["query"].get("payment_intent")
        return _json(200, {"data": [r for r in self.refunds.values() if r["payment_intent"] == pi]})

    # -- n8n -------------------------------------------------------------------
    def _n8n(self, req) -> Response:
        from src.backend.integrations.n8n import N8NIntegrationGateway
        fault = self._scripted("n8n")
        if fault:
            return fault
        h = req["headers"]
        ok = N8NIntegrationGateway.verify_signature(
            self.n8n_secret, req["body"], h.get("X-Sales-AI-Signature", ""), int(h.get("X-Sales-AI-Timestamp", "0")))
        self.n8n_signature_valid.append(ok)
        return self._idempotent(req, "n8n", lambda: (self.side_effects.__setitem__("n8n", self.side_effects["n8n"] + 1)
                                                     or _json(200 if ok else 401, {"received": ok})))


class SmtpSink:
    """Minimal ESMTP receiver. RCPT addresses starting with 'reject' get 550; 'tempfail' gets 451."""

    def __init__(self) -> None:
        self.messages: List[Dict[str, Any]] = []
        sink = self

        class Handler(socketserver.StreamRequestHandler):
            def _reply(self, line: str) -> None:
                self.wfile.write((line + "\r\n").encode("ascii"))
                self.wfile.flush()

            def handle(self) -> None:
                self._reply("220 selia-wire-sink ESMTP")
                mail_from, rcpts = None, []
                while True:
                    raw = self.rfile.readline()
                    if not raw:
                        return
                    line = raw.decode("utf-8", "replace").rstrip("\r\n")
                    cmd = line[:4].upper()
                    if cmd in ("EHLO", "HELO"):
                        self.wfile.write(b"250-selia-wire-sink\r\n250 8BITMIME\r\n")
                        self.wfile.flush()
                    elif cmd == "MAIL":
                        mail_from, rcpts = line.split(":", 1)[1].strip(), []
                        self._reply("250 OK")
                    elif cmd == "RCPT":
                        addr = line.split(":", 1)[1].strip().strip("<>")
                        if addr.startswith("reject"):
                            self._reply("550 5.1.1 mailbox unavailable")
                        elif addr.startswith("tempfail"):
                            self._reply("451 4.3.0 try again later")
                        else:
                            rcpts.append(addr)
                            self._reply("250 OK")
                    elif cmd == "DATA":
                        self._reply("354 end with <CRLF>.<CRLF>")
                        chunks = []
                        while True:
                            data_line = self.rfile.readline()
                            if data_line in (b".\r\n", b".\n", b""):
                                break
                            chunks.append(data_line[1:] if data_line.startswith(b"..") else data_line)
                        sink.messages.append({"from": mail_from, "rcpts": list(rcpts), "raw": b"".join(chunks)})
                        self._reply("250 2.0.0 queued")
                    elif cmd == "QUIT":
                        self._reply("221 bye")
                        return
                    else:  # RSET, NOOP
                        self._reply("250 OK")

        class Server(socketserver.ThreadingTCPServer):
            allow_reuse_address = True
            daemon_threads = True

        self.server = Server(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def start(self) -> "SmtpSink":
        self._thread.start()
        return self

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self._thread.join(timeout=5)
