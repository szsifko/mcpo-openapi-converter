"""OpenAPI 3.1 -> 3.0.3 converter and proxy for the Home Assistant MCP schema.

Serves a converted OpenAPI 3.0.3 spec at /openapi.json (Open WebUI cannot parse 3.1.x)
and forwards all other requests to the upstream mcpo server unchanged.
An optional API key (API_KEY env var) guards every endpoint except "/"; when set, the
same key is also presented to the upstream server so chained setups keep working.

The upstream base URL comes from the environment only - no default with a real
address is baked in, so a misconfigured deployment fails loudly instead of
proxying somewhere unexpected.
"""
import json
import os
import time

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

UPSTREAM = os.environ.get("UPSTREAM", "").rstrip("/")
CACHE_TTL = int(os.environ.get("CACHE_TTL", "300"))  # seconds; 0 = never cache
API_KEY = os.environ.get("API_KEY", "")

# openapi_url=None disables FastAPI's built-in 3.1.x schema route so our own
# /openapi.json handler (static conversion of the upstream spec) wins.
app = FastAPI(title="mcpo-openapi-converter (3.1.0 -> 3.0.3)", openapi_url=None)

_cache = {"ts": 0.0, "spec": None}


def downgrade_31_to_30(spec: dict) -> dict:
    """Convert an OpenAPI 3.1.x schema into a 3.0.3-compatible one for Open WebUI."""
    spec["openapi"] = "3.0.3"

    comps = spec.setdefault("components", {})
    defs = comps.pop("$defs", None)  # 3.1: $defs -> 3.0: components/definitions
    if defs is not None:
        comps["definitions"] = defs

    def fix(node):
        if isinstance(node, dict):
            if isinstance(node.get("examples"), list) and node["examples"]:
                node.setdefault("example", node["examples"][0])  # 3.1 examples[] -> 3.0 example
                del node["examples"]
            t = node.get("type")
            if isinstance(t, list):  # flatten type:["string","null"]
                t2 = [x for x in t if x != "null"]
                if len(t2) == 1:
                    node["type"] = t2[0]
                elif t2:
                    node["type"] = t2
            for v in list(node.values()):
                fix(v)
        elif isinstance(node, list):
            for i in node:
                fix(i)

    fix(spec)
    text = json.dumps(spec).replace("#/$defs/", "#/components/definitions/")
    return json.loads(text)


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
        if _presented_token(request) != API_KEY:
            return Response(content="Unauthorized", status_code=401)
    return await call_next(request)


@app.get("/")
async def health():
    return {
        "ok": bool(UPSTREAM),
        "upstream": UPSTREAM or "UPSTREAM not configured",
        "cached": _cache["spec"] is not None,
    }


@app.get("/openapi.json")
async def get_openapi():
    if not UPSTREAM:
        return JSONResponse({"error": "UPSTREAM not configured"}, status_code=503)
    now = time.time()
    if CACHE_TTL > 0 and _cache["spec"] and now - _cache["ts"] < CACHE_TTL:
        return JSONResponse(_cache["spec"])
    headers = {"Authorization": f"Bearer {API_KEY}"} if API_KEY else {}
    async with httpx.AsyncClient(timeout=15) as client:
        r = await client.get(f"{UPSTREAM}/openapi.json", headers=headers)
        r.raise_for_status()
        spec = downgrade_31_to_30(r.json())
    _cache["ts"], _cache["spec"] = now, spec
    return JSONResponse(spec)


_STRIP_REQ = {"host", "content-length", "connection", "keep-alive",
              "transfer-encoding", "upgrade", "te", "trailer", "accept-encoding"}
_STRIP_RESP = {"content-encoding", "content-length", "transfer-encoding"}


@app.api_route("/{path:path}", methods=["POST", "GET", "PUT", "PATCH", "DELETE"])
async def proxy(path: str, request: Request):
    if not UPSTREAM:
        return JSONResponse({"error": "UPSTREAM not configured"}, status_code=503)
    headers = {k: v for k, v in request.headers.items() if k.lower() not in _STRIP_REQ}
    async with httpx.AsyncClient(timeout=120) as client:
        r = await client.request(
            request.method,
            f"{UPSTREAM}/{path}",
            headers=headers,
            content=await request.body(),
            params=dict(request.query_params),
        )
    resp_headers = {k: v for k, v in r.headers.items() if k.lower() not in _STRIP_RESP}
    return Response(content=r.content, status_code=r.status_code, headers=resp_headers)
