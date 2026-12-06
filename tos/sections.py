"""M3 分层与断面组装：极值 + 聚类 + 方式补充，合并去重，逐层校核（framework §2.4–§2.7）。

已确认的口径（v0.5）：
- 方式覆盖按（组, 方式）判定：p_curves_modes.csv 中每行（非 D）都要有本组、本层的断面；
  否则取 p_curves_mode_reps.csv 中该（组, 方式）的全部行，每行一张 kind = mode 断面。
- 极值小时同时是 medoid 时：kind = "cluster"，weight_h = 簇小时数，criteria 记全部极值判据。
  年值 = 对全部断面 Σ(结果 × weight_h)；技术判定取 criteria 非空的断面。
- grid_forming（v0.7）：构网馈线编号列表，与 reference_source 同一判据，储能可在分配表中指定部分馈线。
- reference_source：G → GRID；I / B 且 ON_BESS = 1 → BESS；I / B 且 ON_BESS = 0、ON_DG = 1 → DG；
  都不在线 → null 并告警（fsm-mg 问题 19：离网时储能是唯一构网电源，柴发跟网）。
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .alloc import Allocation
from .cluster import cluster_stratum, metrics
from .dg import build_dg, section_dg
from .extremes import select_extremes
from .inputs import ON_TYPES, TYPES, BatchInput, Group
from .params import EXTREME_CRITERIA

KIND_ORDER = {"extreme": 0, "cluster": 1, "mode": 2}


@dataclass
class Result:
    sections: list[dict]
    validation: list[dict]
    coverage: dict
    extremes_table: list[dict]
    weight_check: list[dict]
    dg: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    def counts(self) -> dict:
        c = {k: 0 for k in KIND_ORDER}
        for s in self.sections:
            c[s["kind"]] += 1
        c["total"] = len(self.sections)
        c["extreme_criteria_sections"] = sum(1 for s in self.sections if s["criteria"] and s["kind"] != "mode")
        return c


def reference_source(state: str, on: dict) -> str | None:
    if state == "G":
        return "GRID"
    if state in ("I", "B"):
        if on["BESS"] == 1:
            return "BESS"
        if on["DG"] == 1:
            return "DG"
    return None


def grid_forming(state: str, on: dict, alloc: Allocation) -> list[str]:
    """构网馈线（v0.7）：G → GRID 馈线；I / B 且 ON_BESS = 1 → 分配表中的构网储能馈线（默认全部）；
    I / B 且 ON_BESS = 0、ON_DG = 1 → 柴发馈线；都不在线 → 空列表（check 报错，build 时已告警）。"""
    if state == "G":
        return alloc.ids("GRID")
    if state in ("I", "B"):
        if on["BESS"] == 1:
            return list(alloc.grid_forming_bess)
        if on["DG"] == 1:
            return alloc.ids("DG")
    return []


def build_sections(bi: BatchInput, alloc: Allocation, params: dict, log=None) -> Result:
    warnings: list[str] = []
    groups = sorted(bi.groups, key=lambda g: g.order)
    dg, dg_warn = build_dg(bi, alloc)
    warnings += dg_warn

    # ---------- ① 极值 ----------
    picks, ext_table, empty = select_extremes(groups, params["active_eps_mw"], params["tie_eps_mw"])
    for s in empty:
        warnings.append(f"层 {s} 只有 MIXED 小时，没有极值候选（由方式补充兜底）")

    # ---------- ② 聚类（只对 year 组、时长 ≥ 阈值的层） ----------
    recs: dict = {}            # (group, hour) -> 断面记录
    validation: list[dict] = []
    weight_check: list[dict] = []
    for g in groups:
        if g.scenario_class != "year":
            continue
        keys = np.array(g.stratum_keys())
        n_all = len(g.hours)
        clustered_h = 0
        weight_sum = 0
        short_h = 0
        d_h = int((g.state == "D").sum())
        for st in sorted(set(keys.tolist())):
            if st.startswith("D|"):
                continue
            idx = np.flatnonzero(keys == st)
            share = len(idx) / n_all
            if share < params["short_stratum_share"]:
                short_h += len(idx)
                continue
            if log:
                log(f"聚类 {g.name} {st}（{len(idx)} h）…")
            r = cluster_stratum(g.P[idx], g.soc[idx], g.mixed[idx], bi.registry,
                                params["energy_err_max"], params["ldc_nrmse_max"], params["k_max"],
                                params["energy_err_basis"])
            own = None
            if r["k"] > 0:  # 各类按自身电量的误差，只记录、不参与判定
                own = {t: _r(v) for t, v in
                       metrics(g.P[idx], r["medoids"], r["labels"], "per_type")["energy_err"].items()}
            validation.append({
                "group": g.name, "stratum": st, "hours": int(len(idx)),
                "hours_mixed": int(g.mixed[idx].sum()), "k": r["k"],
                "energy_err_max": _r(r["energy_err_max"]),
                "energy_err": None if r["energy_err"] is None else {t: _r(v) for t, v in r["energy_err"].items()},
                "energy_err_own": own,
                "ldc_nrmse": _r(r["ldc_nrmse"]), "passed": bool(r["passed"]), "reason": r["reason"]})
            if not r["passed"]:
                warnings.append(f"{g.name} {st} 聚类未达标（k = {r['k']}，原因 {r['reason']}）")
            if r["k"] == 0:
                short_h += len(idx)   # 全是 MIXED 小时，无法聚类，这些小时不计权
                continue
            clustered_h += len(idx)
            for j, m in enumerate(r["medoids"]):
                mem = idx[r["labels"] == j]
                hour = int(g.hours[idx[m]])
                Pm = g.P[mem]
                recs[(g.name, hour)] = {
                    "kind": "cluster", "criteria": [], "group": g, "i": int(idx[m]),
                    "weight_h": float(len(mem)),
                    "cluster": {"members": [int(h) for h in g.hours[mem]],
                                "P_type_range_MW": {t: [_r(Pm[:, k].min()), _r(Pm[:, k].max())]
                                                    for k, t in enumerate(TYPES)}}}
                weight_sum += len(mem)
        # 权重守恒：聚类权重之和 = 参与聚类各层的总小时数
        if weight_sum != clustered_h:
            raise AssertionError(f"{g.name} 权重不守恒：{weight_sum} ≠ {clustered_h}")
        weight_check.append({"group": g.name, "hours_total": n_all, "hours_clustered": clustered_h,
                             "weight_sum_h": float(weight_sum), "hours_short_strata": short_h,
                             "hours_D": d_h})
        if short_h:
            warnings.append(f"{g.name} 有 {short_h} h 落在短时层（< {params['short_stratum_share']:.0%}）"
                            "或无法聚类的层，只取极值、不计权重；年值不含这部分小时")

    # ---------- 合并去重：同一（组, 小时）只留一张 ----------
    gmap = {g.name: g for g in groups}
    for (gname, hour), p in picks.items():
        if (gname, hour) in recs:
            recs[(gname, hour)]["criteria"] = list(p["criteria"])  # 极值同时是 medoid：保留簇权重
        else:
            g = gmap[gname]
            i = int(np.flatnonzero(g.hours == hour)[0])
            recs[(gname, hour)] = {"kind": "extreme", "criteria": list(p["criteria"]), "group": g, "i": i,
                                   "weight_h": 0.0, "cluster": None}

    sections = [_hour_section(r, alloc, dg) for r in recs.values()]

    # ---------- ③ 方式补充（按（组, 方式）判定覆盖） ----------
    covered = {(s["group"], s["stratum"]) for s in sections}
    modes_total = 0
    supplemented = []
    for m in bi.modes:
        if m["state"] == "D":
            continue
        modes_total += 1
        key = (m["group"], m["stratum"])
        if key in covered:
            continue
        rows = [r for r in bi.reps if (r["group"], r["stratum"]) == key]
        for r in rows:
            sections.append(_mode_section(r, gmap[r["group"]], alloc, dg))
        supplemented.append({"group": m["group"], "stratum": m["stratum"], "n_sections": len(rows)})
    covered_after = {(s["group"], s["stratum"]) for s in sections}
    uncovered = [{"group": m["group"], "stratum": m["stratum"]} for m in bi.modes
                 if m["state"] != "D" and (m["group"], m["stratum"]) not in covered_after]
    for u in uncovered:
        warnings.append(f"方式未覆盖：{u['group']} {u['stratum']}")
    coverage = {"rule": "per (group, mode)", "modes_total": modes_total,
                "modes_covered": modes_total - len(uncovered), "supplemented": supplemented,
                "uncovered": uncovered}

    # ---------- 排序、编号、物理自洽检查 ----------
    sections.sort(key=lambda s: (KIND_ORDER[s["kind"]], gmap[s["group"]].order, s["stratum"], s["t_start_h"]))
    width = max(3, len(str(len(sections))))
    out = []
    for n, s in enumerate(sections, 1):
        s = {"section_id": f"S{n:0{width}d}", **s}
        rs = abs(sum(s["P_type_MW"].values()))
        if rs > params["row_sum_tol_mw"]:
            raise AssertionError(f"{s['section_id']} 7 个 P 之和 {rs:.3e} 超过容差")
        if s["reference_source"] is not None and not s["grid_forming"]:
            warnings.append(f"{s['section_id']}（{s['group']} {s['stratum']}）{s['reference_source']} 在线但分配表中"
                            "没有对应的构网馈线（该类 n = 0）")
        if s["reference_source"] is None:
            warnings.append(f"{s['section_id']}（{s['group']} {s['stratum']}）孤网但储能、柴发都不在线，"
                            "reference_source = null")
        out.append(s)

    if len(out) > params["warn_total"]:
        warnings.append(f"断面总数 {len(out)} 超过 {params['warn_total']}（报警，不中止）")
    return Result(sections=out, validation=validation, coverage=coverage, extremes_table=ext_table,
                  weight_check=weight_check, dg=dg, warnings=warnings)


def _r(v, nd: int = 9):
    return None if v is None else round(float(v), nd)


def _common(g: Group, state: str, on_vals, P: np.ndarray, soc: float, alloc: Allocation, dg: dict) -> dict:
    on = {t: int(v) for t, v in zip(ON_TYPES, on_vals)}
    return {
        **section_dg(float(P[TYPES.index("DG")]), on["DG"], dg),
        "group": g.name, "scenario": g.scenario, "scenario_class": g.scenario_class,
        "state": str(state), "stratum": "|".join([str(state)] + [str(on[t]) for t in ON_TYPES]),
        "grid_connected": state == "G", "on": on, "reference_source": reference_source(state, on),
        "grid_forming": grid_forming(str(state), on, alloc),
        "P_MW": {k: _r(v) for k, v in alloc.allocate(P).items()},
        "P_type_MW": {t: _r(P[k]) for k, t in enumerate(TYPES)},
        "SOC": _r(soc), "probability": g.probability,
    }


def _hour_section(r: dict, alloc: Allocation, dg: dict) -> dict:
    g, i = r["group"], r["i"]
    hour = int(g.hours[i])
    base = _common(g, g.state[i], g.on[i], g.P[i], float(g.soc[i]), alloc, dg)
    crit = [c for c in EXTREME_CRITERIA if c in r["criteria"]]
    return {"kind": r["kind"], "criteria": crit, **_src(base), "hour": hour,
            "t_start_h": float(hour), "dt_h": 1.0, **_state(base),
            "weight_h": r["weight_h"], "probability": base["probability"], "cluster": r["cluster"]}


def _mode_section(rep: dict, g: Group, alloc: Allocation, dg: dict) -> dict:
    base = _common(g, rep["state"], rep["on"], rep["P"], rep["SOC"], alloc, dg)
    return {"kind": "mode", "criteria": list(rep["criteria"]), **_src(base), "hour": None,
            "t_start_h": rep["t_start_h"], "dt_h": rep["dt_h"], **_state(base),
            "weight_h": 0.0, "probability": base["probability"], "cluster": None}


def _src(b: dict) -> dict:
    return {k: b[k] for k in ("group", "scenario", "scenario_class")}


def _state(b: dict) -> dict:
    return {k: b[k] for k in ("state", "stratum", "grid_connected", "on", "reference_source", "grid_forming",
                              "P_MW", "P_type_MW", "DG_capacity_MW", "DG_loading", "DG_low_loading", "SOC")}
