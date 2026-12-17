"""Serve src/frontend under /app with the production CSP headers (static preview only, no backend).

Used by scripts/c08/c08_capture.mjs to produce the C08/C09 evidence. The CSP string mirrors the one set by
src/backend/main.py so the preview is verified under production policy. Binds to 127.0.0.1 only.
Usage: python scripts/c08/c08_static_server.py src/frontend [port]
"""
import http.server, socketserver, sys, os
ROOT = sys.argv[1]
PORT = int(sys.argv[2]) if len(sys.argv) > 2 else 8766
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; style-src-attr 'unsafe-inline'; "
       "img-src 'self' data:; media-src 'self' blob: data:; font-src 'self'; connect-src 'self'; "
       "object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'")
class H(http.server.SimpleHTTPRequestHandler):
    def translate_path(self, path):
        p = path.split('?', 1)[0].split('#', 1)[0]
        if p.startswith('/app/'): p = p[4:]
        return os.path.join(ROOT, *[x for x in p.split('/') if x and x != '..'])
    def end_headers(self):
        self.send_header('Content-Security-Policy', CSP)
        self.send_header('Permissions-Policy', 'microphone=(self), camera=(), geolocation=()')
        self.send_header('Cache-Control', 'no-store')
        super().end_headers()
    def log_message(self, *a): pass
socketserver.ThreadingTCPServer.allow_reuse_address = True
with socketserver.ThreadingTCPServer(('127.0.0.1', PORT), H) as s:
    s.serve_forever()
