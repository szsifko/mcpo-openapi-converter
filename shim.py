"""OpenAPI 3.1 -> 3.0.3 converter and tool-curating proxy for the Home Assistant MCP schema.

Serves a converted OpenAPI 3.0.3 spec at /openapi.json (Open WebUI cannot parse 3.1.x),
trims the exposed tool set (TOOLS_ALLOW / TOOLS_DENY plus the built-in defaults), slims
the operations, drops curated parameters, strips cosmetic titles, trims enum lists and
rewrites tool and parameter descriptions from descriptions.py, then forwards all other
requests to the upstream mcpo server unchanged.

Two mcpo-specific details drive the rewriting:
  * every tool form hides behind "#/components/schemas/<Tool>_form_model", so local $ref
    chains are followed before touching anything;
  * list parameters (device_class, domain) carry their enum inside "items", not on the
    parameter itself.

An optional API key (API_KEY env var) guards every endpoint except "/"; when set, the
same key is also presented to the upstream server so chained setups keep working.

The upstream base URL comes from the environment only - no default with a real
address is baked in, so a misconfigured deployment fails loudly instead of
proxying somewhere unexpected.
"""
import json
import os
import secrets
import time
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

from descriptions import TOOL_OVERLAY

UPSTREAM = os.environ.get("UPSTREAM", "").rstrip("/")
CACHE_TTL = int(os.environ.get("CACHE_TTL", "300"))  # seconds; 0 = never cache
API_KEY = os.environ.get("API_KEY", "")
OVERRIDE_DESCRIPTIONS = os.environ.get("OVERRIDE_DESCRIPTIONS", "1") == "1"
STRIP_TITLES = os.environ.get("STRIP_TITLES", "1") == "1"
DROP_SERVERS = os.environ.get("DROP_SERVERS", "0") == "1"
SLIM_OPERATIONS = os.environ.get("SLIM_OPERATIONS", "1") == "1"
ENUM_MAX = int(os.environ.get("ENUM_MAX", "0"))  # 0 = only curated lists are trimmed

# Tools this household has no use for. Kept out of the spec and refused by the proxy
# by default; TOOLS_ALLOW overrides this list, TOOLS_DENY only adds to it.
DEFAULT_TOOLS_DENY = {
    "HassCancelAllTimers",
    "HassStopMoving",
    "HassVacuumReturnToBase",
}

TOOLS_ALLOW = {t.strip() for t in os.environ.get("TOOLS_ALLOW", "").split(",") if t.strip()}
TOOLS_DENY = DEFAULT_TOOLS_DENY | {
    t.strip() for t in os.environ.get("TOOLS_DENY", "").split(",") if t.strip()
}
DROP_PARAMS = {p.strip() for p in os.environ.get("DROP_PARAMS", "").split(",") if p.strip()}


@asynccontextmanager
async def lifespan(app: FastAPI):
    # One shared client keeps the upstream connection pool alive between tool calls.
    app.state.client = httpx.AsyncClient(timeout=120)
    try:
        yield
    finally:
        await app.state.client.aclose()


# openapi_url=None disables FastAPI's built-in 3.1.x schema route so our own
# /openapi.json handler (static conversion of the upstream spec) wins.
app = FastAPI(
    title="mcpo-openapi-converter (3.1.0 -> 3.0.3)",
    openapi_url=None,
    lifespan=lifespan,
)

_cache = {"ts": 0.0, "spec": None, "stats": {}}


def _tool_name(path: str) -> str:
    """Return the first path segment, i.e. the tool name of a spec or request path."""
    return path.strip("/").split("/")[0]


def _is_denied(path: str) -> bool:
    """Return True when the tool behind this path must not be exposed."""
    tool = _tool_name(path)
    if TOOLS_ALLOW:
        return tool not in TOOLS_ALLOW
    return tool in TOOLS_DENY


def _deref(node, spec: dict):
    """Follow local $ref chains and return the concrete schema node."""
    seen = set()
    while isinstance(node, dict):
        ref = node.get("$ref")
        if not isinstance(ref, str) or not ref.startswith("#/") or ref in seen:
            break
        seen.add(ref)
        target = spec
        for part in ref[2:].split("/"):
            target = target.get(part) if isinstance(target, dict) else None
            if target is None:
                break
        if not isinstance(target, dict):
            break
        node = target
    return node


