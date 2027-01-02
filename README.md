# mcpo-openapi-converter

Small conversion and curation layer between **mcpo** (which serves its Home Assistant MCP tools
as an OpenAPI **3.1.0** schema) and **Open WebUI**, which can only parse OpenAPI **3.0.x**.
Without this service the Smart Home connector shows up in the UI but loads **zero functions**
into the model.

Beyond the downgrade it trims the exposed tool set, slims the operations, trims enum lists and
shortens tool/parameter descriptions, which cuts the prompt footprint of every request.

## How it works

- `GET /openapi.json` – fetches the live schema from the upstream mcpo server and downgrades it
  on the fly, then caches the result (default 5 min, `CACHE_TTL`):
  - `3.1 -> 3.0.3`: `$defs` → `components/definitions`, `examples[]` → `example`,
    `type: [..., "null"]` → `type` + `nullable: true`
  - `$ref` values are rewritten recursively (not by string replacement)
  - local `$ref` chains are followed before any rewriting – mcpo hides every tool form behind
    `#/components/schemas/<Tool>_form_model`, so a walker that only looks for `properties`
    silently misses all parameters
  - tools blocked via `DEFAULT_TOOLS_DENY`, `TOOLS_ALLOW` or `TOOLS_DENY` are removed from the spec
  - operations are slimmed: `summary` and `security` are dropped, `responses` is reduced to
    `{"200": {"description": "OK"}}` (valid 3.0, and the model never reads it)
  - tool and parameter descriptions are replaced with the curated texts from `descriptions.py`
  - enum lists are trimmed to the curated subsets from `descriptions.py`; with `ENUM_MAX` set,
    oversized uncurated enums are moved into the parameter description instead
  - component schemas that nothing references any more are pruned (after tool filtering and
    slimming, so e.g. `HTTPValidationError` disappears)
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
| `TOOLS_DENY` | optional | see note | comma-separated tool names to hide, *in addition to* the built-in defaults |
| `TOOLS_ALLOW` | optional | empty | if set, only these tools stay exposed; overrides every deny list |
| `OVERRIDE_DESCRIPTIONS` | optional | `1` | apply the curated texts from `descriptions.py` |
| `SLIM_OPERATIONS` | optional | `1` | drop `summary`/`security`, reduce `responses` to a stub |
| `ENUM_MAX` | optional | `0` | inline enums with more than this many values; `0` keeps them (only curated lists are trimmed) |
| `DROP_SERVERS` | optional | `0` | drop upstream `servers[]` from the spec (test once before enabling) |

Built-in denied tools (no config needed): `HassCancelAllTimers`, `HassStopMoving`,
`HassVacuumReturnToBase`. Set `TOOLS_ALLOW` to bring any of them back.

`UPSTREAM` has no default on purpose: an unset value returns a clear `503` instead of proxying to an
unexpected host. In the compose stack it is derived from `STACK_HOST_IP` in `.env`.

## Trimming the tool set

The health endpoint reports what is active, including `spec_bytes` and `enum_stats`:

```bash
curl -s http://127.0.0.1:9099/
```

To see which tools are still exposed:

```bash
curl -s -H "Authorization: Bearer <key>" http://127.0.0.1:9099/openapi.json \
  | python -c "import json,sys; print(' '.join(json.load(sys.stdin)['paths']))"
```

Descriptions and enum subsets live in `descriptions.py`; unknown tools, parameters and enum values
are ignored, so the file is safe to edit and extend.

## Finding the token hotspots

```bash
python tools/analyze_spec.py http://127.0.0.1:9099/openapi.json \
  --header "Authorization: Bearer <key>" --top 25 --sections
```

Prints every parameter sorted by serialized size, plus the per-operation and per-component sizes
(the parts that end up in the model prompt), with a rough token estimate. Use it to decide which
block gets curated next.

## Deploy (mcpo host, port 9099)

In the compose stack the service is part of `mcpo-stack`; a rebuild is:

```bash
cd /opt/mcpo-openapi-converter && git pull
cd /opt/mcpo && docker compose up -d --build openapi-converter
```

Standalone:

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
