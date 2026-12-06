"""M3 分层与断面：D 态排除、MIXED 不作代表点、< 1% 层只取极值、6 个极值判据、权重守恒、
方式覆盖、合并去重、物理自洽。"""
import numpy as np
import pytest

from conftest import alloc_raw, make_batch, set_hours, year_data
from tos.alloc import parse_allocation
from tos.extremes import net_load
from tos.inputs import IDX, ON_TYPES, load_batch
from tos.params import DEFAULTS, EXTREME_CRITERIA
from tos.sections import build_sections, grid_forming, reference_source

FAST = {**DEFAULTS, "energy_err_max": 0.3, "ldc_nrmse_max": 0.3, "k_max": 6}

ISL = {"P_PV": 0.5, "P_WT": 0.3, "P_BESS": 1.0, "P_DG": 0.0, "P_GRID": 0.0,
       "P_LOAD_IMP": -1.5, "P_LOAD_NON": -0.3}
ISL_DG = {"P_PV": 0.2, "P_WT": 0.1, "P_BESS": 0.5, "P_DG": 1.2, "P_GRID": 0.0,
          "P_LOAD_IMP": -1.8, "P_LOAD_NON": -0.2}


@pytest.fixture
def inst():
    return parse_allocation(alloc_raw())


def _scenario(tmp_path):
    y = year_data(7)
    # 年级组：30 h 孤网（< 1%）、5 h D 态、几个 MIXED 小时
    set_hours(y, range(2000, 2030), "I", (1, 1, 1, 0), ISL)
    y["P_BESS"][2010] = 1.6; y["P_LOAD_IMP"][2010] = -2.1        # 孤网层放电最大 / 净负荷最大
    set_hours(y, range(2030, 2035), "D", (0, 0, 0, 0), {})
    set_hours(y, [2035], "G", (1, 1, 1, 0), mixed=1)               # 复网小时：MIXED
    y["P_GRID"][2035] = 3.9
    # MIXED 小时制造“看似极值”：下网最大，但不得被选为代表点
    y["P_LOAD_IMP"][2035] = -(y["P_PV"][2035] + y["P_WT"][2035] + y["P_BESS"][2035] + 3.9 + y["P_LOAD_NON"][2035])
    w = year_data(7)
    set_hours(w, range(500, 506), "I", (1, 1, 1, 1), ISL_DG)
    set_hours(w, [506], "I", (1, 1, 1, 1), ISL_DG, mixed=1)
    extra_modes = [{"group": "EV", "state": "I", "on_PV": 1, "on_WT": 1, "on_BESS": 1, "on_DG": 0,
                    "duration_h": 0.2, "n_segments": 1}]
    extra_reps = [{"group": "EV", "state": "I", "on_PV": 1, "on_WT": 1, "on_BESS": 1, "on_DG": 0,
                   "rep_kind": "BESS_DIS_MAX", "t_start_h": 499.8, "dt_h": 0.2, **ISL, "SOC": 0.6,
                   "below_min_dt": 0}]
    d = make_batch(tmp_path / "b", [
        {"name": "TMY", "scenario_class": "year", "probability": 1.0, "data": y},
        {"name": "EV", "scenario_class": "window", "windows_h": [[498.0, 510.0]], "base_group": "TMY",
         "probability": None, "data": w},
    ], extra_modes=extra_modes, extra_reps=extra_reps)
    return load_batch(d)


@pytest.fixture
def built(tmp_path, inst):
    bi = _scenario(tmp_path)
    return bi, build_sections(bi, inst, FAST)


def test_d_state_excluded(built):
    bi, res = built
    assert all(s["state"] != "D" for s in res.sections)
    assert res.weight_check[0]["hours_D"] == 5


def test_mixed_not_representative_but_weighted(built):
    bi, res = built
    tmy = bi.group("TMY")
    mixed_hours = {int(h) for h, m in zip(tmy.hours, tmy.mixed) if m}
    ev = bi.group("EV")
    mixed_hours_ev = {int(h) for h, m in zip(ev.hours, ev.mixed) if m}
    for s in res.sections:
        if s["kind"] == "mode":
            continue
        pool = mixed_hours if s["group"] == "TMY" else mixed_hours_ev
        assert s["hour"] not in pool
    # MIXED 小时归入某个簇的成员（参与权重）
    members = {h for s in res.sections if s["kind"] == "cluster" and s["group"] == "TMY"
               for h in s["cluster"]["members"]}
    assert 2035 in members


