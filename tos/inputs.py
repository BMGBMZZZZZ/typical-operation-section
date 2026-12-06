"""M1 读入与检查：第 1 步（fsm-mg v0.22）批算的 p_curves 产物。

只读四个文件：p_curves.csv、batch_summary.json 的 p_curves 块、p_curves_modes.csv、
p_curves_mode_reps.csv。格式以 fsm-mg docs/step1-design.md §9.5、§9.5.1 为准。

符号沿用 p_curves：正 = 向系统发出，负 = 从系统吸收（P_BESS 放电为正，P_GRID 下网为正，负荷为负）。
"""
from __future__ import annotations

import csv
import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

TYPES = ("PV", "WT", "BESS", "DG", "GRID", "LOAD_IMP", "LOAD_NON")
P_COLS = tuple(f"P_{t}" for t in TYPES)
ON_TYPES = ("PV", "WT", "BESS", "DG")
STATE_COLS = ("STATE", "MIXED", "ON_PV", "ON_WT", "ON_BESS", "ON_DG", "SOC")
STATES = ("G", "I", "D", "B")
HORIZON_H = 8760
REP_KINDS = ("BESS_DIS_MAX", "BESS_CH_MAX", "IMPORT_MAX", "EXPORT_MAX", "IDLE")

# 列下标，便于 P 矩阵取列
IDX = {t: i for i, t in enumerate(TYPES)}


class InputError(ValueError):
    """第 1 步产物不可用（自检不通过、缺字段、数据不自洽）。"""


@dataclass
class Group:
    """一组 p_curves 数据（只含参与本步的小时：year 组全年，window 组只取 windows_h 内）。"""

    name: str
    scenario: str
    scenario_class: str          # year / window
    base_group: str | None
    windows_h: list
    probability: float | None    # 原样，null 不当作 1.0
    order: int                   # groups[] 中的次序（并列时取较早的组）
    hours: np.ndarray            # (n,) int，p_curves 中的小时号
    P: np.ndarray                # (n, 7) MW，列顺序同 TYPES
    state: np.ndarray            # (n,) str
    mixed: np.ndarray            # (n,) int 0/1
    on: np.ndarray               # (n, 4) int 0/1，列顺序同 ON_TYPES
    soc: np.ndarray              # (n,) float

    def stratum_keys(self) -> list[str]:
        return [stratum_key(s, o) for s, o in zip(self.state, self.on)]


@dataclass
class BatchInput:
    batch_dir: Path
    pc: dict                      # batch_summary.json 的 p_curves 块
    groups: list[Group]
    registry: dict
    modes: list[dict]
    reps: list[dict]
    sha256: dict
    max_abs_row_sum_mw: float     # 参与本步的小时中，7 个 P 之和的最大绝对值（读回值）
    warnings: list[str] = field(default_factory=list)

    def group(self, name: str) -> Group:
        for g in self.groups:
            if g.name == name:
                return g
        raise KeyError(name)


def stratum_key(state: str, on) -> str:
    """分层键 stratum = (STATE, ON_PV, ON_WT, ON_BESS, ON_DG)，写成 'G|1|1|1|0'。"""
    return "|".join([str(state)] + [str(int(x)) for x in on])


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _require(d: dict, keys, where: str) -> None:
    missing = [k for k in keys if k not in d]
    if missing:
        raise InputError(f"{where} 缺少字段：{', '.join(missing)}")


