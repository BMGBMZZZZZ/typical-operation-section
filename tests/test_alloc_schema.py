"""allocation.v1 schema 与一致性用例（tests/data/allocation_cases/）。

Python 侧两种 schema 实现（jsonschema、最小实现）+ tos 读入，对每个用例的判定与错误位置
须与 cases.json 的期望相同；页面（tools/allocation-editor.html）的同一比对在 tests/test_editor_page.py。
"""
import json
from pathlib import Path

import pytest

from tos.alloc import AllocError, SCHEMA_FILE, parse_allocation
from tos.inputs import TYPES
from tos.schemacheck import load_schema

ROOT = Path(__file__).parents[1]
CASES_DIR = Path(__file__).parent / "data" / "allocation_cases"
CASES = json.loads((CASES_DIR / "cases.json").read_text(encoding="utf-8"))["cases"]


def verdict(case: dict, backend: str) -> tuple[bool, list[str]]:
    raw = json.loads((CASES_DIR / case["file"]).read_text(encoding="utf-8"))
    act = case.get("type_active") or {t: True for t in TYPES}
    try:
        parse_allocation(raw, act, schema_backend=backend)
        return True, []
    except AllocError as e:
        return False, sorted(set(e.locs))


def test_schema_is_valid_2020_12():
    import jsonschema
    jsonschema.Draft202012Validator.check_schema(load_schema(SCHEMA_FILE))


def test_cases_cover_required_kinds():
    files = {c["file"] for c in CASES}
    assert sum(c["valid"] for c in CASES) >= 5 and sum(not c["valid"] for c in CASES) >= 20
    for need in ("e01_n_frac", "x02_n0_active", "x03_weights_len", "x04_weights_sum", "e28_names_dup_inner",
                 "x08_names_dup_cross", "e13_type_missing", "x09_gf_not_bess"):
        assert need + ".json" in files


@pytest.mark.parametrize("backend", ["jsonschema", "mini"])
@pytest.mark.parametrize("case", CASES, ids=[c["file"] for c in CASES])
def test_case_verdict(case, backend):
    ok, locs = verdict(case, backend)
    assert ok == case["valid"]
    assert locs == case["locs"]


def test_repo_files_valid():
    for f in ("config/allocation.json", "config/allocation.example.json", "projects/tr4/allocation.json"):
        parse_allocation(json.loads((ROOT / f).read_text(encoding="utf-8")), {t: False for t in TYPES})  # 只查结构
