# mcpo-openapi-converter

Small conversion layer between **mcpo** (which serves its Home Assistant MCP tools as an OpenAPI
**3.1.0** schema) and **Open WebUI**, which can only parse OpenAPI **3.0.x**. Without this service the
Smart Home connector shows up in the UI but loads **zero functions** into the model.

## How it works

- `GET /openapi.json` – fetches the live schema from the upstream mcpo server, downgrades it on the fly
  (3.1 → 3.0.3: `$defs` → `components/definitions`, `examples[]` → `example`, flattened
  `type: [..., "null"]` lists) and caches it (default 5 min, `CACHE_TTL` env var; `0` disables caching)
- Everything else (`POST /HassTurnOn`, `/GetLiveContext`, …) is proxied unchanged to the upstream mcpo server
- Optional API key required on every endpoint except `/` (`X-API-Key` header or `Authorization: Bearer <key>`),
  set via the `API_KEY` environment variable – empty means no auth (LAN-only usage)

## Environment

| Var | Required | Meaning |
|---|---|---|
| `UPSTREAM` | yes | base URL of the upstream mcpo tool server (e.g. `http://<stack-host>:8001/homeassistant`) |
| `API_KEY` | optional | bearer key; also forwarded to the upstream server when set |
| `CACHE_TTL` | optional | spec cache in seconds (default 300, `0` disables) |

`UPSTREAM` has no default on purpose: an unset value returns a clear `503` instead of proxying to an
unexpected host. In the compose stack it is derived from `STACK_HOST_IP` in `.env`.

## Deploy (mcpo host, port 9099)

```bash
git clone https://github.com/szsifko/mcpo-openapi-converter.git /opt/mcpo-openapi-converter && cd /opt/mcpo-openapi-converter
docker build -t mcpo-openapi-converter .
docker run -d --name mcpo-openapi-converter --restart unless-stopped \
  -p 9099:9099 \
  -e UPSTREAM=http://<stack-host>:8001/homeassistant \
  -e API_KEY="<your-secret-key>" \
  mcpo-openapi-converter
```

## Verify

```bash
curl -s http://127.0.0.1:9099/                            # health check (no key needed)
curl -s -H "Authorization: Bearer <your-secret-key>" \
  http://127.0.0.1:9099/openapi.json | head -c 40         # expect {"openapi": "3.0.3"...}
```

In Open WebUI the Smart Home connector then uses this service as its base URL (or keeps mcpo as base
and points only the spec field here), with authentication set to **Bearer** using the same key.

Keep port 9099 LAN-only.