def load_batch(batch_dir: str | Path, row_sum_tol_mw: float = 4e-6) -> BatchInput:
    batch_dir = Path(batch_dir)
    summary_path = batch_dir / "batch_summary.json"
    if not summary_path.exists():
        raise InputError(f"找不到 {summary_path}")
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    pc = summary.get("p_curves")
    if not isinstance(pc, dict):
        raise InputError("batch_summary.json 没有 p_curves 块（batch.json 未开启 p_curves）")

    # 1. 第 1 步自检：不通过即停
    _require(pc, ("checks",), "p_curves")
    checks = pc["checks"]
    if not checks.get("passed", False):
        bad = [f"{it.get('id')}({it.get('n_fail')})" for it in checks.get("items", []) if not it.get("passed")]
        raise InputError("第 1 步自检 p_curves.checks.passed = false，产物不得使用；不通过项：" + ", ".join(bad))

    _require(pc, ("groups", "registry", "modes_file", "reps_file", "state_columns",
                  "template", "curtail_split", "sign"), "p_curves")
    if list(pc["state_columns"]) != list(STATE_COLS):
        raise InputError(f"state_columns 与约定不一致：{pc['state_columns']}")
    registry = pc["registry"]
    _require(registry, TYPES, "p_curves.registry")
    _require(registry["BESS"], ("rated_MW", "E_MWh", "soc_min", "soc_max"), "registry.BESS")
    _require(registry["DG"], ("rated_MW", "unit_MW", "n_units"), "registry.DG")
    _require(registry["GRID"], ("import_max_MW", "export_max_MW"), "registry.GRID")
    for t in ("PV", "WT", "LOAD_IMP", "LOAD_NON"):
        _require(registry[t], ("rated_MW",), f"registry.{t}")

    # 2. p_curves.csv
    pfile = batch_dir / pc.get("file", "p_curves.csv")
    if not pfile.exists():
        raise InputError(f"找不到 {pfile}")
    with open(pfile, newline="", encoding="utf-8") as f:
        reader = csv.reader(f)
        header = next(reader)
        rows = list(reader)
    col = {c: i for i, c in enumerate(header)}
    if header[0] != "hour":
        raise InputError("p_curves.csv 第一列应为 hour")
    if len(rows) != HORIZON_H:
        raise InputError(f"p_curves.csv 应有 {HORIZON_H} 行，实际 {len(rows)}")
    hour_col = np.array([int(float(r[0])) for r in rows])
    if not np.array_equal(hour_col, np.arange(HORIZON_H)):
        raise InputError("p_curves.csv 的 hour 列不是 0…8759 连续")

    groups: list[Group] = []
    max_abs = 0.0
    names = set()
    for order, gm in enumerate(pc["groups"]):
        _require(gm, ("name", "scenario", "scenario_class", "base_group", "windows_h", "probability"),
                 f"p_curves.groups[{order}]")
        name = gm["name"]
        if name in names:
            raise InputError(f"组名重复：{name}")
        names.add(name)
        cls = gm["scenario_class"]
        if cls not in ("year", "window"):
            raise InputError(f"组 {name} 的 scenario_class 非法：{cls}")
        cols = [f"{name}__{c}" for c in P_COLS + STATE_COLS]
        miss = [c for c in cols if c not in col]
        if miss:
            raise InputError(f"p_curves.csv 缺列：{', '.join(miss[:5])}")
        hours = _group_hours(name, cls, gm["windows_h"])

        P = np.array([[float(rows[h][col[f"{name}__{c}"]]) for c in P_COLS] for h in hours], dtype=float)
        state = np.array([rows[h][col[f"{name}__STATE"]] for h in hours])
        mixed = np.array([int(float(rows[h][col[f"{name}__MIXED"]])) for h in hours])
        on = np.array([[int(float(rows[h][col[f"{name}__ON_{t}"]])) for t in ON_TYPES] for h in hours])
        soc = np.array([float(rows[h][col[f"{name}__SOC"]]) for h in hours])

        bad_state = sorted(set(state.tolist()) - set(STATES))
        if bad_state:
            raise InputError(f"组 {name} STATE 非法取值：{bad_state}")
        if not set(np.unique(mixed)) <= {0, 1} or not set(np.unique(on)) <= {0, 1}:
            raise InputError(f"组 {name} MIXED / ON_* 不全是 0/1")

        # 3. 逐行核对 7 个 P 之和
        rs = np.abs(P.sum(axis=1))
        if rs.size:
            imax = int(np.argmax(rs))
            max_abs = max(max_abs, float(rs[imax]))
            if rs[imax] > row_sum_tol_mw:
                nbad = int((rs > row_sum_tol_mw).sum())
                raise InputError(f"组 {name} 有 {nbad} 个小时 7 个 P 之和超过 {row_sum_tol_mw} MW，"
                                 f"最大 {rs[imax]:.3e}（hour {int(hours[imax])}）")

        groups.append(Group(name=name, scenario=gm["scenario"], scenario_class=cls,
                            base_group=gm["base_group"], windows_h=gm["windows_h"],
                            probability=gm["probability"], order=order, hours=hours, P=P,
                            state=state, mixed=mixed, on=on, soc=soc))

    # 4. 运行方式清单与代表时段
    modes_path = batch_dir / pc["modes_file"]
    reps_path = batch_dir / pc["reps_file"]
    for p in (modes_path, reps_path):
        if not p.exists():
            raise InputError(f"找不到 {p}")
    modes = _read_modes(modes_path, names)
    reps = _read_reps(reps_path, modes, row_sum_tol_mw)

    sha = {
        "batch_summary_sha256": sha256_file(summary_path),
        "p_curves_sha256": sha256_file(pfile),
        "modes_sha256": sha256_file(modes_path),
        "mode_reps_sha256": sha256_file(reps_path),
    }
    bi = BatchInput(batch_dir=batch_dir, pc=pc, groups=groups, registry=registry,
                    modes=modes, reps=reps, sha256=sha, max_abs_row_sum_mw=max_abs)
    for r in reps:
        if r["below_min_dt"] == 1:
            bi.warnings.append(f"代表段 below_min_dt = 1：{r['group']} {r['stratum']} {r['rep_kind']} "
                               f"t_start_h={r['t_start_h']} dt_h={r['dt_h']}")
    return bi


