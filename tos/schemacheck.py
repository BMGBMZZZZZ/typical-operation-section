"""JSON Schema 校验（allocation.v1 读入用）：错误带字段位置与中文报错。

- 装了 jsonschema（≥ 4.18）时用它（Draft 2020-12）；没装时用本模块的最小实现 `_mini_errors`，
  只支持 schema 用到的关键字子集（与 tools/allocation-editor.html 内嵌的 JS 实现相同）：
  $ref（仅 #/$defs/…）、type、const、enum、required、properties、patternProperties、
  additionalProperties、items、minItems、uniqueItems、minimum、maximum、exclusiveMinimum、
  exclusiveMaximum、minLength、pattern、anyOf、not、if / then / else。
  两种实现对 tests/data/allocation_cases/ 全部用例给出相同的错误位置集合（tests/test_alloc_schema.py）。
- 报错文字取 schema 节点上的 `x-errors`（校验器忽略的注解）：键为关键字，`*` 为兜底；
  占位符 {loc}（字段位置）、{key}（缺失 / 多余的键）、{value}（实例的紧凑 JSON）。
- 字段位置 loc：点号连接的路径，截到第一个数组下标之前（`types.PV.weights`，不是 `types.PV.weights.1`）；
  required / additionalProperties 的位置含缺失或多余的键（`types.WT`、`types.PV.share`）。
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

SCHEMA_DIR = Path(__file__).parent / "schemas"


@dataclass(frozen=True)
class SchemaIssue:
    loc: str
    keyword: str
    message: str


@lru_cache(maxsize=None)
def load_schema(name: str) -> dict:
    return json.loads((SCHEMA_DIR / name).read_text(encoding="utf-8"))


def _compact(v) -> str:
    try:
        return json.dumps(v, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        return repr(v)


def _loc(path) -> str:
    out = []
    for p in path:
        if isinstance(p, int):
            break
        out.append(str(p))
    return ".".join(out)


def _issue(path, keyword: str, node: dict, inst, key: str | None = None) -> SchemaIssue:
    loc = _loc(list(path) + ([key] if key is not None else []))
    tmpl = (node.get("x-errors") or {}) if isinstance(node, dict) else {}
    msg = tmpl.get(keyword) or tmpl.get("*") or "{loc}：不符合 schema（" + keyword + "）"
    msg = msg.replace("{loc}", loc or "（顶层）").replace("{key}", key or "").replace("{value}", _compact(inst))
    return SchemaIssue(loc, keyword, msg)


# ------------------------------------------------------------------ jsonschema 实现
def _js_errors(doc, schema: dict) -> list[SchemaIssue]:
    import jsonschema

    v = jsonschema.Draft202012Validator(schema)
    out: list[SchemaIssue] = []
    for e in v.iter_errors(doc):
        node = e.schema if isinstance(e.schema, dict) else {}
        kw = e.validator
        path = list(e.absolute_path)
        if kw == "required":
            for k in e.validator_value:
                if isinstance(e.instance, dict) and k not in e.instance:
                    out.append(_issue(path, "required", node, e.instance, k))
        elif kw == "additionalProperties":
            for k in _extra_keys(e.instance, node):
                out.append(_issue(path, "additionalProperties", node, e.instance, k))
        else:
            out.append(_issue(path, kw, node, e.instance))
    return out


def _extra_keys(inst, node) -> list[str]:
    if not isinstance(inst, dict):
        return []
    props = node.get("properties", {})
    pats = [re.compile(p) for p in node.get("patternProperties", {})]
    return [k for k in inst if k not in props and not any(p.search(k) for p in pats)]


# ------------------------------------------------------------------ 最小实现（与页面 JS 相同）
def _is_type(v, t: str) -> bool:
    if t == "object":
        return isinstance(v, dict)
    if t == "array":
        return isinstance(v, list)
    if t == "string":
        return isinstance(v, str)
    if t == "boolean":
        return isinstance(v, bool)
    if t == "null":
        return v is None
    if t == "number":
        return isinstance(v, (int, float)) and not isinstance(v, bool)
    if t == "integer":
        return (isinstance(v, int) and not isinstance(v, bool)) or (isinstance(v, float) and v.is_integer())
    raise ValueError(f"schema 用了不支持的 type：{t}")


def _equal(a, b) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_equal(x, y) for x, y in zip(a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_equal(a[k], b[k]) for k in a)
    return type(a) is type(b) and a == b


_SUPPORTED = {"$ref", "type", "const", "enum", "required", "properties", "patternProperties",
              "additionalProperties", "items", "minItems", "uniqueItems", "minimum", "maximum",
              "exclusiveMinimum", "exclusiveMaximum", "minLength", "pattern", "anyOf", "not",
              "if", "then", "else",
              # 注解（不参与校验）
              "$schema", "$id", "$defs", "title", "description", "default", "x-errors"}


def _resolve(root: dict, ref: str) -> dict:
    if not ref.startswith("#/"):
        raise ValueError(f"只支持文档内引用：{ref}")
    node = root
    for p in ref[2:].split("/"):
        node = node[p.replace("~1", "/").replace("~0", "~")]
    return node


def _mini(inst, node, path: list, root: dict, out: list[SchemaIssue]) -> None:
    if node is True or node == {}:
        return
    if node is False:
        out.append(_issue(path, "false", {}, inst))
        return
    unk = set(node) - _SUPPORTED
    if unk:
        raise ValueError(f"schema 用了最小实现不支持的关键字：{sorted(unk)}")
    if "$ref" in node:
        _mini(inst, _resolve(root, node["$ref"]), path, root, out)
    if "type" in node:
        ts = node["type"] if isinstance(node["type"], list) else [node["type"]]
        if not any(_is_type(inst, t) for t in ts):
            out.append(_issue(path, "type", node, inst))
    if "const" in node and not _equal(inst, node["const"]):
        out.append(_issue(path, "const", node, inst))
    if "enum" in node and not any(_equal(inst, e) for e in node["enum"]):
        out.append(_issue(path, "enum", node, inst))
    if isinstance(inst, (int, float)) and not isinstance(inst, bool):
        if "minimum" in node and inst < node["minimum"]:
            out.append(_issue(path, "minimum", node, inst))
        if "maximum" in node and inst > node["maximum"]:
            out.append(_issue(path, "maximum", node, inst))
        if "exclusiveMinimum" in node and inst <= node["exclusiveMinimum"]:
            out.append(_issue(path, "exclusiveMinimum", node, inst))
        if "exclusiveMaximum" in node and inst >= node["exclusiveMaximum"]:
            out.append(_issue(path, "exclusiveMaximum", node, inst))
    if isinstance(inst, str):
        if "minLength" in node and len(inst) < node["minLength"]:
            out.append(_issue(path, "minLength", node, inst))
        if "pattern" in node and not re.search(node["pattern"], inst):
            out.append(_issue(path, "pattern", node, inst))
    if isinstance(inst, list):
        if "minItems" in node and len(inst) < node["minItems"]:
            out.append(_issue(path, "minItems", node, inst))
        if node.get("uniqueItems") and any(_equal(inst[i], inst[j])
                                           for i in range(len(inst)) for j in range(i + 1, len(inst))):
            out.append(_issue(path, "uniqueItems", node, inst))
        if "items" in node:
            for i, x in enumerate(inst):
                _mini(x, node["items"], path + [i], root, out)
    if isinstance(inst, dict):
        for k in node.get("required", []):
            if k not in inst:
                out.append(_issue(path, "required", node, inst, k))
        props = node.get("properties", {})
        pats = {re.compile(p): s for p, s in node.get("patternProperties", {}).items()}
        for k, v in inst.items():
            matched = False
            if k in props:
                matched = True
                _mini(v, props[k], path + [k], root, out)
            for p, s in pats.items():
                if p.search(k):
                    matched = True
                    _mini(v, s, path + [k], root, out)
            if not matched and "additionalProperties" in node:
                ap = node["additionalProperties"]
                if ap is False:
                    out.append(_issue(path, "additionalProperties", node, inst, k))
                else:
                    _mini(v, ap, path + [k], root, out)
    if "anyOf" in node:
        if not any(not _sub(inst, s, path, root) for s in node["anyOf"]):
            out.append(_issue(path, "anyOf", node, inst))
    if "not" in node and not _sub(inst, node["not"], path, root):
        out.append(_issue(path, "not", node, inst))
    if "if" in node:
        branch = node.get("then") if not _sub(inst, node["if"], path, root) else node.get("else")
        if branch is not None:
            _mini(inst, branch, path, root, out)


def _sub(inst, node, path, root) -> list:
    errs: list = []
    _mini(inst, node, path, root, errs)
    return errs


def _mini_errors(doc, schema: dict) -> list[SchemaIssue]:
    out: list[SchemaIssue] = []
    _mini(doc, schema, [], schema, out)
    return out


def have_jsonschema() -> bool:
    try:
        import jsonschema  # noqa: F401
        return True
    except ImportError:
        return False


def schema_errors(doc, schema_name: str, backend: str = "auto") -> list[SchemaIssue]:
    """backend：auto（有 jsonschema 用它，否则最小实现）/ jsonschema / mini。结果按位置排序、去重。"""
    schema = load_schema(schema_name)
    if backend == "auto":
        backend = "jsonschema" if have_jsonschema() else "mini"
    errs = _js_errors(doc, schema) if backend == "jsonschema" else _mini_errors(doc, schema)
    seen, out = set(), []
    for e in sorted(errs, key=lambda e: (e.loc, e.keyword, e.message)):
        if (e.loc, e.message) not in seen:
            seen.add((e.loc, e.message))
            out.append(e)
    return out


def is_finite_number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
