"""M3-② 聚类断面：k-medoids（代表点为真实小时），k 从 1 增加到满足校核门槛（framework §2.5、§2.7）。

算法（确定性，无随机数）：
1. 贪心 BUILD：k = 1 取到全部点代价和最小的候选点；之后每次加入“使总代价下降最多”的候选点；
2. 交替更新（Voronoi iteration）：全部点归属最近 medoid；每簇在“可作代表点的成员”中取簇内代价和
   最小者为新 medoid（与当前 medoid 并列时保留当前）；直到不变。
k 增加时以上一轮的 medoid 为起点，再贪心加一个。

- 代价：**平方欧氏距离**。簇内代价和 Σ‖x_i − c‖² 最小的成员即离簇质心最近的真实小时，电量守恒比
  普通欧氏距离好（示例数据实测），且可用闭式 S2 − 2c·S1 + m‖c‖² 计算，不建 n × n 矩阵。
- 特征：7 个 P 各除以 registry 额定值（GRID 取 max(import_max, export_max)，额定为 0 的列置 0），
  加 SOC，再加“储能方向”隔离特征 BESS_DIR_SEP × sign(P_BESS)（|P_BESS| ≤ 1e-6 记 0）：
  充电、放电、停运的小时不会进同一簇（簇内储能方向一致，避免代表点把充放电相互抵消）。
- 候选代表点：MIXED = 0 的小时；MIXED = 1 的小时参与归属（权重），不作代表点。
- 并列：代价先按 ROUND_DIGITS 位小数舍入再取最小，并列取下标较小者（较早的小时），
  消除矩阵乘法舍入噪声带来的不确定性。
"""
from __future__ import annotations

import numpy as np

from .extremes import net_load
from .inputs import IDX, TYPES

BESS_DIR_SEP = 10.0     # 隔离常数：远大于标幺特征的取值范围（各维 |x| ≤ ~2）
BESS_DIR_EPS = 1e-6     # MW
ROUND_DIGITS = 9
_CHUNK = 512


def feature_scale(registry: dict) -> np.ndarray:
    s = []
    for t in TYPES:
        if t == "GRID":
            r = max(float(registry["GRID"]["import_max_MW"]), float(registry["GRID"]["export_max_MW"]))
        else:
            r = float(registry[t]["rated_MW"])
        s.append(1.0 / r if r > 0 else 0.0)
    return np.array(s)


def features(P: np.ndarray, soc: np.ndarray, registry: dict) -> np.ndarray:
    b = P[:, IDX["BESS"]]
    bdir = np.where(np.abs(b) > BESS_DIR_EPS, np.sign(b), 0.0)
    return np.column_stack([P * feature_scale(registry)[None, :], soc, BESS_DIR_SEP * bdir])


def _sqdist(A: np.ndarray, B: np.ndarray) -> np.ndarray:
    """逐维累加 (a − b)²：不用矩阵乘法（BLAS 的线程划分会改变舍入，导致并列点选取不可复现）。"""
    D = np.zeros((A.shape[0], B.shape[0]))
    for d in range(A.shape[1]):
        D += (A[:, d][:, None] - B[:, d][None, :]) ** 2
    return D


def _argmin(v: np.ndarray) -> int:
    return int(np.argmin(np.round(v, ROUND_DIGITS)))


def _nearest(X: np.ndarray, medoids: list[int]) -> tuple[np.ndarray, np.ndarray]:
    D = np.round(_sqdist(X, X[medoids]), ROUND_DIGITS)
    lab = np.argmin(D, axis=1)
    return lab, D[np.arange(len(X)), lab]


def _cluster_cost(X: np.ndarray, members: np.ndarray, cand: np.ndarray) -> np.ndarray:
    """对每个候选 c：Σ_{i∈members} ‖x_i − c‖²（闭式）。"""
    Xm = X[members]
    S1 = Xm.sum(0)
    S2 = float((Xm * Xm).sum())
    C = X[cand]
    return S2 - 2.0 * (C * S1[None, :]).sum(1) + len(members) * (C * C).sum(1)


def _greedy_add(X: np.ndarray, cand: np.ndarray, medoids: list[int]) -> int | None:
    if not medoids:
        return int(cand[_argmin(_cluster_cost(X, np.arange(len(X)), cand))])
    _, cur = _nearest(X, medoids)
    gain = np.empty(len(cand))
    for s in range(0, len(cand), _CHUNK):
        D = _sqdist(X, X[cand[s:s + _CHUNK]])
        gain[s:s + _CHUNK] = np.clip(cur[:, None] - D, 0.0, None).sum(0)
    gain = np.round(gain, ROUND_DIGITS)
    gain[np.isin(cand, medoids)] = -1.0
    j = int(np.argmax(gain))
    if gain[j] <= 0:
        return None  # 再加 medoid 不能降低总代价（剩余点与现有 medoid 重合）
    return int(cand[j])


