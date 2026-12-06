"""M3-① 极值断面：全部组合并后，每层按 6 个判据各取 1 小时（framework §2.5）。

- 候选：year 组全年 + window 组窗口内；STATE = D 不出断面；MIXED = 1 不作代表点。
- 净负荷 = −(P_LOAD_IMP + P_LOAD_NON) − P_PV − P_WT（MW，正 = 需要由储能 / 柴发 / 电网补足）。
- 判据“生效”口径同 fsm-mg §9.5.1：该方向的值在层内至少一小时 > active_eps（如孤网层没有
  P_GRID 两项，从不充电的层没有充电最大一项）；净负荷两项总是生效。
- 并列（差 ≤ tie_eps）取 groups[] 中较早的组，再取较早的小时。
"""
from __future__ import annotations

import numpy as np

from .inputs import IDX, Group
from .params import EXTREME_CRITERIA


def net_load(P: np.ndarray) -> np.ndarray:
    P = np.atleast_2d(P)
    return -(P[:, IDX["LOAD_IMP"]] + P[:, IDX["LOAD_NON"]]) - P[:, IDX["PV"]] - P[:, IDX["WT"]]


# 判据 → (取值函数（沿判据方向，越大越极端）, 是否总是生效)
_CRIT = {
    "max_import": (lambda P: P[:, IDX["GRID"]], False),
    "max_export": (lambda P: -P[:, IDX["GRID"]], False),
    "max_net_load": (lambda P: net_load(P), True),
    "min_net_load": (lambda P: -net_load(P), True),
    "max_bess_discharge": (lambda P: P[:, IDX["BESS"]], False),
    "max_bess_charge": (lambda P: -P[:, IDX["BESS"]], False),
}
assert tuple(_CRIT) == EXTREME_CRITERIA


def select_extremes(groups: list[Group], active_eps: float = 1e-9, tie_eps: float = 1e-9):
    """返回 (picks, table, empty_strata)。

    picks：{(group, hour): {"stratum", "criteria": [...]}}，criteria 按 EXTREME_CRITERIA 次序；
    table：逐层逐判据的选取明细 [{stratum, criterion, group, hour, value_MW}]（写入 manifest）；
    empty_strata：只有 MIXED 小时、没有候选的非 D 层。
    """
    # 候选池按（组次序, 小时）排好，并列时取第一个即“较早的组和小时”
    pool: dict[str, list] = {}
    all_strata: set = set()
    for g in sorted(groups, key=lambda x: x.order):
        keys = g.stratum_keys()
        for i, k in enumerate(keys):
            if g.state[i] == "D":
                continue
            all_strata.add(k)
            if g.mixed[i] == 1:
                continue
            pool.setdefault(k, []).append((g, i))

    picks: dict = {}
    table: list = []
    for stratum in sorted(pool):
        cands = pool[stratum]
        P = np.array([g.P[i] for g, i in cands])
        for crit in EXTREME_CRITERIA:
            f, always = _CRIT[crit]
            v = f(P)
            best = float(v.max())
            if not always and best <= active_eps:
                continue  # 判据不适用（该方向的功率在本层从未出现）
            j = int(np.flatnonzero(v >= best - tie_eps)[0])
            g, i = cands[j]
            key = (g.name, int(g.hours[i]))
            rec = picks.setdefault(key, {"stratum": stratum, "criteria": []})
            rec["criteria"].append(crit)
            sign = -1.0 if crit in ("max_export", "min_net_load", "max_bess_charge") else 1.0
            table.append({"stratum": stratum, "criterion": crit, "group": g.name,
                          "hour": int(g.hours[i]), "value_MW": round(sign * best, 9)})
    empty = sorted(all_strata - set(pool))
    return picks, table, empty
