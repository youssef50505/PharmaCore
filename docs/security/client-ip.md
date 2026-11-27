# Client IP behind the proxies

The API records the caller's IP in the audit log and uses it for the PIN-switch throttle (`pinip:<ip>`). It reads it
from uvicorn's `request.client.host`. The image starts uvicorn with `--proxy-headers --forwarded-allow-ips='*'`, so
uvicorn takes the **leftmost** address of `X-Forwarded-For`. That is only safe when the proxy in front sends a header the
client cannot extend.

## What was wrong (found Nov 2026)

`frontend/nginx.conf` used `proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for`. That variable is the
client's own `X-Forwarded-For` plus the address nginx saw. A client could send `X-Forwarded-For: 6.6.6.6` and the API
would record 6.6.6.6: forged audit IPs, and a new fake address for every PIN attempt to dodge the per-IP throttle (the
per-user throttle still held). Replaying it through uvicorn's `ProxyHeadersMiddleware` gave `6.6.6.6`.

## What it is now

| Path | What the API sees |
| --- | --- |
| Direct (`http://host:8080`, nginx only) | nginx sets `X-Forwarded-For $remote_addr`: the real peer, nothing the client sent |
| HTTPS profile (Caddy) | Caddy sends `/api/*` straight to `api:8000`. Caddy ignores incoming `X-Forwarded-*` values by default and sets its own, so the API gets the real client |

Caddy does not go through the web container for `/api`, because nginx would then only see Caddy's address and every
user would share one IP (and one PIN throttle). The 20 MB upload limit nginx had is kept in the Caddyfile.

## If you put something else in front (Cloudflare, a load balancer)

Do not trust its header blindly. Either let the API container be reached only through a proxy that overwrites
`X-Forwarded-For`, or change `--forwarded-allow-ips` to that proxy's address so uvicorn picks the rightmost untrusted
entry. Cloudflare in front of Caddy needs Caddy's `trusted_proxies` option, see the Caddy reverse_proxy docs.

## Research and decision

* uvicorn settings and `ProxyHeadersMiddleware`: https://uvicorn.dev/settings/ and https://uvicorn.dev/deployment/ . `'*'` is only for setups where proxies remove existing headers before setting their own. With a trusted list uvicorn takes the first untrusted address from the right.
* nginx: Maxim Dounin (nginx maintainer) on `$proxy_add_x_forwarded_for` vs `$remote_addr`, https://mailman.nginx.org/pipermail/nginx/2014-September/045098.html . Realip module: https://nginx.org/en/docs/http/ngx_http_realip_module.html
* Caddy: https://caddyserver.com/docs/caddyfile/directives/reverse_proxy (headers section) says incoming `X-Forwarded-*` values are ignored by default.
* Rejected: trusting private ranges in uvicorn (a LAN user would pass as a trusted proxy and could forge the address); nginx `real_ip` with `set_real_ip_from` (needs Caddy's fixed address, which compose does not pin); dropping per-IP throttle (still useful as a floor, NIST SP 800-63B-4 section 3.2.2 keeps the per-account counter as the primary control).
* Not verified here: the nginx and Caddy files were not run (no nginx, Caddy or Docker in the review sandbox). The directives used are the documented ones, and the tests replay the exact header each front end sends through uvicorn's real middleware. Run `docker compose up` once and send `curl -H 'X-Forwarded-For: 6.6.6.6' http://localhost:8080/api/...`, then check the audit IP is not 6.6.6.6.
