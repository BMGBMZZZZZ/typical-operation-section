"""柴发容量：最小 / 最大运行方式（framework §2.3a，allocation-input.md“柴发容量”）。

柴发在 p_curves 中聚合为等效机组，本步不按在线台数分层，断面 P_DG 不变，只给两种投运容量
（只针对 ON_DG = 1 的断面；ON_DG = 0 时为 null）：

- P_DG,max：全部组参与本步的小时（year 组全年、window 组窗口内）与 p_curves_mode_reps.csv
  各段中 P_DG 的最大值，项目级一个值；
- 最小方式 C_min = min(max(ceil(P_DG,max / rho_max / unit_MW), 1) × unit_MW, C_inst)：出现过 ON_DG = 1 时
  至少 1 台（v0.7.1 确认）；从未在线时不取下限。rho_max = 1.0（已确认），
  unit_MW 默认取 registry.DG.unit_MW；
- 最大方式 C_max = C_inst = registry.DG.rated_MW（理想情况，不考虑柴发故障）；
- 负载率 = P_DG / C；最大方式负载率 < low_loading（假设值 0.3）时只标注，不报错；
- 等效机组 n = 2 时，容量按分配系数拆到各等效机（manifest dg.feeders）。

用途：最小方式供保护灵敏度校核，最大方式供开断能力 / 热稳定校核（第 3、6 步）。
"""
from __future__ import annotations

import math

from .alloc import Allocation
from .inputs import IDX, BatchInput

CEIL_TOL = 1e-9   # 容差：P / rho / 单台 恰为整数时避免浮点误差多进一台


def _r(v, nd: int = 9):
    return None if v is None else round(float(v), nd)


def p_dg_max(bi: BatchInput) -> float:
    """全部组参与本步的小时与方式代表段中 P_DG 的最大值（MW）。"""
    k = IDX["DG"]
    vals = [float(g.P[:, k].max()) for g in bi.groups if len(g.P)]
    vals += [float(r["P"][k]) for r in bi.reps]
    return max([0.0] + vals)


def capacity(P_max: float, unit_MW: float | None, rho_max: float, C_inst: float | None,
             online: bool = True) -> tuple:
    """返回 (C_min, C_max, n_units_min, truncated)。unit_MW / C_inst 缺失时返回 None。

    online：输入中是否出现过 ON_DG = 1。在线时最小方式至少 1 台（P_DG 恒为 0 的热备用也有 1 台在转）。"""
    if C_inst is None:
        return None, None, None, False
    if unit_MW is None:
        return None, C_inst, None, False
    n_units = math.ceil(P_max / rho_max / unit_MW - CEIL_TOL) if P_max > 0 else 0
    if online:
        n_units = max(n_units, 1)
    c = n_units * unit_MW
    truncated = c > C_inst + CEIL_TOL
    return (min(c, C_inst), C_inst, n_units, truncated)


def dg_online(bi: BatchInput) -> bool:
    """参与本步的小时或方式代表段中是否出现过 ON_DG = 1。"""
    return any(bool(g.on[:, 3].any()) for g in bi.groups if len(g.on)) or any(r["on"][3] for r in bi.reps)


def build_dg(bi: BatchInput, alloc: Allocation) -> tuple[dict, list[str]]:
    """项目级柴发容量（写入 manifest.dg）与告警。"""
    warnings: list[str] = []
    reg = bi.registry.get("DG") or {}
    unit = alloc.dg["unit_MW"] if alloc.dg["unit_MW"] is not None else reg.get("unit_MW")
    unit = None if unit is None else float(unit)
    C_inst = reg.get("rated_MW")
    if C_inst is None and unit is not None and reg.get("n_units") is not None:
        C_inst = unit * float(reg["n_units"])
    C_inst = None if C_inst is None else float(C_inst)
    P_max = p_dg_max(bi)
    rho = alloc.dg["rho_max"]
    online = dg_online(bi)
    c_min, c_max, n_units, truncated = capacity(P_max, unit, rho, C_inst, online)
    if alloc.by_type("DG") and (c_min is None or c_max is None):
        warnings.append("registry 中缺少柴发 rated_MW / unit_MW，且分配表未给 unit_MW：无法给出柴发容量")
    if truncated:
        warnings.append(f"柴发最小方式容量 ⌈{P_max:g} ÷ {rho:g} ÷ {unit:g}⌉ × {unit:g} = {n_units * unit:g} MW "
                        f"超过装机 {C_inst:g} MW，取装机")
    if C_inst is not None and P_max > C_inst + 1e-6:
        warnings.append(f"P_DG,max = {P_max:g} MW 超过柴发装机 {C_inst:g} MW（第 1 步数据与 registry 不一致）")
    if online and P_max == 0 and c_min is not None:
        warnings.append(f"柴发有在线小时（ON_DG = 1）但 P_DG 恒为 0：最小方式按 1 台 {c_min:g} MW 计")
    feeders = [{"instance_id": f.instance_id, "share": f.share,
                "C_min_MW": None if c_min is None else _r(c_min * f.share),
                "C_max_MW": None if c_max is None else _r(c_max * f.share)} for f in alloc.by_type("DG")]
    dg = {"P_DG_max_MW": _r(P_max), "unit_MW": _r(unit), "rho_max": rho, "C_min_MW": _r(c_min),
          "C_max_MW": _r(c_max), "low_loading": alloc.dg["low_loading"], "feeders": feeders}
    return dg, warnings


def section_dg(P_DG: float, on_DG: int, dg: dict) -> dict:
    """断面字段 DG_capacity_MW、DG_loading、DG_low_loading（ON_DG = 0 时三者为 null）。"""
    if not on_DG or dg["C_max_MW"] is None:
        return {"DG_capacity_MW": None, "DG_loading": None, "DG_low_loading": None}
    c_min, c_max = dg["C_min_MW"], dg["C_max_MW"]
    lmin = _r(P_DG / c_min) if c_min else None
    lmax = _r(P_DG / c_max) if c_max else None
    return {"DG_capacity_MW": {"min": c_min, "max": c_max},
            "DG_loading": {"min_mode": lmin, "max_mode": lmax},
            "DG_low_loading": bool(lmax is not None and lmax < dg["low_loading"])}

