"""M2 功率分配表（allocation.v1）：类型总量 → 馈线（N-0）。

输入 `config/allocation.json`（docs/contracts/allocation-input.md）；单字段规则由
`tos/schemas/allocation.v1.schema.json` 校验（v0.8，与 tools/allocation-editor.html 内嵌同一份），
跨字段规则在 parse_allocation 中：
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
from .schemacheck import schema_errors

SCHEMA = "allocation.v1"
SCHEMA_FILE = "allocation.v1.schema.json"     # tos/schemas/；页面 tools/allocation-editor.html 内嵌同一份
SHARE_TOL = 1e-9
ALLOC_TOL_MW = 1e-9
RULES = ("equal", "weights")
DG_N_MAX = 2        # 与 schema 中 types.DG.n 的 maximum 一致

DG_DEFAULTS = {"rho_max": 1.0,       # 已确认
               "low_loading": 0.3}   # 假设值：以厂家数据为准，只标注不报错


class AllocError(ValueError):
    def __init__(self, message: str, locs: list[str] | None = None):
        super().__init__(message)
        self.locs = list(locs or [])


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
                     sha256: str | None = None, schema_backend: str = "auto") -> Allocation:
    """两层校验，与 tools/allocation-editor.html 相同：

    ① 单字段：tos/schemas/allocation.v1.schema.json（schemacheck；全部错误一起报）；
    ② 跨字段（①通过后）：n 写成小数、n = 0 与数据、weights 长度与之和、names 长度与全局唯一、
       grid_forming 指向储能馈线（报第一条）。
    AllocError.locs 为错误的字段位置（如 `types.PV.weights`），供一致性测试与页面定位。
    """
    issues = schema_errors(raw, SCHEMA_FILE, schema_backend)
    if issues:
        raise AllocError("；".join(e.message for e in issues), [e.loc for e in issues])

    def err(loc: str, msg: str):
        return AllocError(msg, [loc])

    types = raw["types"]
    names = raw.get("names") or {}
    warnings: list[str] = []
    feeders: list[Feeder] = []
    explicit: set[str] = set()
    for t in TYPES:
        spec = types[t]
        n = spec["n"]
        if not isinstance(n, int):        # schema 把 1.0 视为整数；分配表要求写成整数
            raise err(f"types.{t}.n", f"types.{t}.n 应为非负整数（不得写成小数）：{n!r}")
        active = True if type_active is None else type_active.get(t, True)
        if n == 0:
            if active:
                raise err(f"types.{t}.n", f"types.{t}.n = 0，但输入中该类 P 不恒为 0")
            warnings.append(f"类型 {t} 的馈线数 n = 0（输入中该类 P 恒为 0）")
        rule = spec.get("rule", "equal")
        if rule == "equal":
            shares = [1.0 / n] * n if n else []
        else:
            w = spec["weights"]
            if len(w) != n:
                raise err(f"types.{t}.weights", f"types.{t}.weights 长度应 = n = {n}，实际 {len(w)}")
            shares = [float(x) for x in w]
            if any(not math.isfinite(x) for x in shares):
                raise err(f"types.{t}.weights", f"types.{t}.weights 各项应为有限数：{w}")
            if n and abs(sum(shares) - 1.0) > SHARE_TOL:
                raise err(f"types.{t}.weights", f"types.{t}.weights 之和应为 1，实际 {sum(shares)!r}")
        nm = names.get(t)
        if nm is None:
            ids = [f"{t}-F{j}" for j in range(1, n + 1)]
        else:
            if len(nm) != n:
                raise err(f"names.{t}", f"names.{t} 应为长度 = n = {n} 的非空字符串列表，实际长度 {len(nm)}")
            ids = list(nm)
            explicit.add(t)
        for iid, s in zip(ids, shares):
            feeders.append(Feeder(iid, t, s, rule))

    first: dict[str, Feeder] = {}
    for f in feeders:
        if f.instance_id in first:
            g = first[f.instance_id]
            t = f.type_id if f.type_id in explicit else g.type_id
            loc = f"names.{t}" if t in explicit else f"types.{f.type_id}.n"
            raise err(loc, f"馈线编号重复：{f.instance_id}（{g.type_id} 与 {f.type_id}；names 须全局唯一，"
                           f"含未给 names 的类型的自动编号 <类型>-F1…Fn）")
        first[f.instance_id] = f

    # 构网储能馈线（schema 已保证为 "all" 或非空、不重复的字符串列表）
    bess_ids = [f.instance_id for f in feeders if f.type_id == "BESS"]
    gf = types["BESS"].get("grid_forming", "all")
    if gf == "all":
        gf_ids = list(bess_ids)
    else:
        bad = [x for x in gf if x not in bess_ids]
        if bad:
            raise err("types.BESS.grid_forming",
                      f"types.BESS.grid_forming 中的馈线不是储能馈线：{bad}（储能馈线：{bess_ids}）")
        gf_ids = [x for x in bess_ids if x in gf]   # 按馈线次序

    # 柴发参数（范围由 schema 校验）
    dgs = types["DG"]
    dg = {"rho_max": float(dgs.get("rho_max", DG_DEFAULTS["rho_max"])),
          "low_loading": float(dgs.get("low_loading", DG_DEFAULTS["low_loading"])),
          "unit_MW": None if dgs.get("unit_MW") is None else float(dgs["unit_MW"])}
    for k in ("rho_max", "low_loading", "unit_MW"):
        if dg[k] is not None and not math.isfinite(dg[k]):
            raise err(f"types.DG.{k}", f"types.DG.{k} 应为有限数：{dg[k]}")

    return Allocation(feeders=feeders, grid_forming_bess=gf_ids, grid_forming_spec=gf, dg=dg,
                      sha256=sha256, warnings=warnings)