def _filter_tools(spec: dict) -> None:
    """Remove blocked tools from the exposed spec."""
    paths = spec.get("paths", {})
    for path in [p for p in paths if _is_denied(p)]:
        del paths[path]


def _normalize_types(node) -> None:
    """Rewrite 3.1 constructs Open WebUI cannot parse: type:["x","null"] and examples[]."""
    if isinstance(node, dict):
        types = node.get("type")
        if isinstance(types, list):
            non_null = [t for t in types if t != "null"]
            if "null" in types:
                node["nullable"] = True  # keep nullability instead of dropping it
            if len(non_null) == 1:
                node["type"] = non_null[0]
            elif non_null:
                node["type"] = non_null
            else:
                node.pop("type", None)
        if isinstance(node.get("examples"), list) and node["examples"]:
            node.setdefault("example", node["examples"][0])
            del node["examples"]
        for value in list(node.values()):
            _normalize_types(value)
    elif isinstance(node, list):
        for item in node:
            _normalize_types(item)


def _rewrite_refs(node) -> None:
    """Rewrite 3.1 $defs references, without touching text that merely mentions them."""
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/$defs/"):
            node["$ref"] = "#/components/definitions/" + ref[len("#/$defs/"):]
        for value in node.values():
            _rewrite_refs(value)
    elif isinstance(node, list):
        for item in node:
            _rewrite_refs(item)


def _slim_operations(spec: dict) -> None:
    """Drop operation noise the model never needs; the spec stays valid 3.0."""
    if not SLIM_OPERATIONS:
        return
    for item in (spec.get("paths") or {}).values():
        if not isinstance(item, dict):
            continue
        for operation in item.values():
            if not isinstance(operation, dict):
                continue
            operation.pop("summary", None)
            operation.pop("security", None)  # auth is configured on the connector
            if "responses" in operation:
                operation["responses"] = {"200": {"description": "OK"}}


def _strip_titles(node) -> None:
    """Drop JSON-Schema title fields: Pydantic cosmetics the model never reads."""
    if isinstance(node, dict):
        node.pop("title", None)
        for value in list(node.values()):
            _strip_titles(value)
    elif isinstance(node, list):
        for item in node:
            _strip_titles(item)


def _relabel_params(node, params: dict, spec: dict) -> None:
    """Set descriptions on every named property found below this node."""
    node = _deref(node, spec)
    if isinstance(node, dict):
        properties = node.get("properties")
        if isinstance(properties, dict):
            for key, text in params.items():
                prop = properties.get(key)
                if isinstance(prop, dict):
                    prop["description"] = text
        for value in list(node.values()):
            _relabel_params(value, params, spec)
    elif isinstance(node, list):
        for item in node:
            _relabel_params(item, params, spec)


def _apply_overlay(spec: dict) -> None:
    """Replace tool and parameter descriptions with the curated short versions."""
    if not OVERRIDE_DESCRIPTIONS:
        return
    for path, item in spec.get("paths", {}).items():
        overlay = TOOL_OVERLAY.get(_tool_name(path))
        if not isinstance(overlay, dict) or not isinstance(item, dict):
            continue
        for operation in item.values():
            if not isinstance(operation, dict):
                continue
            if overlay.get("description"):
                operation["description"] = overlay["description"]
            params = overlay.get("params")
            if isinstance(params, dict):
                _relabel_params(operation, params, spec)


def _enum_holder(prop) -> dict | None:
    """Return the node that actually carries the enum: the property or its items."""
    if not isinstance(prop, dict):
        return None
    if isinstance(prop.get("enum"), list):
        return prop
    items = prop.get("items")
    if isinstance(items, dict) and isinstance(items.get("enum"), list):
        return items
    return None


def _inline_enum(prop: dict, holder: dict) -> None:
    """Move an oversized enum into the parameter description and drop the list."""
    values = ", ".join(str(v) for v in holder.pop("enum"))
    note = f"One of: {values}."
    existing = prop.get("description")
    prop["description"] = f"{existing} {note}".strip() if existing else note


