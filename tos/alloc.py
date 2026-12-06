"""M2 分摊：类型总量 → 元件实例（最小可挂接单元，与拓扑无关）。

规则（framework §2.3）：
- 默认分摊系数 share = 实例 rated_MW / 同类实例 rated_MW 之和；
- 配置给了 share 时用 share；同一类型要么全部给 share，要么全部不给；给了的同类之和须为 1；
- 同类只有一个实例时 share = 1（可不给 rated_MW，例如 GRID 并网点）；
- 校验：同类实例 ΣP = 类型 P（容差 1e-9）。SOC、投运标志按类型给，不分摊。

容量比例分摊等于同类实例同时率为 1，馈线级结果偏保守（已知局限）。
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .inputs import TYPES, sha256_file

SHARE_TOL = 1e-9
ALLOC_TOL_MW = 1e-9


class AllocError(ValueError):
    pass


@dataclass
class Instance:
    instance_id: str
    type_id: str
    rated_MW: float | None
    share: float


@dataclass
class Allocation:
    instances: list[Instance]
    sha256: str | None
    warnings: list[str]

    def by_type(self, t: str) -> list[Instance]:
        return [i for i in self.instances if i.type_id == t]

    def allocate(self, P_type: np.ndarray) -> dict[str, float]:
        """P_type：长度 7（顺序同 TYPES）→ {instance_id: MW}，并校验守恒。"""
        out: dict[str, float] = {}
        for k, t in enumerate(TYPES):
            insts = self.by_type(t)
            vals = [float(P_type[k]) * i.share for i in insts]
            if insts:
                # 最后一个实例吸收舍入残差，保证 ΣP 严格守恒
                vals[-1] = float(P_type[k]) - sum(vals[:-1])
            if abs(sum(vals) - float(P_type[k])) > ALLOC_TOL_MW:
                raise AllocError(f"类型 {t} 分摊不守恒")
            for i, v in zip(insts, vals):
                out[i.instance_id] = v
        return out

    def to_json(self) -> list[dict]:
        return [{"instance_id": i.instance_id, "type_id": i.type_id, "rated_MW": i.rated_MW,
                 "share": i.share} for i in self.instances]


def load_instances(path: str | Path, registry: dict | None = None,
                   type_active: dict[str, bool] | None = None) -> Allocation:
    """读 config/instances.json 并计算最终 share。

    registry：第 1 步 registry，用于核对同类实例额定之和与铭牌是否一致（只告警）。
    type_active：各类型在输入中是否出现过非零 P；非零而无实例时报错，全零而无实例时告警。
    """
    path = Path(path)
    raw = json.loads(path.read_text(encoding="utf-8"))
    items = raw.get("instances")
    if not isinstance(items, list) or not items:
        raise AllocError("instances.json 缺少 instances 列表")
    warnings: list[str] = []
    seen: set = set()
    by_type: dict[str, list[dict]] = {t: [] for t in TYPES}
    for it in items:
        iid, t = it.get("instance_id"), it.get("type_id")
        if not iid or not isinstance(iid, str):
            raise AllocError(f"实例缺少 instance_id：{it}")
        if iid in seen:
            raise AllocError(f"instance_id 重复：{iid}")
        seen.add(iid)
        if t not in TYPES:
            raise AllocError(f"实例 {iid} 的 type_id 非法：{t}（应为 {', '.join(TYPES)}）")
        r = it.get("rated_MW")
        if r is not None and not (float(r) >= 0):
            raise AllocError(f"实例 {iid} 的 rated_MW 应 ≥ 0")
        by_type[t].append(it)

    instances: list[Instance] = []
    for t in TYPES:
        lst = by_type[t]
        if not lst:
            active = True if type_active is None else type_active.get(t, True)
            if active:
                raise AllocError(f"类型 {t} 有功率但实例表中没有该类实例")
            warnings.append(f"类型 {t} 没有实例（输入中该类 P 恒为 0）")
            continue
        has_share = [("share" in it and it["share"] is not None) for it in lst]
        if any(has_share) and not all(has_share):
            raise AllocError(f"类型 {t}：share 要么全部给，要么全部不给")
        if all(has_share):
            shares = [float(it["share"]) for it in lst]
            if any(s < 0 for s in shares) or abs(sum(shares) - 1.0) > SHARE_TOL:
                raise AllocError(f"类型 {t} 的 share 之和应为 1，实际 {sum(shares)}")
        elif len(lst) == 1:
            shares = [1.0]
        else:
            rated = [it.get("rated_MW") for it in lst]
            if any(r is None for r in rated):
                raise AllocError(f"类型 {t} 有多个实例，未给 share 时每个实例都要给 rated_MW")
            tot = sum(float(r) for r in rated)
            if tot <= 0:
                raise AllocError(f"类型 {t} 的 rated_MW 之和为 0，无法按比例分摊")
            shares = [float(r) / tot for r in rated]
        for it, s in zip(lst, shares):
            r = it.get("rated_MW")
            instances.append(Instance(it["instance_id"], t, None if r is None else float(r), s))

        if registry is not None and t in registry and "rated_MW" in registry[t]:
            rated = [it.get("rated_MW") for it in lst]
            if all(r is not None for r in rated):
                tot, reg = sum(float(r) for r in rated), float(registry[t]["rated_MW"])
                if reg > 0 and abs(tot - reg) > 0.01 * reg:
                    warnings.append(f"类型 {t} 实例额定之和 {tot:g} MW 与第 1 步 registry {reg:g} MW 不一致"
                                    "（只影响 share，不影响类型总量）")
    return Allocation(instances=instances, sha256=sha256_file(path), warnings=warnings)
