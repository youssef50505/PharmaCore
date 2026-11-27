"""The client IP the API sees (audit log, PIN throttle) must not be forgeable by a request header.

The Docker image runs uvicorn with --forwarded-allow-ips='*', which makes uvicorn believe the LEFTMOST address in
X-Forwarded-For. So whatever sits in front of the API must send a header the client cannot extend:
nginx with $proxy_add_x_forwarded_for appends to the client's own header, $remote_addr replaces it, and Caddy
ignores incoming X-Forwarded-* values by default. These tests read the shipped configs and replay what each
front end would send, through uvicorn's real ProxyHeadersMiddleware."""
import asyncio
import re
from pathlib import Path

import pytest
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

ROOT = Path(__file__).resolve().parent.parent.parent
NGINX = (ROOT / "frontend" / "nginx.conf").read_text(encoding="utf-8")
CADDY = (ROOT / "deploy" / "Caddyfile").read_text(encoding="utf-8")
DOCKERFILE = (ROOT / "backend" / "Dockerfile").read_text(encoding="utf-8")


def api_location(conf: str) -> str:
    m = re.search(r"location\s+/api/\s*\{(.*?)\n\s*\}", conf, re.S)
    assert m, "no /api/ location in nginx.conf"
    return m.group(1)


def trusted_hosts_from_dockerfile() -> str:
    m = re.search(r"--forwarded-allow-ips='?([^'\s\"]+)'?", DOCKERFILE)
    assert m, "Dockerfile no longer sets --forwarded-allow-ips"
    return m.group(1)


def client_seen_by_uvicorn(xff_header: str, trusted: str) -> str:
    seen = []

    async def inner(scope, receive, send):
        seen.append(scope["client"][0])

    scope = {"type": "http", "client": ("172.18.0.3", 41000), "headers": [(b"x-forwarded-for", xff_header.encode())]}
    asyncio.run(ProxyHeadersMiddleware(inner, trusted_hosts=trusted)(scope, None, None))
    return seen[0]


def test_nginx_replaces_x_forwarded_for_instead_of_appending():
    loc = api_location(NGINX)
    xff = re.search(r"proxy_set_header\s+X-Forwarded-For\s+([^;]+);", loc)
    assert xff, "nginx /api/ must set X-Forwarded-For"
    assert "proxy_add_x_forwarded_for" not in xff.group(1), "appending keeps the client's own forged entries"
    assert xff.group(1).strip() == "$remote_addr"


def test_forged_header_does_not_change_the_client_ip_through_nginx():
    attacker_header, real_peer = "6.6.6.6", "203.0.113.9"
    value = re.search(r"proxy_set_header\s+X-Forwarded-For\s+([^;]+);", api_location(NGINX)).group(1).strip()
    # what nginx puts on the wire for each directive, given the attacker's own X-Forwarded-For
    sent = f"{attacker_header}, {real_peer}" if value == "$proxy_add_x_forwarded_for" else real_peer
    assert client_seen_by_uvicorn(sent, trusted_hosts_from_dockerfile()) == real_peer


def test_caddy_sends_api_traffic_straight_to_the_api_with_a_body_limit():
    # Caddy overwrites incoming X-Forwarded-For by default, so the API gets the real client address;
    # going through the web container would hide it behind that container's address.
    api = CADDY.index("handle /api/*")
    default = re.search(r"handle\s*\{", CADDY).start()
    assert api < CADDY.index("reverse_proxy api:8000") < default, "/api/* must go to api:8000 before the catch-all"
    assert re.search(r"max_size\s+20MB", CADDY[api:default]), "keep the 20 MB upload limit nginx had"
    assert "reverse_proxy web:80" in CADDY[default:]


def test_demo_of_the_old_behaviour_is_what_the_fix_prevents():
    # documents the failure mode so nobody switches back: append mode + trust-all gives the attacker's address
    assert client_seen_by_uvicorn("6.6.6.6, 203.0.113.9", "*") == "6.6.6.6"