def _trim_enums_in(node, curated: dict, counters: dict, spec: dict) -> None:
    """Trim enum lists: curated subsets win, oversized leftovers are inlined."""
    node = _deref(node, spec)
    if isinstance(node, dict):
        properties = node.get("properties")
        if isinstance(properties, dict):
            for name, prop in properties.items():
                holder = _enum_holder(prop)
                if holder is None:
                    continue
                values = holder["enum"]
                keep = curated.get(name)
                if keep:
                    trimmed = [v for v in values if v in keep]
                    if trimmed and len(trimmed) < len(values):
                        holder["enum"] = trimmed
                        counters["enums_trimmed"] = counters.get("enums_trimmed", 0) + (
                            len(values) - len(trimmed)
                        )
                elif ENUM_MAX and len(values) > ENUM_MAX:
                    _inline_enum(prop, holder)
                    counters["enums_inlined"] = counters.get("enums_inlined", 0) + 1
        for value in list(node.values()):
            _trim_enums_in(value, curated, counters, spec)
    elif isinstance(node, list):
        for item in node:
            _trim_enums_in(item, curated, counters, spec)


def _apply_enums(spec: dict) -> dict:
    """Apply curated enum subsets to every operation, return change counters."""
    counters: dict = {}
    for path, item in spec.get("paths", {}).items():
        overlay = TOOL_OVERLAY.get(_tool_name(path)) or {}
        curated = overlay.get("enums") or {}
        if not isinstance(item, dict):
            continue
        for operation in item.values():
            if isinstance(operation, dict):
                _trim_enums_in(operation, curated, counters, spec)
    return counters


def _drop_named_params(node, names: set, counters: dict, spec: dict) -> None:
    """Remove named parameters and their entries in 'required' from a form schema."""
    node = _deref(node, spec)
    if isinstance(node, dict):
        properties = node.get("properties")
        if isinstance(properties, dict):
            for name in list(properties):
                if name in names:
                    del properties[name]
                    counters["params_dropped"] = counters.get("params_dropped", 0) + 1
            required = node.get("required")
            if isinstance(required, list):
                node["required"] = [r for r in required if r not in names]
        for value in list(node.values()):
            _drop_named_params(value, names, counters, spec)
    elif isinstance(node, list):
        for item in node:
            _drop_named_params(item, names, counters, spec)


def _apply_param_drops(spec: dict) -> dict:
    """Drop parameters curated away per tool, plus the global DROP_PARAMS set."""
    counters: dict = {}
    for path, item in spec.get("paths", {}).items():
        overlay = TOOL_OVERLAY.get(_tool_name(path)) or {}
        names = set(overlay.get("drop_params") or ()) | DROP_PARAMS
        if not names or not isinstance(item, dict):
            continue
        for operation in item.values():
            if isinstance(operation, dict):
                _drop_named_params(operation, names, counters, spec)
    return counters


def _prune_components(spec: dict) -> None:
    """Drop component schemas nothing references any more (after filtering/slimming)."""
    components = spec.get("components")
    if not isinstance(components, dict):
        return
    pools = {
        name: components[name]
        for name in ("schemas", "definitions")
        if isinstance(components.get(name), dict)
    }
    if not pools:
        return
    # Detach the pools first: otherwise every entry references itself and survives.
    for name in pools:
        components.pop(name)
    needed, queue = set(), [spec]
    while queue:
        node = queue.pop()
        if isinstance(node, dict):
            ref = node.get("$ref")
            if isinstance(ref, str) and ref.startswith("#/components/"):
                parts = ref[2:].split("/")
                if len(parts) == 3:
                    pool = pools.get(parts[1])
                    if isinstance(pool, dict) and parts[2] in pool:
                        key = (parts[1], parts[2])
                        if key not in needed:
                            needed.add(key)
                            queue.append(pool[parts[2]])
            queue.extend(node.values())
        elif isinstance(node, list):
            queue.extend(node)
    for pool_name, pool in pools.items():
        for entry in [e for e in pool if (pool_name, e) not in needed]:
            del pool[entry]
        components[pool_name] = pool


