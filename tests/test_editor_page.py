"""分配表编辑页 tools/allocation-editor.html：页面与 Python 判定、分配结果逐项一致。

页面部分由 tests/page/editor_test.js（Node + Playwright）运行，本文件比较其 results.json 与 Python：
- 一致性用例：页面判定、错误位置 = cases.json 期望 = Python（tests/test_alloc_schema.py 已核对 Python 侧）；
- 示例 44 张断面：页面算出的馈线 MW 与 Allocation.allocate 逐项一致（容差 1e-9），构网馈线与 sections.json 相同；
- 页面保存出的分配表能被 python -m tos run --allocation 读入并通过校核；
- 预览数值与 Python 按同一分配表计算的结果一致。
没有 node 或 playwright 时跳过页面部分（schema 同步检查照常运行）。
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from tos.alloc import parse_allocation
from tos.inputs import TYPES

ROOT = Path(__file__).parents[1]
CASES = json.loads((ROOT / "tests" / "data" / "allocation_cases" / "cases.json").read_text(encoding="utf-8"))["cases"]
SECTIONS = json.loads((ROOT / "out" / "sections.json").read_text(encoding="utf-8"))["sections"]
TOL = 1e-9


def test_embedded_schema_identical():
    r = subprocess.run([sys.executable, str(ROOT / "tools" / "sync_schema.py"), "--check"], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def _node_ok() -> bool:
    if not shutil.which("node"):
        return False
    return subprocess.run(["node", "-e", "require('playwright')"], capture_output=True).returncode == 0


@pytest.fixture(scope="module")
def page_results(tmp_path_factory):
    if not _node_ok():
        pytest.skip("没有 node 或 playwright：跳过页面测试")
    out = tmp_path_factory.mktemp("page")
    r = subprocess.run(["node", str(ROOT / "tests" / "page" / "editor_test.js"), "--out", str(out)],
                       capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stdout + r.stderr
    res = json.loads((out / "results.json").read_text(encoding="utf-8"))
    res["_dir"] = out
    return res


def test_page_case_verdicts(page_results):
    got = {c["file"]: c for c in page_results["cases"]}
    assert len(got) == len(CASES)
    for c in CASES:
        g = got[c["file"]]
        assert g["valid"] == c["valid"], (c["file"], g["messages"])
        assert g["locs"] == c["locs"], (c["file"], g["locs"], c["locs"])


def _py_alloc(doc_text: str):
    return parse_allocation(json.loads(doc_text), {t: False for t in TYPES})


def test_page_allocation_matches_python(page_results):
    al = _py_alloc((ROOT / "config" / "allocation.json").read_text(encoding="utf-8"))
    pa = page_results["alloc"]
    assert len(pa) == len(SECTIONS) == 44
    for s in SECTIONS:
        g = pa[s["section_id"]]
        py = al.allocate(np.array([s["P_type_MW"][t] for t in TYPES]))
        assert set(g["P_MW"]) == set(py) == set(s["P_MW"])
        for k, v in py.items():
            assert abs(g["P_MW"][k] - v) <= TOL, (s["section_id"], k)
            assert abs(g["P_MW"][k] - s["P_MW"][k]) <= TOL, (s["section_id"], k)   # 与 out/sections.json 的值
        assert g["conserved"]
        assert g["grid_forming"] == s["grid_forming"], s["section_id"]


@pytest.mark.parametrize("name", ["saved_edit", "saved_csv"])
def test_saved_file_runs(page_results, name, m5_batch_dir, tmp_path):
    saved = Path(page_results[name])
    doc = json.loads(saved.read_text(encoding="utf-8"))
    if name == "saved_edit":
        assert doc["types"]["LOAD_IMP"] == {"n": 3, "rule": "weights", "weights": [0.5, 0.3, 0.2]}
        assert doc["types"]["DG"]["rho_max"] == 1.0 and "1.0" in saved.read_text(encoding="utf-8")   # 未改动的数值保持原文
    else:
        assert doc["names"]["LOAD_IMP"] == ["LD-I1", "LD-I2", "LD-I3"] and "PV" not in doc["names"]
    r = subprocess.run([sys.executable, "-m", "tos", "run", "--batch-dir", str(m5_batch_dir), "--allocation", str(saved),
                        "--out", str(tmp_path / "out"), "--quiet"], capture_output=True, text=True, cwd=ROOT, timeout=600)
    assert r.returncode == 0, r.stdout + r.stderr
    inst = json.loads((tmp_path / "out" / "instances.json").read_text(encoding="utf-8"))
    rows = inst["instances"] if isinstance(inst, dict) else inst
    assert len(rows) == sum(doc["types"][t]["n"] for t in TYPES)


def test_preview_matches_python(page_results):
    pv = page_results["preview"]
    s = next(x for x in SECTIONS if x["section_id"] == pv["section_id"])
    al = _py_alloc(pv["doc"])
    py = al.allocate(np.array([s["P_type_MW"][t] for t in TYPES]))
    assert set(pv["P_MW"]) == set(py)
    for k, v in py.items():
        assert abs(pv["P_MW"][k] - v) <= TOL, k
    assert pv["conserved"]
    assert pv["gf_now"] == al.grid_forming_bess == ["ESS-A"]                       # S006 孤网、ON_BESS = 1
    assert pv["option"].startswith("S006 · 极值 · ") and "WORST_EVENT" in pv["option"] and str(s["hour"]) in pv["option"]
    lmin, lmax = s["DG_loading"]["min_mode"], s["DG_loading"]["max_mode"]
    assert f"{lmin * 100:.1f} %" in pv["dg_min"] and f"{lmax * 100:.1f} %" in pv["dg_max"]
    assert "C_min = 1.6 MW" in pv["dg_min"] and "C_max = 2.4 MW" in pv["dg_max"]


def test_no_page_errors(page_results):
    assert page_results["page_errors"] == []
    for f in ("editor.png", "editor-error.png", "csv-dialog.png", "preview.png"):
        assert (page_results["_dir"] / f).stat().st_size > 10_000
