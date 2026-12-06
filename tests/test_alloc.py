"""M2 功率分配表 allocation.v1：类型 → 馈线（N-0）。"""
from pathlib import Path

import numpy as np
import pytest

from conftest import alloc_raw, write_alloc
from tos.alloc import AllocError, load_allocation, parse_allocation, type_active_from_batch
from tos.inputs import TYPES

ALL_ACTIVE = {t: True for t in TYPES}
DG_IDLE = {t: t != "DG" for t in TYPES}


def test_equal_default_and_auto_ids():
    al = parse_allocation(alloc_raw(PV={"n": 3}, WT={"n": 1, "rule": "equal"}))
    pv = al.by_type("PV")
    assert [f.instance_id for f in pv] == ["PV-F1", "PV-F2", "PV-F3"]
    assert all(f.share == pytest.approx(1 / 3) and f.rule == "equal" for f in pv)
    assert al.ids("GRID") == ["GRID-F1"] and al.by_type("GRID")[0].share == 1.0
    assert al.grid_forming_bess == ["BESS-F1"]                     # 默认 all
    assert al.dg == {"rho_max": 1.0, "low_loading": 0.3, "unit_MW": None}


def test_weights_and_names():
    al = parse_allocation({**alloc_raw(LOAD_NON={"n": 2, "rule": "weights", "weights": [0.6, 0.4]},
                                       PV={"n": 2}),
                           "names": {"PV": ["PV-A", "PV-B"], "LOAD_NON": ["N1", "N2"]}})
    s = {f.instance_id: (f.share, f.rule) for f in al.feeders}
    assert s["N1"] == (0.6, "weights") and s["N2"] == (0.4, "weights")
    assert al.ids("PV") == ["PV-A", "PV-B"]
    out = al.allocate(np.array([2.0, 1.0, 0.5, 0.0, -0.5, -2.0, -1.0]))
    assert out["N1"] == pytest.approx(-0.6) and out["N2"] == pytest.approx(-0.4)
    assert out["PV-A"] == out["PV-B"] == 1.0


def test_n_zero_only_when_type_idle():
    raw = alloc_raw(DG={"n": 0})
    al = parse_allocation(raw, DG_IDLE)
    assert al.ids("DG") == [] and any("DG" in w and "n = 0" in w for w in al.warnings)
    out = al.allocate(np.array([1.0, 0, 0, 0, 1.0, -2.0, 0]))
    assert not any(k.startswith("DG") for k in out)
    with pytest.raises(AllocError, match="不恒为 0"):
        parse_allocation(raw, ALL_ACTIVE)
    with pytest.raises(AllocError, match="不恒为 0"):          # 未给 type_active：按有功率处理
        parse_allocation(raw)
    with pytest.raises(AllocError, match="n = 0"):            # 数据与配置矛盾时 allocate 报错
        al.allocate(np.array([1.0, 0, 0, 0.5, 0.5, -2.0, 0]))


def test_conservation_and_sign_random():
    """守恒：同类馈线 ΣP = 类型 P（1e-9）；符号与类型一致。"""
    al = parse_allocation({**alloc_raw(PV={"n": 3}, BESS={"n": 2},
                                       LOAD_IMP={"n": 4, "rule": "weights", "weights": [0.1, 0.2, 0.3, 0.4]},
                                       LOAD_NON={"n": 2, "rule": "weights", "weights": [1.0, 0.0]})})
    rng = np.random.default_rng(3)
    for _ in range(300):
        P = rng.normal(0, 2, 7) * 1.37
        out = al.allocate(P)
        for k, t in enumerate(TYPES):
            vals = [out[f] for f in al.ids(t)]
            assert abs(sum(vals) - P[k]) <= 1e-9
            assert all(v * P[k] >= 0 or abs(v) <= 1e-12 for v in vals)