def test_short_stratum_extreme_only(built):
    bi, res = built
    isl = [s for s in res.sections if s["stratum"] == "I|1|1|1|0" and s["group"] == "TMY"]
    assert isl and all(s["kind"] == "extreme" and s["weight_h"] == 0 for s in isl)
    assert not any(v["stratum"] == "I|1|1|1|0" for v in res.validation)
    assert res.weight_check[0]["hours_short_strata"] == 30


def test_weight_conservation(built):
    bi, res = built
    for wc in res.weight_check:
        w = sum(s["weight_h"] for s in res.sections if s["group"] == wc["group"])
        assert w == wc["hours_clustered"] == wc["weight_sum_h"]
        assert wc["hours_clustered"] + wc["hours_short_strata"] + wc["hours_D"] == wc["hours_total"]
    # window 组不聚类、无权重
    assert all(s["weight_h"] == 0 for s in res.sections if s["group"] == "EV")


def _brute_extremes(bi):
    """暴力枚举：全部组合并后，每层每判据的取值（不含 D、MIXED）。"""
    pools = {}
    for g in bi.groups:
        for i, k in enumerate(g.stratum_keys()):
            if g.state[i] == "D" or g.mixed[i]:
                continue
            pools.setdefault(k, []).append((g.order, int(g.hours[i]), g.name, g.P[i]))
    out = {}
    f = {"max_import": lambda P: P[IDX["GRID"]], "max_export": lambda P: -P[IDX["GRID"]],
         "max_net_load": lambda P: net_load(P)[0], "min_net_load": lambda P: -net_load(P)[0],
         "max_bess_discharge": lambda P: P[IDX["BESS"]], "max_bess_charge": lambda P: -P[IDX["BESS"]]}
    for st, lst in pools.items():
        for c in EXTREME_CRITERIA:
            best = max(f[c](x[3]) for x in lst)
            if c not in ("max_net_load", "min_net_load") and best <= 1e-9:
                continue
            o, h, gname, _ = min((x for x in lst if f[c](x[3]) >= best - 1e-9), key=lambda x: (x[0], x[1]))
            out[(st, c)] = (gname, h)
    return out


def test_six_extreme_criteria(built):
    bi, res = built
    expect = _brute_extremes(bi)
    got = {}
    for s in res.sections:
        if s["kind"] == "mode":
            continue
        for c in s["criteria"]:
            got[(s["stratum"], c)] = (s["group"], s["hour"])
    assert got == expect
    # 孤网层：P_GRID 两项不适用
    assert ("I|1|1|1|0", "max_import") not in got and ("I|1|1|1|0", "max_export") not in got
    assert got[("I|1|1|1|0", "max_bess_discharge")] == ("TMY", 2010)
    assert got[("I|1|1|1|0", "max_net_load")] == ("TMY", 2010)
    # 跨组合并：I|1|1|1|1 只出现在 EV 组
    assert got[("I|1|1|1|1", "max_bess_discharge")][0] == "EV"


def test_mode_coverage_per_group(built):
    bi, res = built
    have = {(s["group"], s["stratum"]) for s in res.sections}
    for m in bi.modes:
        if m["state"] != "D":
            assert (m["group"], m["stratum"]) in have
    assert res.coverage["modes_covered"] == res.coverage["modes_total"]
    # EV 的 I|1|1|1|0 只在原始段里出现（0.2 h）→ 方式补充
    mode = [s for s in res.sections if s["kind"] == "mode"]
    m = [s for s in mode if s["group"] == "EV" and s["stratum"] == "I|1|1|1|0"]
    assert len(m) == 1 and m[0]["hour"] is None and m[0]["dt_h"] == 0.2
    assert m[0]["criteria"] == ["BESS_DIS_MAX"] and m[0]["reference_source"] == "BESS"
    # EV 的 G 方式：极值都落在 TMY（同值取较早的组）→ 按（组, 方式）判定需补
    assert any(s["group"] == "EV" and s["stratum"] == "G|1|1|1|0" for s in mode)


def test_physical_consistency_and_fields(built):
    bi, res = built
    ids = [s["section_id"] for s in res.sections]
    assert len(set(ids)) == len(ids)
    keys = [(s["group"], s["hour"]) for s in res.sections if s["hour"] is not None]
    assert len(set(keys)) == len(keys)                       # 同一（组, 小时）只留一张
    for s in res.sections:
        assert abs(sum(s["P_type_MW"].values())) <= 1e-6
        assert abs(sum(s["P_MW"].values()) - sum(s["P_type_MW"].values())) <= 1e-9
        assert s["grid_connected"] == (s["state"] == "G")
        assert s["reference_source"] == reference_source(s["state"], s["on"])
        if s["kind"] == "cluster":
            assert s["weight_h"] == len(s["cluster"]["members"]) and s["hour"] in s["cluster"]["members"]
        else:
            assert s["weight_h"] == 0 and s["cluster"] is None
        if s["group"] == "EV":
            assert s["probability"] is None


