# mcpo-openapi-converter

Conversion and curation layer between **mcpo** (which serves MCP tools as an OpenAPI **3.1.0**
schema) and **Open WebUI**, which can only parse OpenAPI **3.0.x**. Without it, a connector
shows up in the UI but loads **zero functions** into the model.

One image serves any mcpo upstream — only `UPSTREAM` changes.

## What it does

`GET /openapi.json` fetches the upstream schema, converts it and caches the result for
`CACHE_TTL` seconds:

- `3.1 → 3.0.3`: `$defs` → `components/definitions`, `examples[]` → `example`,
  `type: ["x", "null"]` → `type` + `nullable: true`
- local `$ref` chains are followed before anything else is rewritten — mcpo hides every tool
  form behind `#/components/schemas/<Tool>_form_model`, so a walker that only looks for
  `properties` misses all parameters
- tools can be hidden (`TOOLS_ALLOW` / `TOOLS_DENY`)
- operations are slimmed: `summary` and `security` dropped, `responses` reduced to
  `{"200": {"description": "OK"}}`
- `title` fields are stripped (Pydantic cosmetics; `info.title` is kept)
- tool and parameter descriptions come from `descriptions.py`, enum lists are trimmed to the
  curated subsets, curated parameters can be dropped
- component schemas nothing references any more are pruned

Every other request is proxied unchanged to the upstream server. Tools that are not exposed
are refused with `404`, so a model cannot call them from stale conversation memory.

An optional `API_KEY` guards every endpoint except `/` (`X-API-Key` or `Authorization: Bearer`).

## Environment

| Var | Required | Default | Meaning |
|---|---|---|---|
| `UPSTREAM` | yes | – | base URL of the upstream mcpo tool server, e.g. `http://<host>:8001/<server>` |
| `API_KEY` | optional | empty | bearer key; also forwarded to the upstream server when set |
| `CACHE_TTL` | optional | `300` | spec cache in seconds (`0` disables caching) |
| `TOOLS_DENY` | optional | empty | comma-separated tool names to hide |
| `TOOLS_ALLOW` | optional | empty | if set, only these tools stay exposed; overrides `TOOLS_DENY` |
| `OVERRIDE_DESCRIPTIONS` | optional | `1` | apply the curated texts from `descriptions.py` |
| `SLIM_OPERATIONS` | optional | `1` | drop `summary`/`security`, reduce `responses` to a stub |
| `STRIP_TITLES` | optional | `1` | remove `title` fields from the schemas |
| `DROP_PARAMS` | optional | empty | comma-separated parameter names removed from every tool |
| `ENUM_MAX` | optional | `0` | inline enums with more than this many values; `0` keeps them |
| `DROP_SERVERS` | optional | `0` | drop upstream `servers[]` |

`UPSTREAM` has no default on purpose: an unset value returns a clear `503` instead of proxying
to an unexpected host.

## Curation

Descriptions, enum subsets and dropped parameters live in `descriptions.py`. Unknown tools,
parameters and enum values are ignored, so the file is safe to edit and extend.

`tools/analyze_spec.py` ranks what actually occupies the prompt:

```bash
python tools/analyze_spec.py http://127.0.0.1:9099/openapi.json \
  --header "Authorization: Bearer <key>" --top 25 --sections

python tools/analyze_spec.py /tmp/spec.json --enums   # every enum with its values
```

On an uncurated upstream the tool list is usually the biggest win; on a small one it is the
description and enum volume.

## Run

```bash
docker build -t mcpo-openapi-converter .
docker run -d --name mcpo-openapi-converter --restart unless-stopped \
  -p 9099:9099 \
  -e UPSTREAM=http://<host>:8001/<server> \
  -e API_KEY="<key>" \
  mcpo-openapi-converter
```

For another upstream, run a second instance with its own port and `UPSTREAM`.

In a compose stack the build context has to point at this repository's directory.

## Verify

```bash
curl -s http://127.0.0.1:9099/                       # health, no key needed
curl -s -H "Authorization: Bearer <key>" \
  http://127.0.0.1:9099/openapi.json | head -c 40    # expect {"openapi": "3.0.3"...
```

The health response lists the active switches and counters (`tools_filtered`,
`slim_operations`, `strip_titles`, `spec_bytes`, `enum_stats`) — the quickest way to confirm
which code is actually running.

Point the Open WebUI connector at this service (or keep mcpo as base and point only the spec
field here), with authentication set to **Bearer** using the same key. Keep the port LAN-only.
