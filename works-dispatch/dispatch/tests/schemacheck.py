"""JSON Schema の小さな照合し。type・required・properties・additionalProperties（schema の形の物だけ）・items・enum だけを解く。

外のパッケージ（jsonschema）を入れないための、試験の中だけのツール。schema の側でこの 6 つ以外の鍵を使うなら、ここも足す。
"""

from __future__ import annotations

import json
import pathlib
import typing

if typing.TYPE_CHECKING:
    from typing import Any

Schema = dict[str, typing.Any]   # JSON Schema の 1 つの階層
TYPES: dict[str, type | tuple[type, ...]] = {"object": dict, "array": list, "string": str, "integer": int, "number": (int, float), "boolean": bool, "null": type(None)}


def _is(v: object, t: str | list[str]) -> bool:
    if isinstance(t, list):
        return any(_is(v, x) for x in t)
    if t in ("integer", "number") and isinstance(v, bool):
        return False
    return isinstance(v, TYPES[t])


def check(obj: Any, schema: Schema, where: str = "$") -> list[str]:
    t = schema.get("type")
    if t is not None and not _is(obj, t):
        return [f"{where}: 型が {t} で無い（{type(obj).__name__}）"]
    errs = []
    if "enum" in schema and obj not in schema["enum"]:
        errs.append(f"{where}: {obj!r} は {schema['enum']} のどれでも無い")
    if isinstance(obj, dict):
        errs += _check_fields(obj, schema, where)
    if isinstance(obj, list) and "items" in schema:
        for i, v in enumerate(obj):
            errs += check(v, schema["items"], f"{where}[{i}]")
    return errs


def _check_fields(obj: dict[str, Any], schema: Schema, where: str) -> list[str]:
    """object の鍵: 要る鍵が在るか・形を書いた鍵の値・ほかの鍵の値（additionalProperties が形のとき）。"""
    errs = [f"{where}: {k} が無い" for k in schema.get("required", []) if k not in obj]
    shapes = schema.get("properties", {})
    known = [k for k in shapes if k in obj]
    for k in known:
        errs += check(obj[k], shapes[k], f"{where}.{k}")
    extra = schema.get("additionalProperties")
    if isinstance(extra, dict):   # 鍵が名前などで決まっていない表（名 → 値）の値の形
        for k in [k for k in obj if k not in shapes]:
            errs += check(obj[k], extra, f"{where}.{k}")
    return errs


def schema(name: str) -> Schema:
    """works-dispatch/dispatch/schemas/<name>.schema.json を読む。"""
    p = pathlib.Path(__file__).resolve().parent.parent / "schemas" / f"{name}.schema.json"
    got: Schema = json.loads(p.read_text(encoding="utf-8"))
    return got
