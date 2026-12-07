"""手算验算（fsm-mg v0.23 示例 batch_p_curves.json 的批算产物，合成数据）。

手算过程见 README“手算验算”一节：直接读 p_curves.csv 的 TMY 列，在 STATE = G、MIXED = 0、
ON = (1,1,1,0) 的 8760 h 中逐判据找最大值，并列取最早小时。
"""
import json
from pathlib import Path

import pytest

from tos.alloc import load_allocation, type_active_from_batch
from tos.extremes import select_extremes
from tos.inputs import load_batch
from tos.params import load_params
from tos.sections import build_sections

# 手算结果：判据 → (hour, 取值 MW)
HAND_TMY_G = {
    "max_import": (4171, 2.6125),          # P_GRID = 2.6125（无风无光、储能停）
    "max_export": (3181, -1.0),            # P_GRID = -1.0（上网限值，7 h 并列，取最早）
    "max_net_load": (4171, 2.6125),        # -(-2.1125 - 0.5) - 0 - 0
    "min_net_load": (4068, -1.3237),       # -(-1.7099 - 0.5) - 1.886 - 1.6476
    "max_bess_discharge": (3690, 1.6827),  # P_BESS = 1.6827（小时平均；段值 2.0 被摊薄）
    "max_bess_charge": (4068, -1.3237),    # P_BESS = -1.3237
}


def test_tmy_g_six_extremes_match_hand(m5_batch_dir):
    bi = load_batch(m5_batch_dir)
    tmy = bi.group("TMY")
    picks, table, empty = select_extremes([tmy])
    got = {r["criterion"]: (r["hour"], r["value_MW"]) for r in table if r["stratum"] == "G|1|1|1|0"}
    assert set(got) == set(HAND_TMY_G)
    for c, (h, v) in HAND_TMY_G.items():
        assert got[c][0] == h, c
        assert got[c][1] == pytest.approx(v, abs=1e-9), c
    # 6 个判据落在 4 个小时；同一小时只出一张，criteria 合并
    assert {k[1]: sorted(p["criteria"]) for k, p in picks.items()} == {
        4171: ["max_import", "max_net_load"], 3181: ["max_export"],
        4068: ["max_bess_charge", "min_net_load"], 3690: ["max_bess_discharge"]}


def test_m5_end_to_end(m5_batch_dir, tmp_path):
    """全流程（仓库默认参数，电量误差口径 load，约 1 min）：断面数、覆盖、权重守恒、合并后的极值；
    回归：断面选取与基准（tests/data/baseline_section_keys.json）逐项相同；柴发容量；写出后 check 通过。"""
    root = Path(__file__).parents[1]
    p = load_params(root / "config" / "params.json")
    assert p["energy_err_basis"] == "load"
    bi = load_batch(m5_batch_dir, p["row_sum_tol_mw"])
    al = load_allocation(root / "config" / "allocation.json", type_active_from_batch(bi))
    res = build_sections(bi, al, p)
    c = res.counts()
    assert (c["extreme"], c["cluster"], c["mode"], c["total"]) == (9, 30, 5, 44)
    assert [v["k"] for v in res.validation] == [11, 8, 11]
    # 只记录：各类按自身电量的误差（储能为稀疏变量，误差明显大于门槛）
    assert res.validation[1]["energy_err_own"]["BESS"] == pytest.approx(0.1457, abs=1e-3)
    assert all(v["energy_err_own"]["GRID"] <= 0.02 for v in res.validation)
    assert all(v["passed"] for v in res.validation)
    assert res.coverage["modes_covered"] == res.coverage["modes_total"] == 10
    assert {(x["group"], x["n_sections"]) for x in res.coverage["supplemented"]} == \
        {("TMY+low_re3d", 3), ("WORST_EVENT", 2)}
    for wc in res.weight_check:
        assert wc["weight_sum_h"] == wc["hours_clustered"] == 8760
    ext = {(r["stratum"], r["criterion"]): (r["group"], r["hour"]) for r in res.extremes_table}
    # 全部组合并后：G 层下网最大来自 MAX_IMPORT_EVENT（并网点限值 4.0 MW）
    assert ext[("G|1|1|1|0", "max_import")] == ("MAX_IMPORT_EVENT", 3956)
    assert ext[("G|1|1|1|0", "max_export")] == ("TMY", 3181)
    # 孤网层没有 P_GRID 判据
    assert not any(k[0].startswith("I|") and k[1] in ("max_import", "max_export") for k in ext)

    # 回归：44 张断面的 section_id、kind、group、hour、t_start_h 与基准逐项相同
    base = json.loads((Path(__file__).parent / "data" / "baseline_section_keys.json").read_text())["sections"]
    keys = ("section_id", "kind", "group", "hour", "t_start_h")
    assert [{k: s[k] for k in keys} for s in res.sections] == base
    # fsm-mg v0.23：柴发在线时不再出现低于最小负载（1 台 × 0.3）的断面
    assert not any(s["DG_low_loading"] for s in res.sections)
    # 柴发：P_DG,max = 1.6 → C_min = 1.6（2 台）、C_max = 2.4（3 台）
    assert (res.dg["P_DG_max_MW"], res.dg["C_min_MW"], res.dg["C_max_MW"]) == (1.6, 1.6, 2.4)
    for s in res.sections:
        if s["state"] != "G":
            assert s["grid_forming"] == ["BESS-F1", "BESS-F2"]       # 示例孤网时储能均在线
        assert abs(sum(s["P_MW"].values()) - sum(s["P_type_MW"].values())) <= 1e-9
    from tos.check import check_dir
    from tos.output import write_outputs
    write_outputs(tmp_path / "out", bi, al, p, res)
    assert check_dir(tmp_path / "out") == []
