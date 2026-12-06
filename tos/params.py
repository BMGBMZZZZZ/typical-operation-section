"""参数（门槛与容差）读取。门槛为假设值，放在 config/params.json，不写死在算法里。"""
from __future__ import annotations

import json
from pathlib import Path

# 默认值与 config/params.json 相同；配置文件中给出的键覆盖默认值
DEFAULTS: dict = {
    "short_stratum_share": 0.01,  # 假设值
    "energy_err_max": 0.02,       # 假设值
    "ldc_nrmse_max": 0.05,        # 假设值
    "warn_total": 100,            # 假设值
    "k_max": 40,                  # 假设值
    "energy_err_basis": "load",   # 电量误差分母：load = 层内负荷电量（v0.6 确认）；per_type = 该类 Σ|P|
    "row_sum_tol_mw": 4e-6,       # 容差（fsm-mg §9.5 读回误差上限）
    "active_eps_mw": 1e-9,        # 容差
    "tie_eps_mw": 1e-9,           # 容差
}

EXTREME_CRITERIA = (
    "max_import",          # P_GRID 最大（下网）
    "max_export",          # P_GRID 最小（上网）
    "max_net_load",        # 净负荷最大
    "min_net_load",        # 净负荷最小
    "max_bess_discharge",  # P_BESS 最大（放电）
    "max_bess_charge",     # P_BESS 最小（充电）
)


class ParamError(ValueError):
    pass


def load_params(path: str | Path | None = None) -> dict:
    p = dict(DEFAULTS)
    if path is not None:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        for k, v in raw.items():
            if k.startswith("_"):
                continue  # 注释键
            if k not in DEFAULTS:
                raise ParamError(f"未知参数 {k}")
            p[k] = v
    _validate(p)
    return p


def _validate(p: dict) -> None:
    for k in ("short_stratum_share", "energy_err_max", "ldc_nrmse_max"):
        if not (0 <= float(p[k]) < 1):
            raise ParamError(f"{k} 应在 [0, 1) 内：{p[k]}")
    for k in ("warn_total", "k_max"):
        if int(p[k]) != p[k] or p[k] < 1:
            raise ParamError(f"{k} 应为正整数：{p[k]}")
    if p["energy_err_basis"] not in ("per_type", "load"):
        raise ParamError(f"energy_err_basis 应为 per_type / load：{p['energy_err_basis']}")
    for k in ("row_sum_tol_mw", "active_eps_mw", "tie_eps_mw"):
        if not (float(p[k]) >= 0):
            raise ParamError(f"{k} 应 ≥ 0：{p[k]}")


def params_for_manifest(p: dict) -> dict:
    out = {k: p[k] for k in DEFAULTS}
    out["extreme_criteria"] = list(EXTREME_CRITERIA)
    return out
