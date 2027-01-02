#!/usr/bin/env python3
"""Report the heaviest blocks in an OpenAPI spec, largest first.

Curation without a live spec is guesswork - this shows where the tokens actually sit,
so you can decide which parameter gets trimmed next. Local $ref chains are followed,
otherwise every parameter of a mcpo spec would be hidden behind
"#/components/schemas/<Tool>_form_model". Enums are reported where they really live:
for list parameters that is inside "items", not on the parameter itself.

Usage:
    python tools/analyze_spec.py http://127.0.0.1:9099/openapi.json \
        --header "Authorization: Bearer <key>" --top 25 --sections
    python tools/analyze_spec.py spec.json --enums

The size is the serialized JSON length of each block, which is what ends up in the
model prompt. The token column is a rough estimate (chars / 4).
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


def deref(node, spec: dict):
    """Follow local $ref chains and return the concrete node."""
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


def enum_values(node, spec: dict):
    """Return the enum list of a node, looking in items for list parameters."""
    node = deref(node, spec)
    if not isinstance(node, dict):
        return None
    if isinstance(node.get("enum"), list):
        return node["enum"]
    items = node.get("items")
    if isinstance(items, dict) and isinstance(items.get("enum"), list):
        return items["enum"]
    return None


def sub_schemas(node, spec: dict, prefix=""):
    """Yield (dotted_name, schema_node) for every property below node."""
    node = deref(node, spec)
    if not isinstance(node, dict):
        return
    for name, child in (node.get("properties") or {}).items():
        dotted = f"{prefix}.{name}" if prefix else name
        yield dotted, child
        yield from sub_schemas(child, spec, dotted)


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
            for dotted, node in sub_schemas(schema or {}, spec):
                yield tool, dotted, node


def summary(node, spec: dict) -> str:
    """Short label for a schema node: enum size, type, or the resolution result."""
    values = enum_values(node, spec)
    if values is not None:
        resolved = deref(node, spec)
        where = "enum" if isinstance(resolved.get("enum"), list) else "array-enum"
        return f"{where}({len(values)})"
    resolved = deref(node, spec)
    if isinstance(resolved, dict):
        return str(resolved.get("type", "schema"))
    return type(resolved).__name__


def section_sizes(spec: dict):
    """Yield (label, char_count) for the coarse sections of the spec."""
    for path, item in (spec.get("paths") or {}).items():
        yield f"paths{path}", len(json.dumps(item))
    components = spec.get("components") or {}
    for name, pool in components.items():
        yield f"components.{name}", len(json.dumps(pool))
    for key in ("info", "servers", "security", "tags"):
        if key in spec:
            yield key, len(json.dumps(spec[key]))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", help="spec URL or local file path")
    parser.add_argument("--top", type=int, default=25, help="rows to print (default 25)")
    parser.add_argument(
        "--sections",
        action="store_true",
        help="also rank whole operations and components instead of parameters only",
    )
    parser.add_argument(
        "--enums",
        action="store_true",
        help="list every enum with its values instead of the size ranking",
    )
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
    found = [(tool, dotted, enum_values(node, spec)) for tool, dotted, node in iter_params(spec)]

    if args.enums:
        for tool, dotted, values in sorted(found, key=lambda row: -(len(row[2]) if row[2] else 0)):
            if values:
                print(f"{len(values):>3}  {tool}.{dotted}: {', '.join(map(str, values))}")
        return

    rows = sorted(
        (
            (len(json.dumps(node)), tool, dotted, summary(node, spec))
            for (tool, dotted, _), (_, _, node) in zip(found, iter_params(spec))
        ),
        reverse=True,
    )
    if rows:
        print(f"{'chars':>6}  {'~tok':>5}  parameter")
        for size, tool, dotted, label in rows[: args.top]:
            print(f"{size:>6}  {size // 4:>5}  {tool}.{dotted}  {label}")
        total = sum(row[0] for row in rows)
        print(
            f"\nparams: {total} chars (~{total // 4} tokens) "
            f"across {len(rows)} params in {len(spec.get('paths', {}))} tools"
        )
        enums = [row for row in rows if "enum(" in row[3]]
        if enums:
            biggest = enums[0]
            print(f"biggest enum: {biggest[1]}.{biggest[2]} {biggest[3]}")
    else:
        print("no parameters found - is this the right spec?")

    if args.sections:
        print(f"\n{'chars':>6}  {'~tok':>5}  section")
        for label, size in sorted(section_sizes(spec), key=lambda row: -row[1])[: args.top]:
            print(f"{size:>6}  {size // 4:>5}  {label}")

    print(f"\nwhole spec: {len(json.dumps(spec))} chars (~{len(json.dumps(spec)) // 4} tokens)")


if __name__ == "__main__":
    main()