def _alternate(X: np.ndarray, cand_mask: np.ndarray, medoids: list[int], max_iter: int = 100):
    medoids = list(medoids)
    for _ in range(max_iter):
        lab, _ = _nearest(X, medoids)
        changed = False
        for j, m in enumerate(medoids):
            members = np.flatnonzero(lab == j)
            cm = members[cand_mask[members]]
            if len(cm) == 0:
                continue
            cost = np.round(_cluster_cost(X, members, cm), ROUND_DIGITS)
            jbest = int(np.argmin(cost))
            pos = np.flatnonzero(cm == m)
            cur = cost[pos[0]] if len(pos) else np.inf
            if cost[jbest] < cur:
                medoids[j] = int(cm[jbest])
                changed = True
        if not changed:
            break
    lab, _ = _nearest(X, medoids)
    return medoids, lab


def metrics(P: np.ndarray, medoids: list[int], lab: np.ndarray, basis: str = "load") -> dict:
    """电量误差与净负荷持续曲线（LDC）NRMSE。

    电量误差 = |Σ(medoid P × 簇小时数) − Σ(小时 P)| / 分母，各类 P 分别计算：
    - basis = "load"（默认，v0.6 确认）：分母 = 层内负荷电量 Σ|P_LOAD_IMP + P_LOAD_NON|（各类统一按系统规模归一）；
    - basis = "per_type"：分母 = 该类 Σ|小时 P|（Σ|P| ≈ 0 的类型记 0）。
    LDC NRMSE = 原始与重构净负荷持续曲线的 RMSE / 原始曲线极差（极差 ≈ 0 时记 0）。
    """
    n_c = np.bincount(lab, minlength=len(medoids))
    recon = (P[medoids] * n_c[:, None]).sum(0)
    orig = P.sum(0)
    if basis == "per_type":
        denom = np.abs(P).sum(0)
    elif basis == "load":
        denom = np.full(P.shape[1], float(np.abs(P[:, IDX["LOAD_IMP"]] + P[:, IDX["LOAD_NON"]]).sum()))
    else:
        raise ValueError(f"未知的 energy_err_basis：{basis}")
    ok = denom > 1e-9
    err = np.where(ok, np.abs(recon - orig) / np.where(ok, denom, 1.0), 0.0)
    nl = net_load(P)
    ldc = np.sort(nl)[::-1]
    ldc_r = np.sort(nl[np.array(medoids)[lab]])[::-1]
    rng = float(ldc.max() - ldc.min()) if len(ldc) else 0.0
    nrmse = float(np.sqrt(np.mean((ldc - ldc_r) ** 2)) / rng) if rng > 1e-9 else 0.0
    return {"energy_err": {t: float(e) for t, e in zip(TYPES, err)},
            "energy_err_max": float(err.max()), "ldc_nrmse": nrmse, "weights": n_c}


def cluster_stratum(P: np.ndarray, soc: np.ndarray, mixed: np.ndarray, registry: dict,
                    energy_err_max: float, ldc_nrmse_max: float, k_max: int,
                    basis: str = "load") -> dict:
    """对一个（year 组, 层）聚类。P: (n, 7)，下标为层内局部下标。

    返回 k、medoids（局部下标）、labels、各项误差、passed、reason
    （None / "k_max" 到上限仍不达标 / "saturated" 再加 medoid 无收益 / "no_candidate" 全是 MIXED 小时）。
    """
    X = features(P, soc, registry)
    cand_mask = mixed == 0
    cand = np.flatnonzero(cand_mask)
    if len(cand) == 0:
        return {"k": 0, "medoids": [], "labels": None, "passed": False, "reason": "no_candidate",
                "energy_err": None, "energy_err_max": None, "ldc_nrmse": None}
    medoids: list[int] = []
    best = None
    reason = "k_max"
    while len(medoids) < min(k_max, len(cand)):
        new = _greedy_add(X, cand, medoids)
        if new is None:
            reason = "saturated"
            break
        medoids, lab = _alternate(X, cand_mask, medoids + [new])
        m = metrics(P, medoids, lab, basis)
        best = {"k": len(medoids), "medoids": list(medoids), "labels": lab, **m}
        best["passed"] = m["energy_err_max"] <= energy_err_max and m["ldc_nrmse"] <= ldc_nrmse_max
        if best["passed"]:
            break
    best["reason"] = None if best["passed"] else reason
    return best
