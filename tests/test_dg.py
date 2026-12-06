"""柴发容量：最小 / 最大运行方式（framework §2.3a）。"""
from pathlib import Path

import pytest

from conftest import alloc_raw
from tos.alloc import load_allocation, parse_allocation, type_active_from_batch
from tos.dg import build_dg, capacity, p_dg_max, section_dg
from tos.inputs import load_batch

ROOT = Path(__file__).parents[1]


@pytest.fixture(scope="module")
def m5(m5_batch_dir):
    return load_batch(m5_batch_dir)


def test_m5_hand_calc(m5):
    """手算：fsm-mg 示例 registry.DG = 0.8 MW × 3 台 = 2.4 MW；P_DG 只在 WORST_EVENT、MAX_IMPORT_EVENT
    的孤网小时出现，最大 1.6 MW（2 台满载）。C_min = min(⌈1.6 ÷ 1.0 ÷ 0.8⌉ × 0.8, 2.4) = 2 × 0.8 = 1.6 MW；
    C_max = 2.4 MW。"""
    al = load_allocation(ROOT / "config" / "allocation.json", type_active_from_batch(m5))
    assert p_dg_max(m5) == pytest.approx(1.6, abs=1e-12)
    dg, warn = build_dg(m5, al)
    assert dg["P_DG_max_MW"] == 1.6 and dg["unit_MW"] == 0.8 and dg["rho_max"] == 1.0
    assert dg["C_min_MW"] == 1.6 and dg["C_max_MW"] == 2.4 and dg["low_loading"] == 0.3
    assert dg["feeders"] == [{"instance_id": "DG-F1", "share": 1.0, "C_min_MW": 1.6, "C_max_MW": 2.4}]
    assert not warn


def test_capacity_rounding():
    # 恰为整数台（1.6 / 0.8 = 2）不因浮点多进一台
    assert capacity(1.6, 0.8, 1.0, 2.4)[:3] == (1.6, 2.4, 2)
    assert capacity(2.4, 0.8, 1.0, 2.4)[:3] == (2.4, 2.4, 3)
    # 1.7 / 0.8 = 2.125 → 3 台 = 2.4 MW（装机 4 × 0.8 = 3.2 MW）
    c = capacity(1.7, 0.8, 1.0, 3.2)
    assert c[0] == pytest.approx(2.4) and c[2] == 3 and not c[3]
    # rho_max = 0.8：1.2 / 0.8 / 0.8 = 1.875 → 2 台 = 1.6 MW
    assert capacity(1.2, 0.8, 0.8, 3.2)[0] == pytest.approx(1.6)
    # 0.1 MW 也要 1 台
    assert capacity(0.1, 0.8, 1.0, 2.4)[0] == pytest.approx(0.8)


def test_capacity_truncated_by_installed(m5):
    # 1.6 / 0.5 / 0.8 = 4 台 = 3.2 MW > 装机 2.4 MW → 取装机
    assert capacity(1.6, 0.8, 0.5, 2.4) == (2.4, 2.4, 4, True)
    al = parse_allocation(alloc_raw(PV={"n": 2}, DG={"n": 1, "rho_max": 0.5}), type_active_from_batch(m5))
    dg, warn = build_dg(m5, al)
    assert dg["C_min_MW"] == dg["C_max_MW"] == 2.4
    assert any("超过装机" in w for w in warn)


def test_unit_override_and_two_equivalent_units(m5):
    al = parse_allocation(alloc_raw(DG={"n": 2, "rule": "weights", "weights": [0.75, 0.25], "unit_MW": 0.6}),
                          type_active_from_batch(m5))
    dg, _ = build_dg(m5, al)
    # ⌈1.6 / 0.6⌉ = 3 台 × 0.6 = 1.8 MW；按分配系数拆到两台等效机
    assert dg["unit_MW"] == 0.6 and dg["C_min_MW"] == pytest.approx(1.8)
    f = {x["instance_id"]: (x["C_min_MW"], x["C_max_MW"]) for x in dg["feeders"]}
    assert f["DG-F1"] == pytest.approx((1.35, 1.8)) and f["DG-F2"] == pytest.approx((0.45, 0.6))


def test_section_fields_null_and_low_loading():
    dg = {"C_min_MW": 1.6, "C_max_MW": 2.4, "low_loading": 0.3}
    assert section_dg(0.0, 0, dg) == {"DG_capacity_MW": None, "DG_loading": None, "DG_low_loading": None}
    s = section_dg(0.5, 1, dg)       # 0.5 / 2.4 = 0.208 < 0.3：只标注
    assert s["DG_capacity_MW"] == {"min": 1.6, "max": 2.4}
    assert s["DG_loading"]["min_mode"] == pytest.approx(0.3125)
    assert s["DG_loading"]["max_mode"] == pytest.approx(0.5 / 2.4)
    assert s["DG_low_loading"] is True
    s = section_dg(1.6, 1, dg)
    assert s["DG_loading"] == {"min_mode": 1.0, "max_mode": pytest.approx(2 / 3)}
    assert s["DG_low_loading"] is False
    s = section_dg(0.72, 1, dg)      # 0.72 / 2.4 = 0.3，不低于门槛
    assert s["DG_low_loading"] is False


def test_min_one_unit_when_online(tmp_path):
    """ON_DG = 1 出现过但 P_DG 恒为 0（热备用）：最小方式至少 1 台；从未在线时不取下限。"""
    assert capacity(0.0, 0.8, 1.0, 2.4, online=True)[:3] == (0.8, 2.4, 1)
    assert capacity(0.0, 0.8, 1.0, 2.4, online=False)[:3] == (0.0, 2.4, 0)
    assert capacity(1.6, 0.8, 1.0, 2.4, online=True)[:3] == (1.6, 2.4, 2)    # 下限不影响示例

    from conftest import make_batch, set_hours, year_data
    y = year_data(5)
    set_hours(y, range(100, 110), "I", (1, 1, 1, 1), {"P_PV": 0.5, "P_BESS": 1.5,
                                                      "P_LOAD_IMP": -1.7, "P_LOAD_NON": -0.3})
    bi = load_batch(make_batch(tmp_path / "b", [{"name": "TMY", "scenario_class": "year",
                                                 "probability": 1.0, "data": y}]))
    al = parse_allocation(alloc_raw(), type_active_from_batch(bi))
    dg, warn = build_dg(bi, al)
    assert dg["P_DG_max_MW"] == 0.0 and dg["C_min_MW"] == 0.8 and dg["C_max_MW"] == 2.4
    assert any("恒为 0" in w and "1 台" in w for w in warn)
    s = section_dg(0.0, 1, dg)
    assert s["DG_loading"] == {"min_mode": 0.0, "max_mode": 0.0} and s["DG_low_loading"] is True
