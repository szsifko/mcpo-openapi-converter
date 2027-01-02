# mcpo-openapi-converter

Small conversion and curation layer between **mcpo** (which serves its Home Assistant MCP tools
as an OpenAPI **3.1.0** schema) and **Open WebUI**, which can only parse OpenAPI **3.0.x**.
Without this service the Smart Home connector shows up in the UI but loads **zero functions**
into the model.

Beyond the downgrade it trims the exposed tool set, slims the operations, drops curated
parameters, trims enum lists and shortens tool/parameter descriptions, which cuts the prompt
footprint of every request.

The same image serves any mcpo upstream - only `UPSTREAM` changes. `descriptions.py` is
tool-specific: unknown tools are ignored, so an instance for another upstream (e.g. a large
GitHub MCP server) works unchanged and still gets the generic savings.

## What it saves (measured on a real deployment)

| upstream | raw spec | converted | saved | tools |
|---|---|---|---|---|
| homeassistant | 11776 B | 5380 B | **−54 %** | 11 → 8 |
| github | 86438 B | 64323 B | −26 % | 48 |
| google-workspace | 33078 B | 25967 B | −21 % | 7 |

All of it lossless: no tool, parameter or enum value disappears (except the ones you
curate away yourself). Be realistic about the impact though - it is exact in tokens, small
in money and latency. With prompt caching active, the tool block is cached after the first
request, so the win shows up on cache misses, fresh conversations and model switches.

## How it works

- `GET /openapi.json` – fetches the live schema from the upstream mcpo server and converts it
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
  - `title` fields are stripped (Pydantic cosmetics; `info.title` is kept)
  - parameters listed in `drop_params` (per tool) or `DROP_PARAMS` (global) are removed, including
    their `required` entries
  - tool and parameter descriptions are replaced with the curated texts from `descriptions.py`
  - enum lists are trimmed to the curated subsets from `descriptions.py`; with `ENUM_MAX` set,
    oversized uncurated enums are moved into the parameter description instead. Note that for
    list parameters the enum lives in `items`, not on the parameter itself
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
| `STRIP_TITLES` | optional | `1` | remove `title` fields from the schemas |
| `DROP_PARAMS` | optional | empty | comma-separated parameter names removed from every tool |
| `ENUM_MAX` | optional | `0` | inline enums with more than this many values; `0` keeps them (only curated lists are trimmed) |
| `DROP_SERVERS` | optional | `0` | drop upstream `servers[]` from the spec (unnecessary for mcpo: it emits a relative URL) |

The built-in denied tools are Home Assistant specific (`HassCancelAllTimers`, `HassStopMoving`,
`HassVacuumReturnToBase`); on any other upstream those names match nothing and every tool stays.
Set `TOOLS_ALLOW` to bring them back on HA.

`UPSTREAM` has no default on purpose: an unset value returns a clear `503` instead of proxying to an
unexpected host.

### The silent UPSTREAM trap

In a compose stack `UPSTREAM` is usually derived from a host variable. If that variable is missing
from `.env`, compose only *warns* and substitutes an empty string - the container starts happily
with `UPSTREAM=http://:8001/...` and returns `503` on every spec request. Worse, an already running
container keeps its old value, so the misconfiguration stays invisible until the next rebuild.

Check before you build:

```bash
cd /path/to/stack && docker compose config --quiet && echo OK
```

If you only have a working container and lost the variable, read it back from there:

```bash
docker inspect <converter-container> --format '{{range .Config.Env}}{{println .}}{{end}}' \
  | grep '^UPSTREAM='
```

## Trimming the tool set

The health endpoint reports what is active, including `spec_bytes`, `enum_stats` and
`params_dropped`:

```bash
curl -s http://127.0.0.1:9099/
```

To see which tools are still exposed:

```bash
curl -s -H "Authorization: Bearer <key>" http://127.0.0.1:9099/openapi.json \
  | python -c "import json,sys; print(' '.join(json.load(sys.stdin)['paths']))"
```

Descriptions, enum subsets and dropped parameters live in `descriptions.py`; unknown tools,
parameters and enum values are ignored, so the file is safe to edit and extend.

## Running a second instance for another upstream

Same image, different `UPSTREAM` and port:

```yaml
  openapi-converter-github:
    build:
      context: ../mcpo-openapi-converter
    image: mcpo-openapi-converter
    container_name: mcpo-openapi-converter-github
    restart: unless-stopped
    ports:
      - "9101:9099"
    environment:
      - UPSTREAM=http://${STACK_HOST_IP}:8003/github
      - API_KEY=${MCPO_API_KEY}
      - ENUM_MAX=4
      # - TOOLS_ALLOW=Tool1,Tool2,Tool3   # see 'Finding the token hotspots'
```

Append it with a heredoc instead of hand-editing, then validate:

```bash
cp docker-compose.yml docker-compose.yml.bak
cat >> docker-compose.yml <<'YAML'
  ...
YAML
docker compose config --quiet && echo "YAML OK" || cp docker-compose.yml.bak docker-compose.yml
```

The quotes around `YAML` matter: without them the shell expands `${STACK_HOST_IP}` before it
reaches the file.

## Finding the token hotspots

```bash
python tools/analyze_spec.py http://127.0.0.1:9099/openapi.json \
  --header "Authorization: Bearer <key>" --top 25 --sections

# every enum with its values, biggest first
python tools/analyze_spec.py /tmp/spec.json --enums
```

Prints every parameter sorted by serialized size, plus the per-operation and per-component sizes
(the parts that end up in the model prompt), with a rough token estimate. On an uncurated upstream
the tool list itself is usually the biggest win - on a 48-tool GitHub server, dropping tools beats
any description tweak.

## Deploy

In a compose stack the service is part of `mcpo-stack`; a rebuild is:

```bash
cd /opt/mcpo-openapi-converter && git pull
cd /opt/mcpo && docker compose up -d --build openapi-converter
```

Name the specific service when several converter instances share the stack - otherwise compose
may recreate the others too. `docker build` from the stack directory does **not** work (there is no
Dockerfile there); it has to go through compose or through the service's own directory.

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

The health output is the proof that the new code is live: if `tools_filtered`, `strip_titles`,
`spec_bytes` or `enum_stats` are missing, an old container is still running.

In Open WebUI the connector then uses this service as its base URL (or keeps mcpo as base
and points only the spec field here), with authentication set to **Bearer** using the same key.

Keep the port LAN-only.
