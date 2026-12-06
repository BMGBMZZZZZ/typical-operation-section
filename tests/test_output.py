"""M4 输出与校核：sections.v1 写出、schema 校验、语义校核能发现篡改。"""
import json

import pytest

from conftest import alloc_raw, make_batch, set_hours, year_data
from tos.check import check_dir
from tos.cli import main

pytest.importorskip("jsonschema")

ALLOC = alloc_raw(PV={"n": 2}, BESS={"n": 1, "grid_forming": "all"})
PARAMS = {"energy_err_max": 0.3, "ldc_nrmse_max": 0.3, "k_max": 5}


@pytest.fixture(scope="module")
def out_dir(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("o")
    y = year_data(2)
    set_hours(y, range(10, 20), "I", (1, 1, 1, 0), {"P_PV": 0.2, "P_WT": 0.3, "P_BESS": 1.5,
                                                    "P_LOAD_IMP": -1.7, "P_LOAD_NON": -0.3})
    # 孤网、储能与柴发都在线；孤网、只有柴发在线（P_DG 最大 1.5 MW → C_min = 1.6）
    set_hours(y, range(30, 40), "I", (1, 1, 1, 1), {"P_PV": 0.2, "P_BESS": 0.8, "P_DG": 0.5,
                                                    "P_LOAD_IMP": -1.2, "P_LOAD_NON": -0.3})
    set_hours(y, range(50, 56), "I", (1, 1, 0, 1), {"P_PV": 0.1, "P_DG": 1.5,
                                                    "P_LOAD_IMP": -1.3, "P_LOAD_NON": -0.3})
    b = make_batch(tmp / "b", [{"name": "TMY", "scenario_class": "year", "probability": 1.0, "data": y}])
    (tmp / "alloc.json").write_text(json.dumps(ALLOC))
    (tmp / "params.json").write_text(json.dumps(PARAMS))
    rc = main(["run", "--batch-dir", str(b), "--allocation", str(tmp / "alloc.json"), "--out", str(tmp / "out"),
               "--params", str(tmp / "params.json"), "--quiet"])
    assert rc == 0
    return tmp / "out"


def test_files_and_schema(out_dir):
    for f in ("manifest.json", "instances.json", "sections.json", "sections.csv",
              "contracts/sections.v1.schema.json"):
        assert (out_dir / f).exists()
    assert check_dir(out_dir) == []
    m = json.loads((out_dir / "manifest.json").read_text())
    assert m["schema"] == "sections.v1"
    assert m["params"]["energy_err_max"] == 0.3 and m["params"]["short_stratum_share"] == 0.01
    assert m["counts"]["total"] == len(json.loads((out_dir / "sections.json").read_text())["sections"])
    inst = json.loads((out_dir / "instances.json").read_text())["instances"]
    assert {i["instance_id"]: i["share"] for i in inst}["PV-F1"] == 0.5
    assert m["allocation_sha256"] and "instances_sha256" not in m


def _tamper(out_dir, tmp_path, fn, file="sections.json"):
    import shutil
    import uuid
    d = tmp_path / f"t{uuid.uuid4().hex[:8]}"
    shutil.copytree(out_dir, d)
    s = json.loads((d / file).read_text())
    fn(s["sections"] if file == "sections.json" else s)
    (d / file).write_text(json.dumps(s))
    return check_dir(d)


def test_feeder_table_and_new_fields(out_dir):
    import csv
    m = json.loads((out_dir / "manifest.json").read_text())
    assert m["dg"] == {"P_DG_max_MW": 1.5, "unit_MW": 0.8, "rho_max": 1.0, "C_min_MW": 1.6, "C_max_MW": 2.4,
                       "low_loading": 0.3,
                       "feeders": [{"instance_id": "DG-F1", "share": 1.0, "C_min_MW": 1.6, "C_max_MW": 2.4}]}
    inst = json.loads((out_dir / "instances.json").read_text())["instances"]
    assert inst[0] == {"instance_id": "PV-F1", "type_id": "PV", "share": 0.5, "rule": "equal"}
    secs = json.loads((out_dir / "sections.json").read_text())["sections"]
    assert set(secs[0]["P_MW"]) == {i["instance_id"] for i in inst}
    gf = {s["stratum"]: s["grid_forming"] for s in secs}
    assert gf["G|1|1|1|0"] == ["GRID-F1"] and gf["I|1|1|1|0"] == ["BESS-F1"]
    assert gf["I|1|1|1|1"] == ["BESS-F1"] and gf["I|1|1|0|1"] == ["DG-F1"]
    low = {s["stratum"]: s["DG_low_loading"] for s in secs if s["on"]["DG"]}
    assert low == {"I|1|1|1|1": True, "I|1|1|0|1": False}   # 0.5 / 2.4 = 0.21 < 0.3：只标注
    with open(out_dir / "sections.csv", newline="") as f:
        rows = list(csv.DictReader(f))
    cols = rows[0].keys()
    for c in ("grid_forming", "DG_C_min_MW", "DG_C_max_MW", "DG_low_loading", "P__PV-F1", "P__PV-F2",
              "P__LOAD_NON-F1", "P__GRID-F1"):
        assert c in cols
    r = next(r for r in rows if r["stratum"] == "I|1|1|0|1")
    assert (r["grid_forming"], r["DG_C_min_MW"], r["DG_C_max_MW"], r["DG_low_loading"]) == ("DG-F1", "1.6", "2.4", "0")
    r = next(r for r in rows if r["stratum"] == "G|1|1|1|0")
    assert (r["DG_C_min_MW"], r["DG_low_loading"]) == ("", "")


def test_check_detects_feeder_mismatch(out_dir, tmp_path):
    def f(secs):
        secs[0]["P_MW"]["XX-F1"] = secs[0]["P_MW"].pop("PV-F2")
    assert any("instances.json 不一致" in e for e in _tamper(out_dir, tmp_path, f))

    def g(secs):
        secs[0]["P_MW"]["PV-F1"] += 0.01
        secs[0]["P_MW"]["PV-F2"] -= 0.02
    assert any("馈线之和" in e for e in _tamper(out_dir, tmp_path, g))


def test_check_detects_dg_loading(out_dir, tmp_path):
    def f(secs):
        s = next(s for s in secs if s["on"]["DG"])
        s["DG_loading"]["max_mode"] += 0.01
    assert any("DG_loading.max_mode" in e for e in _tamper(out_dir, tmp_path, f))

    def g(secs):
        s = next(s for s in secs if s["on"]["DG"])
        s["DG_capacity_MW"] = {"min": 2.4, "max": 1.6}
    errs = _tamper(out_dir, tmp_path, g)
    assert any("C_min 2.4 > C_max 1.6" in e for e in errs)

    def h(m):
        m["dg"]["C_min_MW"] = 3.0
    assert any("manifest.dg：C_min" in e for e in _tamper(out_dir, tmp_path, h, "manifest.json"))

    def k(secs):
        s = next(s for s in secs if s["on"]["DG"])
        s["DG_low_loading"] = not s["DG_low_loading"]
    assert any("DG_low_loading" in e for e in _tamper(out_dir, tmp_path, k))


def test_check_detects_grid_forming(out_dir, tmp_path):
    def f(secs):
        next(s for s in secs if s["state"] == "I")["grid_forming"] = []
    assert any("grid_forming 为空" in e for e in _tamper(out_dir, tmp_path, f))

    def g(secs):
        next(s for s in secs if s["stratum"] == "I|1|1|1|1")["grid_forming"] = ["DG-F1"]
    assert any("应为储能馈线" in e for e in _tamper(out_dir, tmp_path, g))

    def h(secs):
        next(s for s in secs if s["state"] == "G")["grid_forming"] = ["BESS-F1"]
    assert any("并网断面" in e for e in _tamper(out_dir, tmp_path, h))


def test_check_detects_row_sum(out_dir, tmp_path):
    def f(secs):
        secs[0]["P_type_MW"]["PV"] += 0.01
    assert any("7 个 P" in e for e in _tamper(out_dir, tmp_path, f))


def test_check_detects_weight(out_dir, tmp_path):
    def f(secs):
        c = next(s for s in secs if s["kind"] == "cluster")
        c["cluster"]["members"].append(10)            # 孤网短时层的小时，本不计权
        c["weight_h"] += 1

    errs = _tamper(out_dir, tmp_path, f)
    assert any("权重不守恒" in e for e in errs)


def test_check_detects_schema(out_dir, tmp_path):
    def f(secs):
        secs[0]["kind"] = "event"
    assert any(e.startswith("schema") for e in _tamper(out_dir, tmp_path, f))


def test_input_error_exit_code(tmp_path):
    y = year_data(3)
    b = make_batch(tmp_path / "b", [{"name": "TMY", "scenario_class": "year", "probability": 1.0, "data": y}],
                   checks_passed=False)
    (tmp_path / "alloc.json").write_text(json.dumps(ALLOC))
    assert main(["run", "--batch-dir", str(b), "--allocation", str(tmp_path / "alloc.json"),
                 "--out", str(tmp_path / "o"), "--quiet"]) == 2