def _group_hours(name: str, cls: str, windows_h) -> np.ndarray:
    if cls == "year":
        if windows_h:
            raise InputError(f"year 组 {name} 的 windows_h 应为 []")
        return np.arange(HORIZON_H)
    if not windows_h:
        raise InputError(f"window 组 {name} 没有 windows_h")
    hs: list[int] = []
    for w in windows_h:
        h0, h1 = float(w[0]), float(w[1])
        if h0 != int(h0) or h1 != int(h1) or not (0 <= h0 < h1 <= HORIZON_H):
            raise InputError(f"组 {name} 的窗口非法：{w}")
        hs.extend(range(int(h0), int(h1)))
    if len(set(hs)) != len(hs):
        raise InputError(f"组 {name} 的窗口重叠")
    return np.array(sorted(hs))


def _on_tuple(r: dict) -> tuple:
    return tuple(int(float(r[f"on_{t}"])) for t in ON_TYPES)


def _read_modes(path: Path, names: set) -> list[dict]:
    out = []
    with open(path, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["group"] not in names:
                raise InputError(f"{path.name} 中的组 {r['group']} 不在 groups[] 中")
            on = _on_tuple(r)
            out.append({"group": r["group"], "state": r["state"], "on": on,
                        "stratum": stratum_key(r["state"], on),
                        "duration_h": float(r["duration_h"]), "n_segments": int(float(r["n_segments"]))})
    return out


def _read_reps(path: Path, modes: list[dict], tol: float) -> list[dict]:
    keys = {(m["group"], m["stratum"]) for m in modes}
    out = []
    with open(path, newline="", encoding="utf-8") as f:
        for i, r in enumerate(csv.DictReader(f)):
            on = _on_tuple(r)
            key = (r["group"], stratum_key(r["state"], on))
            if key not in keys:
                raise InputError(f"{path.name} 第 {i + 2} 行的方式不在 p_curves_modes.csv 中：{key}")
            kinds = r["rep_kind"].split(";")
            if any(k not in REP_KINDS for k in kinds):
                raise InputError(f"{path.name} 第 {i + 2} 行 rep_kind 非法：{r['rep_kind']}")
            P = np.array([float(r[c]) for c in P_COLS])
            if abs(P.sum()) > tol:
                raise InputError(f"{path.name} 第 {i + 2} 行 7 个 P 之和 {P.sum():.3e} 超过 {tol} MW")
            out.append({"group": r["group"], "state": r["state"], "on": on, "stratum": key[1],
                        "rep_kind": r["rep_kind"], "criteria": kinds,
                        "t_start_h": float(r["t_start_h"]), "dt_h": float(r["dt_h"]),
                        "P": P, "SOC": float(r["SOC"]), "below_min_dt": int(float(r["below_min_dt"]))})
    return out
