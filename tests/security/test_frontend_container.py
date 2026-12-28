"""The web interface container (infra/frontend) must keep the protections the API gave the same pages."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def read(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def api_headers() -> dict:
    source = read("src/backend/main.py")
    found = {}
    for name, value in re.findall(r'response\.headers\["([^"]+)"\] = (\((?:\s*"[^"]*")+\s*\)|"[^"]*")', source):
        found[name] = "".join(re.findall(r'"([^"]*)"', value))
    found.pop("Cache-Control")  # static files only: "expires -1" in Nginx
    return found


def test_nginx_sends_the_same_security_headers_as_the_api():
    conf = read("infra/frontend/nginx.conf")
    sent = dict(re.findall(r'add_header (\S+) "([^"]*)" always;', conf))
    assert len(sent) == 7
    assert sent == api_headers()
    # the API's own copies are hidden, so no answer carries a header twice
    assert set(re.findall(r"proxy_hide_header (\S+);", conf)) == set(sent)


def test_no_location_drops_the_inherited_headers():
    conf = read("infra/frontend/nginx.conf")
    assert "add_header" not in conf[conf.index("location = / {"):].replace("No add_header in", "")


def test_operator_pages_stay_private_and_tokens_stay_out_of_the_logs():
    conf = read("infra/frontend/nginx.conf")
    for path in ("= /metrics", "= /openapi.json", "/api/docs"):
        assert re.search(rf"location {re.escape(path)}\s*{{ return 404; }}", conf)
    log_format = re.search(r"log_format path_only '([^']*)'", conf).group(1)
    assert not re.search(r"\$(request|request_uri|args|query_string|http_referer)\b", log_format)
    assert "proxy_set_header X-Forwarded-For $remote_addr;" in conf  # never the client's own value


def test_image_is_pinned_and_not_root():
    dockerfile = read("infra/frontend/Dockerfile")
    assert re.search(r"^FROM nginx/nginx-unprivileged:\S+@sha256:[0-9a-f]{64}$", dockerfile, re.M)
    assert re.search(r"^USER 101:101$", dockerfile, re.M)
    assert "HEALTHCHECK" in dockerfile


def test_only_loopback_ports_are_published():
    compose = read("docker-compose.app.yml") + read("docker-compose.canonical.yml")
    ports = re.findall(r'^\s+- "([\d.-]+:[\d.:/a-z-]+)"$', compose, re.M)
    assert "127.0.0.1:8088:8080" in ports
    assert all(p.startswith("127.0.0.1:") for p in ports)
