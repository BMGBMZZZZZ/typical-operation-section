"""M4 输出与校核：sections.v1 写出、schema 校验、语义校核能发现篡改。"""
import json

import pytest

from conftest import make_batch, set_hours, year_data
from tos.check import check_dir
from tos.cli import main

pytest.importorskip("jsonschema")

INST = {"schema": "instances.v1", "instances": [
    {"instance_id": "PV-01", "type_id": "PV", "rated_MW": 1.5},
    {"instance_id": "PV-02", "type_id": "PV", "rated_MW": 1.5},
    {"instance_id": "WT-01", "type_id": "WT", "rated_MW": 2.0},
    {"instance_id": "ESS", "type_id": "BESS", "rated_MW": 2.0},
    {"instance_id": "DG", "type_id": "DG", "rated_MW": 2.4},
    {"instance_id": "PCC", "type_id": "GRID"},
    {"instance_id": "LI", "type_id": "LOAD_IMP", "rated_MW": 2.2},
    {"instance_id": "LN", "type_id": "LOAD_NON", "rated_MW": 0.5}]}
PARAMS = {"energy_err_max": 0.3, "ldc_nrmse_max": 0.3, "k_max": 5}


@pytest.fixture(scope="module")
def out_dir(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("o")
    y = year_data(2)
    set_hours(y, range(10, 20), "I", (1, 1, 1, 0), {"P_PV": 0.2, "P_WT": 0.3, "P_BESS": 1.5,
                                                    "P_LOAD_IMP": -1.7, "P_LOAD_NON": -0.3})
    b = make_batch(tmp / "b", [{"name": "TMY", "scenario_class": "year", "probability": 1.0, "data": y}])
    (tmp / "inst.json").write_text(json.dumps(INST))
    (tmp / "params.json").write_text(json.dumps(PARAMS))
    rc = main(["run", "--batch-dir", str(b), "--instances", str(tmp / "inst.json"), "--out", str(tmp / "out"),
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
    assert {i["instance_id"]: i["share"] for i in inst}["PV-01"] == 0.5


def _tamper(out_dir, tmp_path, fn):
    import shutil
    d = tmp_path / "t"
    shutil.copytree(out_dir, d)
    s = json.loads((d / "sections.json").read_text())
    fn(s["sections"])
    (d / "sections.json").write_text(json.dumps(s))
    return check_dir(d)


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
    (tmp_path / "inst.json").write_text(json.dumps(INST))
    assert main(["run", "--batch-dir", str(b), "--instances", str(tmp_path / "inst.json"),
                 "--out", str(tmp_path / "o"), "--quiet"]) == 2