def test_extreme_medoid_merge(tmp_path, inst):
    """全年恒定：medoid 与各极值都落在最早的小时 → 一张 cluster 断面，criteria 记全部生效判据。"""
    y = year_data(0)
    for c in ("P_PV", "P_WT", "P_BESS", "P_DG", "P_GRID", "P_LOAD_IMP", "P_LOAD_NON"):
        y[c][:] = {"P_PV": 1.0, "P_WT": 0.5, "P_LOAD_IMP": -2.0, "P_LOAD_NON": -0.3, "P_GRID": 0.8}.get(c, 0.0)
    bi = load_batch(make_batch(tmp_path, [{"name": "TMY", "scenario_class": "year", "probability": 1.0,
                                           "data": y}]))
    res = build_sections(bi, inst, FAST)
    assert len(res.sections) == 1
    s = res.sections[0]
    assert s["kind"] == "cluster" and s["hour"] == 0 and s["weight_h"] == 8760
    assert s["criteria"] == ["max_import", "max_net_load", "min_net_load"]


def test_reference_source():
    on = lambda b, d: {"PV": 1, "WT": 1, "BESS": b, "DG": d}
    assert reference_source("G", on(1, 0)) == "GRID"
    assert reference_source("I", on(1, 1)) == "BESS"
    assert reference_source("I", on(0, 1)) == "DG"
    assert reference_source("B", on(1, 0)) == "BESS"
    assert reference_source("I", on(0, 0)) is None


def test_dg_fields_in_sections(built):
    """合成场景：P_DG 只在 EV 组孤网小时出现，最大 1.2 MW → C_min = ⌈1.5⌉ × 0.8 = 1.6，C_max = 2.4。"""
    bi, res = built
    assert (res.dg["P_DG_max_MW"], res.dg["C_min_MW"], res.dg["C_max_MW"]) == (1.2, 1.6, 2.4)
    on_dg = [s for s in res.sections if s["on"]["DG"] == 1]
    assert on_dg
    for s in res.sections:
        if s["on"]["DG"] == 0:
            assert s["DG_capacity_MW"] is None and s["DG_loading"] is None and s["DG_low_loading"] is None
        else:
            assert s["DG_capacity_MW"] == {"min": 1.6, "max": 2.4}
            p = s["P_type_MW"]["DG"]
            assert s["DG_loading"]["min_mode"] == pytest.approx(p / 1.6)
            assert s["DG_loading"]["max_mode"] == pytest.approx(p / 2.4)
            assert s["DG_low_loading"] == (p / 2.4 < 0.3)


def test_grid_forming_four_cases():
    """构网馈线：G / I（储能在线，默认全部）/ I（只有柴发在线）/ 分配表指定列表。"""
    on = lambda b, d: {"PV": 1, "WT": 1, "BESS": b, "DG": d}
    al = parse_allocation(alloc_raw(BESS={"n": 3}, DG={"n": 2}, GRID={"n": 1}))
    assert grid_forming("G", on(1, 1), al) == ["GRID-F1"]
    assert grid_forming("I", on(1, 1), al) == ["BESS-F1", "BESS-F2", "BESS-F3"]   # all（默认）
    assert grid_forming("B", on(1, 0), al) == ["BESS-F1", "BESS-F2", "BESS-F3"]
    assert grid_forming("I", on(0, 1), al) == ["DG-F1", "DG-F2"]                  # 只有柴发在线
    assert grid_forming("I", on(0, 0), al) == []
    al = parse_allocation({**alloc_raw(BESS={"n": 3, "grid_forming": ["ESS-C", "ESS-A"]}),
                           "names": {"BESS": ["ESS-A", "ESS-B", "ESS-C"]}})
    assert grid_forming("I", on(1, 0), al) == ["ESS-A", "ESS-C"]                  # 指定列表，按馈线次序


def test_grid_forming_in_sections(built):
    bi, res = built
    for s in res.sections:
        assert s["grid_forming"] == grid_forming(s["state"], s["on"], parse_allocation(alloc_raw()))
        if s["state"] != "G":
            assert s["grid_forming"] == ["BESS-F1"]          # 合成场景孤网时储能均在线