def downgrade_31_to_30(spec: dict) -> dict:
    """Convert an OpenAPI 3.1.x schema into a 3.0.3-compatible one for Open WebUI."""
    spec["openapi"] = "3.0.3"
    components = spec.setdefault("components", {})
    defs = components.pop("$defs", None)  # 3.1: $defs -> 3.0: components/definitions
    if defs is not None:
        components["definitions"] = defs
    if DROP_SERVERS:
        # Upstream servers[] would point the client at the mcpo host instead of this proxy.
        spec.pop("servers", None)

    _filter_tools(spec)
    _normalize_types(spec)
    _rewrite_refs(spec)
    _slim_operations(spec)
    _apply_overlay(spec)
    stats = _apply_enums(spec)
    stats.update(_apply_param_drops(spec))
    if STRIP_TITLES:
        # info.title stays: it names the spec in the UI.
        for key, value in spec.items():
            if key != "info":
                _strip_titles(value)
    _prune_components(spec)
    _cache["stats"] = stats
    return spec


def _presented_token(request: Request) -> str:
    """Extract the API token from X-API-Key or an Authorization: Bearer header."""
    hdr = request.headers.get("x-api-key", "")
    if hdr:
        return hdr.strip()
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return ""


@app.middleware("http")
async def api_key_guard(request: Request, call_next):
    # Require the configured API key on every endpoint except the health check.
    if API_KEY and request.url.path != "/":
        if not secrets.compare_digest(_presented_token(request), API_KEY):
            return Response(content="Unauthorized", status_code=401)
    return await call_next(request)


@app.get("/")
async def health():
    return {
        "ok": bool(UPSTREAM),
        "upstream": UPSTREAM or "UPSTREAM not configured",
        "cached": _cache["spec"] is not None,
        "tools_filtered": bool(TOOLS_ALLOW or TOOLS_DENY),
        "descriptions_overridden": OVERRIDE_DESCRIPTIONS,
        "slim_operations": SLIM_OPERATIONS,
        "strip_titles": STRIP_TITLES,
        "enum_max": ENUM_MAX,
        "spec_bytes": len(json.dumps(_cache["spec"])) if _cache["spec"] else 0,
        "enum_stats": _cache["stats"],
    }


@app.get("/openapi.json")
async def get_openapi():
    if not UPSTREAM:
        return JSONResponse({"error": "UPSTREAM not configured"}, status_code=503)
    now = time.time()
    if CACHE_TTL > 0 and _cache["spec"] and now - _cache["ts"] < CACHE_TTL:
        return JSONResponse(_cache["spec"])
    headers = {"Authorization": f"Bearer {API_KEY}"} if API_KEY else {}
    try:
        r = await app.state.client.get(
            f"{UPSTREAM}/openapi.json", headers=headers, timeout=15
        )
        r.raise_for_status()
        spec = downgrade_31_to_30(r.json())
    except (httpx.HTTPError, json.JSONDecodeError) as exc:
        # Do not leak upstream details, but name the failure class.
        return JSONResponse(
            {"error": f"upstream spec unavailable: {type(exc).__name__}"},
            status_code=502,
        )
    _cache["ts"], _cache["spec"] = now, spec
    return JSONResponse(spec)


_STRIP_REQ = {"host", "content-length", "connection", "accept-encoding"}
_STRIP_RESP = {"content-encoding", "content-length", "transfer-encoding"}


@app.api_route("/{path:path}", methods=["POST", "GET", "PUT", "PATCH", "DELETE"])
async def proxy(path: str, request: Request):
    if not UPSTREAM:
        return JSONResponse({"error": "UPSTREAM not configured"}, status_code=503)
    if _is_denied(path):
        # The tool is not in the exposed spec; refuse calls that still arrive from memory.
        return JSONResponse(
            {"error": f"tool '{_tool_name(path)}' is not exposed"}, status_code=404
        )
    headers = {k: v for k, v in request.headers.items() if k.lower() not in _STRIP_REQ}
    try:
        r = await app.state.client.request(
            request.method,
            f"{UPSTREAM}/{path}",
            headers=headers,
            content=await request.body(),
            params=dict(request.query_params),
        )
    except httpx.HTTPError as exc:
        return JSONResponse(
            {"error": f"upstream request failed: {type(exc).__name__}"}, status_code=502
        )
    resp_headers = {k: v for k, v in r.headers.items() if k.lower() not in _STRIP_RESP}
    return Response(content=r.content, status_code=r.status_code, headers=resp_headers)
