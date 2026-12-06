"""M2 功率分配表（allocation.v1）：类型总量 → 馈线（N-0）。

输入 `config/allocation.json`（docs/contracts/allocation-input.md）：
- 7 类元件都要给出 `types.<T>.n`（非负整数）；某类全年 P 恒为 0 时允许 n = 0；
- `rule`：`equal`（默认，每条 1/n）/ `weights`（`weights` 长度 = n，各项 ≥ 0，之和 = 1）；
- `names.<T>`：馈线编号（长度 = n，全局唯一）；不给时自动生成 `<T>-F1…Fn`；
- `types.BESS.grid_forming`：孤网时构网的储能馈线，`"all"`（默认）或馈线编号列表；
- `types.DG.rho_max` / `low_loading` / `unit_MW`：柴发最小 / 最大运行方式参数（见 tos/dg.py）；
- DG 的 n 为等效机组数，取 0–2。

分配：馈线 P = 类型 P × 分配系数；同类馈线 ΣP = 类型 P（容差 1e-9），符号与类型一致。
只出 N-0：网络元件 N-1 / N-2 归第 3 步，负荷不做 n-1 / n-2，储能 PCS 馈线 N-1 预留未实现。
SOC、投运标志按类型给，不分配。
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .inputs import TYPES, sha256_file

SCHEMA = "allocation.v1"
SHARE_TOL = 1e-9
ALLOC_TOL_MW = 1e-9
RULES = ("equal", "weights")
DG_N_MAX = 2

# 各类型允许的键；未列出的键报错（防止拼写错误被静默忽略）
_COMMON_KEYS = {"n", "rule", "weights"}
_EXTRA_KEYS = {"BESS": {"grid_forming"}, "DG": {"rho_max", "low_loading", "unit_MW"}}
DG_DEFAULTS = {"rho_max": 1.0,       # 已确认
               "low_loading": 0.3}   # 假设值：以厂家数据为准，只标注不报错


class AllocError(ValueError):
    pass


@dataclass
class Feeder:
    instance_id: str
    type_id: str
    share: float
    rule: str


@dataclass
class Allocation:
    feeders: list[Feeder]
    grid_forming_bess: list[str]          # 孤网且 ON_BESS = 1 时的构网储能馈线
    grid_forming_spec: str | list         # 原始配置："all" 或列表
    dg: dict                              # {rho_max, low_loading, unit_MW（None = 取 registry）}
    sha256: str | None
    warnings: list[str] = field(default_factory=list)

    # 兼容旧名：instances = 馈线
    @property
    def instances(self) -> list[Feeder]:
        return self.feeders

    def by_type(self, t: str) -> list[Feeder]:
        return [f for f in self.feeders if f.type_id == t]

    def ids(self, t: str) -> list[str]:
        return [f.instance_id for f in self.by_type(t)]

    def allocate(self, P_type: np.ndarray) -> dict[str, float]:
        """P_type：长度 7（顺序同 TYPES）→ {馈线编号: MW}，并校验守恒与符号。"""
        out: dict[str, float] = {}
        for k, t in enumerate(TYPES):
            fs = self.by_type(t)
            pt = float(P_type[k])
            if not fs:
                if abs(pt) > ALLOC_TOL_MW:
                    raise AllocError(f"类型 {t} 没有馈线（n = 0），但 P = {pt} MW ≠ 0")
                continue
            vals = [pt * f.share for f in fs]
            # 最后一条馈线吸收舍入残差，保证 ΣP 严格守恒
            vals[-1] = pt - sum(vals[:-1])
            if abs(sum(vals) - pt) > ALLOC_TOL_MW:
                raise AllocError(f"类型 {t} 分配不守恒")
            if any(v * pt < 0 and abs(v) > ALLOC_TOL_MW for v in vals):
                raise AllocError(f"类型 {t} 馈线功率与类型 P 符号不一致")
            for f, v in zip(fs, vals):
                out[f.instance_id] = v
        return out

    def to_json(self) -> list[dict]:
        return [{"instance_id": f.instance_id, "type_id": f.type_id, "share": f.share, "rule": f.rule}
                for f in self.feeders]


def type_active_from_batch(bi) -> dict[str, bool]:
    """各类型在参与本步的小时与方式代表段中是否出现过非零 P。"""
    act = {}
    for k, t in enumerate(TYPES):
        a = any(len(g.P) and float(np.abs(g.P[:, k]).max()) > 0 for g in bi.groups)
        a = a or any(abs(float(r["P"][k])) > 0 for r in bi.reps)
        act[t] = a
    return act


def load_allocation(path: str | Path, type_active: dict[str, bool] | None = None) -> Allocation:
    """读 config/allocation.json，校验并生成馈线表。

    type_active：各类型在输入中是否出现过非零 P（type_active_from_batch）；
    n = 0 只允许出现在 P 恒为 0 的类型上。不给时按“全部类型有功率”处理。
    """
    path = Path(path)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise AllocError(f"读取分配表失败：{e}") from e
    return parse_allocation(raw, type_active, sha256=sha256_file(path))


def parse_allocation(raw: dict, type_active: dict[str, bool] | None = None,
                     sha256: str | None = None) -> Allocation:
    if not isinstance(raw, dict):
        raise AllocError("分配表应为 JSON 对象")
    if raw.get("schema") != SCHEMA:
        raise AllocError(f"分配表 schema 应为 {SCHEMA}，实际 {raw.get('schema')!r}")
    unknown = set(raw) - {"schema", "types", "names"} - {k for k in raw if k.startswith("_") or k == "note"}
    if unknown:
        raise AllocError(f"分配表有未知键：{sorted(unknown)}")
    types = raw.get("types")
    if not isinstance(types, dict):
        raise AllocError("分配表缺少 types")
    missing = [t for t in TYPES if t not in types]
    if missing:
        raise AllocError(f"types 缺少类型：{', '.join(missing)}（7 类都要给出）")
    extra = [t for t in types if t not in TYPES and not t.startswith("_")]
    if extra:
        raise AllocError(f"types 有未知类型：{', '.join(extra)}（应为 {', '.join(TYPES)}）")
    names = raw.get("names") or {}
    if not isinstance(names, dict):
        raise AllocError("names 应为 {类型: [馈线编号…]}")
    bad = [t for t in names if t not in TYPES]
    if bad:
        raise AllocError(f"names 有未知类型：{', '.join(bad)}")

    warnings: list[str] = []
    feeders: list[Feeder] = []
    for t in TYPES:
        spec = types[t]
        if not isinstance(spec, dict):
            raise AllocError(f"types.{t} 应为对象")
        allowed = _COMMON_KEYS | _EXTRA_KEYS.get(t, set())
        unk = [k for k in spec if k not in allowed and not k.startswith("_")]
        if unk:
            raise AllocError(f"types.{t} 有未知键：{', '.join(unk)}")
        n = spec.get("n")
        if isinstance(n, bool) or not isinstance(n, int) or n < 0:
            raise AllocError(f"types.{t}.n 应为非负整数：{n!r}")
        if t == "DG" and n > DG_N_MAX:
            raise AllocError(f"types.DG.n 为等效机组数，应为 0–{DG_N_MAX}：{n}")
        active = True if type_active is None else type_active.get(t, True)
        if n == 0:
            if active:
                raise AllocError(f"types.{t}.n = 0，但输入中该类 P 不恒为 0")
            warnings.append(f"类型 {t} 的馈线数 n = 0（输入中该类 P 恒为 0）")
        rule = spec.get("rule", "equal")
        if rule not in RULES:
            raise AllocError(f"types.{t}.rule 应为 {' / '.join(RULES)}：{rule!r}")
        w = spec.get("weights")
        if rule == "equal":
            if w is not None:
                raise AllocError(f"types.{t}：给了 weights 但 rule 不是 weights")
            shares = [1.0 / n] * n if n else []
        else:
            if not isinstance(w, list) or len(w) != n:
                raise AllocError(f"types.{t}.weights 长度应 = n = {n}")
            try:
                shares = [float(x) for x in w]
            except (TypeError, ValueError) as e:
                raise AllocError(f"types.{t}.weights 应为数值：{w}") from e
            if any(not math.isfinite(s) or s < 0 for s in shares):
                raise AllocError(f"types.{t}.weights 各项应 ≥ 0：{w}")
            if n and abs(sum(shares) - 1.0) > SHARE_TOL:
                raise AllocError(f"types.{t}.weights 之和应为 1，实际 {sum(shares)}")
        nm = names.get(t)
        if nm is None:
            ids = [f"{t}-F{j}" for j in range(1, n + 1)]
        else:
            if not isinstance(nm, list) or len(nm) != n or \
                    any(not isinstance(x, str) or not x.strip() for x in nm):
                raise AllocError(f"names.{t} 应为长度 = n = {n} 的非空字符串列表")
            ids = list(nm)
        for iid, s in zip(ids, shares):
            feeders.append(Feeder(iid, t, s, rule))

    seen: set = set()
    for f in feeders:
        if f.instance_id in seen:
            raise AllocError(f"馈线编号重复：{f.instance_id}（names 须全局唯一）")
        seen.add(f.instance_id)

    # 构网储能馈线
    bess_ids = [f.instance_id for f in feeders if f.type_id == "BESS"]
    gf = types["BESS"].get("grid_forming", "all")
    if gf == "all":
        gf_ids = list(bess_ids)
    elif isinstance(gf, list) and gf:
        bad = [x for x in gf if x not in bess_ids]
        if bad:
            raise AllocError(f"types.BESS.grid_forming 中的馈线不是储能馈线：{bad}")
        if len(set(gf)) != len(gf):
            raise AllocError("types.BESS.grid_forming 有重复项")
        gf_ids = [x for x in bess_ids if x in gf]   # 按馈线次序
    else:
        raise AllocError(f"types.BESS.grid_forming 应为 \"all\" 或非空的储能馈线编号列表：{gf!r}")

    # 柴发参数
    dgs = types["DG"]
    dg = {"rho_max": float(dgs.get("rho_max", DG_DEFAULTS["rho_max"])),
          "low_loading": float(dgs.get("low_loading", DG_DEFAULTS["low_loading"])),
          "unit_MW": None if dgs.get("unit_MW") is None else float(dgs["unit_MW"])}
    if not (0 < dg["rho_max"] <= 1.0):
        raise AllocError(f"types.DG.rho_max 应在 (0, 1] 内：{dg['rho_max']}")
    if not (0 <= dg["low_loading"] < 1.0):
        raise AllocError(f"types.DG.low_loading 应在 [0, 1) 内：{dg['low_loading']}")
    if dg["unit_MW"] is not None and not (dg["unit_MW"] > 0):
        raise AllocError(f"types.DG.unit_MW 应 > 0：{dg['unit_MW']}")

    return Allocation(feeders=feeders, grid_forming_bess=gf_ids, grid_forming_spec=gf, dg=dg,
                      sha256=sha256, warnings=warnings)