@pytest.mark.parametrize("raw, msg", [
    ({"types": {}}, "schema"),
    ({"schema": "allocation.v1", "types": {"PV": {"n": 1}}}, "缺少类型"),
    (alloc_raw(XX={"n": 1}), "未知类型"),
    (alloc_raw(PV={"n": -1}), "非负整数"),
    (alloc_raw(PV={"n": 1.5}), "非负整数"),
    (alloc_raw(PV={"n": True}), "非负整数"),
    (alloc_raw(PV={"n": 2, "rule": "prio"}), "rule"),
    (alloc_raw(PV={"n": 2, "rule": "weights", "weights": [1.0]}), "长度"),
    (alloc_raw(PV={"n": 2, "rule": "weights"}), "长度"),
    (alloc_raw(PV={"n": 2, "rule": "weights", "weights": [0.7, 0.4]}), "之和"),
    (alloc_raw(PV={"n": 2, "rule": "weights", "weights": [1.2, -0.2]}), "≥ 0"),
    (alloc_raw(PV={"n": 2, "weights": [0.5, 0.5]}), "rule 不是 weights"),
    (alloc_raw(PV={"n": 1, "share": 1}), "未知键"),
    (alloc_raw(PV={"n": 1, "grid_forming": "all"}), "未知键"),
    (alloc_raw(DG={"n": 3}), "0–2"),
    (alloc_raw(DG={"n": 1, "rho_max": 1.2}), "rho_max"),
    (alloc_raw(DG={"n": 1, "low_loading": 1.0}), "low_loading"),
    (alloc_raw(DG={"n": 1, "unit_MW": 0}), "unit_MW"),
    ({**alloc_raw(PV={"n": 2}), "names": {"PV": ["A"]}}, "names.PV"),
    ({**alloc_raw(PV={"n": 2}), "names": {"PV": ["A", ""]}}, "names.PV"),
    ({**alloc_raw(PV={"n": 2}), "names": {"PV": ["A", "A"]}}, "重复"),
    ({**alloc_raw(), "names": {"PV": ["WT-F1"]}}, "重复"),             # 与自动编号冲突：全局唯一
    ({**alloc_raw(), "names": {"XX": ["A"]}}, "names 有未知类型"),
    ({**alloc_raw(), "foo": 1}, "未知键"),
    (alloc_raw(BESS={"n": 2, "grid_forming": ["PV-F1"]}), "不是储能馈线"),
    (alloc_raw(BESS={"n": 2, "grid_forming": []}), "grid_forming"),
    (alloc_raw(BESS={"n": 2, "grid_forming": "some"}), "grid_forming"),
])
def test_errors(raw, msg):
    with pytest.raises(AllocError, match=msg):
        parse_allocation(raw, ALL_ACTIVE)


def test_load_file_and_sha(tmp_path):
    p = write_alloc(tmp_path / "a.json", alloc_raw())
    al = load_allocation(p, ALL_ACTIVE)
    assert len(al.sha256) == 64 and len(al.feeders) == 7
    (tmp_path / "bad.json").write_text("{")
    with pytest.raises(AllocError, match="读取"):
        load_allocation(tmp_path / "bad.json")


def test_repo_config_matches_m5(m5_batch_dir):
    """仓库示例分配表：PV 2、WT 1、BESS 2、DG 1、GRID 1、LOAD_IMP 2、LOAD_NON 2（0.6 / 0.4）。"""
    from tos.inputs import load_batch
    root = Path(__file__).parents[1]
    bi = load_batch(m5_batch_dir)
    al = load_allocation(root / "config" / "allocation.json", type_active_from_batch(bi))
    assert not al.warnings
    assert {t: len(al.by_type(t)) for t in TYPES} == \
        {"PV": 2, "WT": 1, "BESS": 2, "DG": 1, "GRID": 1, "LOAD_IMP": 2, "LOAD_NON": 2}
    assert [f.share for f in al.by_type("LOAD_NON")] == [0.6, 0.4]
    assert al.grid_forming_bess == ["BESS-F1", "BESS-F2"]
    for g in bi.groups:
        for row in g.P[:50]:
            out = al.allocate(row)
            assert abs(sum(out.values()) - row.sum()) < 1e-9
    # 格式示例也能通过校验
    load_allocation(root / "config" / "allocation.example.json", ALL_ACTIVE)
