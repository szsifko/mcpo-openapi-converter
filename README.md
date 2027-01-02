# mcpo-openapi-converter

Small conversion and curation layer between **mcpo** (which serves its Home Assistant MCP tools
as an OpenAPI **3.1.0** schema) and **Open WebUI**, which can only parse OpenAPI **3.0.x**.
Without this service the Smart Home connector shows up in the UI but loads **zero functions**
into the model.

Beyond the downgrade it trims the exposed tool set and shortens tool/parameter descriptions,
which cuts the prompt footprint of every request.

## How it works

- `GET /openapi.json` – fetches the live schema from the upstream mcpo server and downgrades it
  on the fly, then caches the result (default 5 min, `CACHE_TTL`):
  - `3.1 -> 3.0.3`: `$defs` → `components/definitions`, `examples[]` → `example`,
    `type: [..., "null"]` → `type` + `nullable: true`
  - `$ref` values are rewritten recursively (not by string replacement)
  - unreferenced definitions are pruned, so removed tools stop costing tokens
  - tools blocked via `TOOLS_ALLOW` / `TOOLS_DENY` are removed from the spec
  - tool and parameter descriptions are replaced with the curated texts from `descriptions.py`
- Everything else (`POST /HassTurnOn`, `/GetLiveContext`, …) is proxied unchanged to the upstream
  mcpo server. Tools that are not exposed are refused with `404`, so the model cannot call them
  from stale conversation memory.
- Optional API key required on every endpoint except `/` (`X-API-Key` header or
  `Authorization: Bearer <key>`), set via the `API_KEY` environment variable – empty means no auth
  (LAN-only usage).

## Environment

| Var | Required | Default | Meaning |
|---|---|---|---|
| `UPSTREAM` | yes | – | base URL of the upstream mcpo tool server (e.g. `http://<stack-host>:8001/homeassistant`) |
| `API_KEY` | optional | empty | bearer key; also forwarded to the upstream server when set |
| `CACHE_TTL` | optional | `300` | spec cache in seconds (`0` disables caching) |
| `TOOLS_DENY` | optional | empty | comma-separated tool names to hide, e.g. `HassCancelAllTimers,HassStopMoving` |
| `TOOLS_ALLOW` | optional | empty | if set, only these tools stay exposed (overrides `TOOLS_DENY`) |
| `OVERRIDE_DESCRIPTIONS` | optional | `1` | apply the curated texts from `descriptions.py` |
| `DROP_SERVERS` | optional | `0` | drop upstream `servers[]` from the spec (test once before enabling) |

`UPSTREAM` has no default on purpose: an unset value returns a clear `503` instead of proxying to an
unexpected host. In the compose stack it is derived from `STACK_HOST_IP` in `.env`.

## Trimming the tool set

Start from the current spec and decide which tools the assistant really needs:

```bash
curl -s -H "Authorization: Bearer <key>" http://127.0.0.1:9099/openapi.json \
  | python -c "import json,sys; print(' '.join(json.load(sys.stdin)['paths']))"
```

Then list the ones you want gone, e.g. `TOOLS_DENY="HassCancelAllTimers,HassStopMoving,HassSetPosition"`.
Descriptions live in `descriptions.py`; unknown tools there are ignored, so the file is safe to
edit and extend.

## Deploy (mcpo host, port 9099)

```bash
git clone https://github.com/szsifko/mcpo-openapi-converter.git /opt/mcpo-openapi-converter && cd /opt/mcpo-openapi-converter
docker build -t mcpo-openapi-converter .
docker run -d --name mcpo-openapi-converter --restart unless-stopped \
  -p 9099:9099 \
  -e UPSTREAM=http://<stack-host>:8001/homeassistant \
  -e API_KEY="<your-secret-key>" \
  -e TOOLS_DENY="HassCancelAllTimers,HassStopMoving" \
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
