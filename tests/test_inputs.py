"""M1 读入与检查。"""
import json

import numpy as np
import pytest

from conftest import make_batch, set_hours, year_data
from tos.inputs import InputError, load_batch


def _two_groups(tmp_path, **kw):
    y = year_data(0)
    w = year_data(0)
    set_hours(w, range(100, 104), "I", (1, 1, 1, 0),
              {"P_PV": 1.0, "P_BESS": 1.0, "P_LOAD_IMP": -1.6, "P_LOAD_NON": -0.4})
    return make_batch(tmp_path, [
        {"name": "TMY", "scenario_class": "year", "probability": 1.0, "data": y},
        {"name": "EV", "scenario_class": "window", "windows_h": [[98.0, 106.0]], "base_group": "TMY",
         "probability": None, "data": w},
    ], **kw)


def test_split_groups_and_window(tmp_path):
    bi = load_batch(_two_groups(tmp_path))
    assert [g.name for g in bi.groups] == ["TMY", "EV"]
    tmy, ev = bi.groups
    assert len(tmy.hours) == 8760 and tmy.scenario_class == "year"
    # window 组只取 windows_h 内的小时
    assert ev.hours.tolist() == list(range(98, 106))
    assert ev.probability is None          # null 原样保留，不当作 1.0
    assert tmy.probability == 1.0
    assert ev.state.tolist().count("I") == 4
    assert set(ev.stratum_keys()) == {"G|1|1|1|0", "I|1|1|1|0"}
    assert bi.max_abs_row_sum_mw <= 4e-6
    assert set(bi.sha256) == {"batch_summary_sha256", "p_curves_sha256", "modes_sha256", "mode_reps_sha256"}


def test_checks_failed_stops(tmp_path):
    with pytest.raises(InputError, match="自检"):
        load_batch(_two_groups(tmp_path, checks_passed=False))


def test_row_sum_violation_stops(tmp_path):
    y = year_data(1)
    y["P_PV"][50] += 1e-3
    d = make_batch(tmp_path, [{"name": "TMY", "scenario_class": "year", "probability": 1.0, "data": y}])
    with pytest.raises(InputError, match="hour 50"):
        load_batch(d)


def test_missing_registry_key(tmp_path):
    d = _two_groups(tmp_path)
    s = json.loads((d / "batch_summary.json").read_text())
    del s["p_curves"]["registry"]["GRID"]
    (d / "batch_summary.json").write_text(json.dumps(s))
    with pytest.raises(InputError, match="GRID"):
        load_batch(d)


def test_m5_example(m5_batch_dir):
    """fsm-mg 示例：6 组，3 个 year、3 个 window；行和满足 4e-6（实测约 1.0e-6）。"""
    bi = load_batch(m5_batch_dir)
    cls = {g.name: (g.scenario_class, len(g.hours)) for g in bi.groups}
    assert cls == {"TMY": ("year", 8760), "P90_re": ("year", 8760), "P10_re": ("year", 8760),
                   "TMY+low_re3d": ("window", 79), "WORST_EVENT": ("window", 10),
                   "MAX_IMPORT_EVENT": ("window", 11)}
    assert 1e-6 <= bi.max_abs_row_sum_mw <= 4e-6   # 1e-6 的严格门槛会误报，故容差取 4e-6
    assert len(bi.modes) == 10 and len(bi.reps) == 23
    for g in bi.groups:
        assert np.all(np.abs(g.P.sum(axis=1)) <= 4e-6)
