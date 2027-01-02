#!/usr/bin/env python3
"""Report the heaviest parameter schemas in an OpenAPI spec, largest first.

Curation without a live spec is guesswork - this shows where the tokens actually sit,
so you can decide which parameter gets trimmed next.

Usage:
    python tools/analyze_spec.py http://127.0.0.1:9099/openapi.json \
        --header "Authorization: Bearer <key>" --top 25
    python tools/analyze_spec.py spec.json

The size is the serialized JSON length of each parameter schema, which is what ends up
in the model prompt. The token column is a rough estimate (chars / 4).
"""
import argparse
import json
import urllib.request


def load(source: str, headers: dict) -> dict:
    """Read a spec from an http(s) URL or a local file."""
    if source.startswith(("http://", "https://")):
        request = urllib.request.Request(source, headers=headers)
        with urllib.request.urlopen(request, timeout=15) as response:
            return json.load(response)
    with open(source, encoding="utf-8") as handle:
        return json.load(handle)


def sub_schemas(node, prefix=""):
    """Yield (dotted_name, schema_node) for every property below node."""
    if not isinstance(node, dict):
        return
    for name, child in (node.get("properties") or {}).items():
        dotted = f"{prefix}.{name}" if prefix else name
        yield dotted, child
        yield from sub_schemas(child, dotted)


def iter_params(spec: dict):
    """Yield (tool, dotted_param, schema) for every request parameter in the spec."""
    for path, item in (spec.get("paths") or {}).items():
        tool = path.strip("/").split("/")[0]
        if not isinstance(item, dict):
            continue
        for operation in item.values():
            if not isinstance(operation, dict):
                continue
            schema = (
                ((operation.get("requestBody") or {}).get("content") or {})
                .get("application/json", {})
                .get("schema")
            )
            for dotted, node in sub_schemas(schema or {}):
                yield tool, dotted, node


def summary(node) -> str:
    """Short label for a schema node: enum size, type, or the number of keys."""
    if isinstance(node, dict):
        values = node.get("enum")
        if isinstance(values, list):
            return f"enum({len(values)})"
        return str(node.get("type", "schema"))
    return type(node).__name__


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", help="spec URL or local file path")
    parser.add_argument("--top", type=int, default=25, help="rows to print (default 25)")
    parser.add_argument(
        "--header",
        action="append",
        default=[],
        help="extra request header, e.g. 'Authorization: Bearer <key>' (repeatable)",
    )
    args = parser.parse_args()

    headers = {}
    for raw in args.header:
        key, _, value = raw.partition(":")
        headers[key.strip()] = value.strip()

    spec = load(args.source, headers)
    rows = sorted(
        (
            (len(json.dumps(node)), tool, dotted, summary(node))
            for tool, dotted, node in iter_params(spec)
        ),
        reverse=True,
    )
    if not rows:
        print("no parameters found - is this the right spec?")
        return

    print(f"{'chars':>6}  {'~tok':>5}  parameter")
    for size, tool, dotted, label in rows[: args.top]:
        print(f"{size:>6}  {size // 4:>5}  {tool}.{dotted}  {label}")

    total = sum(row[0] for row in rows)
    print(
        f"\ntotal param schema: {total} chars (~{total // 4} tokens) "
        f"across {len(rows)} params in {len(spec.get('paths', {}))} tools"
    )
    enums = [row for row in rows if row[3].startswith("enum(")]
    if enums:
        biggest = enums[0]
        print(f"biggest enum: {biggest[1]}.{biggest[2]} {biggest[3]}")


if __name__ == "__main__":
    main()
