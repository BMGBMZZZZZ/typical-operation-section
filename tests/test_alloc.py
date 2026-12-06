"""M2 分摊：类型 → 实例。"""
import json

import numpy as np
import pytest

from conftest import REGISTRY
from tos.alloc import AllocError, load_instances
from tos.inputs import TYPES


def _write(tmp_path, insts):
    p = tmp_path / "instances.json"
    p.write_text(json.dumps({"schema": "instances.v1", "instances": insts}))
    return p


BASE = [
    {"instance_id": "PV-01", "type_id": "PV", "rated_MW": 1.0},
    {"instance_id": "PV-02", "type_id": "PV", "rated_MW": 2.0},
    {"instance_id": "WT-01", "type_id": "WT", "rated_MW": 2.0},
    {"instance_id": "B1", "type_id": "BESS", "rated_MW": 1.0},
    {"instance_id": "B2", "type_id": "BESS", "rated_MW": 1.0},
    {"instance_id": "DG", "type_id": "DG", "rated_MW": 2.4},
    {"instance_id": "PCC", "type_id": "GRID"},
    {"instance_id": "L1", "type_id": "LOAD_IMP", "rated_MW": 2.2},
    {"instance_id": "N1", "type_id": "LOAD_NON", "rated_MW": 0.25, "share": 0.7},
    {"instance_id": "N2", "type_id": "LOAD_NON", "rated_MW": 0.25, "share": 0.3},
]


def test_rated_ratio_and_share_override(tmp_path):
    al = load_instances(_write(tmp_path, BASE), REGISTRY)
    s = {i.instance_id: i.share for i in al.instances}
    assert s["PV-01"] == pytest.approx(1 / 3) and s["PV-02"] == pytest.approx(2 / 3)
    assert s["PCC"] == 1.0                      # 单实例，不给 rated 也可
    assert s["N1"] == 0.7 and s["N2"] == 0.3    # share 覆盖容量比例
    assert not al.warnings                      # 各类额定之和与 registry 一致


def test_conservation_random(tmp_path):
    """分摊守恒：同类实例 ΣP = 类型 P（1e-9）。"""
    al = load_instances(_write(tmp_path, BASE), REGISTRY)
    rng = np.random.default_rng(3)
    for _ in range(200):
        P = rng.normal(0, 2, 7)
        out = al.allocate(P)
        for k, t in enumerate(TYPES):
            tot = sum(out[i.instance_id] for i in al.by_type(t))
            assert abs(tot - P[k]) <= 1e-9
        # 符号不变：实例与类型同号
        assert out["PV-02"] * P[0] >= 0


def test_errors(tmp_path):
    bad = [dict(x) for x in BASE]
    bad[8]["share"] = 0.5                       # 0.5 + 0.3 ≠ 1
    with pytest.raises(AllocError, match="share 之和"):
        load_instances(_write(tmp_path, bad))
    bad = [dict(x) for x in BASE]
    del bad[9]["share"]                          # 部分给 share
    with pytest.raises(AllocError, match="全部给"):
        load_instances(_write(tmp_path, bad))
    bad = [x for x in BASE if x["type_id"] != "DG"]
    with pytest.raises(AllocError, match="DG"):
        load_instances(_write(tmp_path, bad))
    # DG 全年 P 恒为 0 时允许缺实例，只告警
    al = load_instances(_write(tmp_path, bad), type_active={t: t != "DG" for t in TYPES})
    assert any("DG" in w for w in al.warnings)
    bad = BASE + [{"instance_id": "PV-01", "type_id": "PV", "rated_MW": 1}]
    with pytest.raises(AllocError, match="重复"):
        load_instances(_write(tmp_path, bad))


def test_registry_mismatch_warns(tmp_path):
    insts = [dict(x) for x in BASE]
    insts[0]["rated_MW"] = 5.0
    al = load_instances(_write(tmp_path, insts), REGISTRY)
    assert any("PV" in w and "registry" in w for w in al.warnings)


def test_repo_config_matches_m5(m5_batch_dir):
    from pathlib import Path
    from tos.inputs import load_batch
    bi = load_batch(m5_batch_dir)
    al = load_instances(Path(__file__).parents[1] / "config" / "instances.json", bi.registry)
    assert not al.warnings
    for g in bi.groups:
        for row in g.P[:50]:
            out = al.allocate(row)
            assert abs(sum(out.values()) - row.sum()) < 1e-9
