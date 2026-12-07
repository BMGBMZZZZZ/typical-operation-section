"""测试夹具：合成批算目录生成器 + fsm-mg 示例批算产物（合成数据，不能用于工程结论）。"""
from __future__ import annotations

import csv
import gzip
import json
import shutil
from pathlib import Path

import numpy as np
import pytest

from tos.inputs import ON_TYPES, P_COLS, STATE_COLS

DATA = Path(__file__).parent / "data" / "m5_batch"

REGISTRY = {
    "PV": {"rated_MW": 3.0, "source": "nameplate"},
    "WT": {"rated_MW": 2.0, "source": "nameplate"},
    "BESS": {"rated_MW": 2.0, "E_MWh": 8.0, "soc_min": 0.1, "soc_max": 0.95},
    "DG": {"rated_MW": 2.4, "unit_MW": 0.8, "n_units": 3},
    "GRID": {"import_max_MW": 4.0, "export_max_MW": 1.0},
    "LOAD_IMP": {"rated_MW": 2.2, "source": "nameplate"},
    "LOAD_NON": {"rated_MW": 0.5, "source": "nameplate"},
}


def year_data(seed: int = 0, n: int = 8760) -> dict:
    """并网 G|1|1|1|0 的合成全年数据，逐小时 7 个 P 之和严格为 0（6 位小数）。"""
    rng = np.random.default_rng(seed)
    h = np.arange(n)
    pv = np.round(np.clip(3.0 * np.sin((h % 24 - 6) / 12 * np.pi), 0, None) * rng.uniform(0.5, 1, n), 6)
    wt = np.round(rng.uniform(0, 2.0, n), 6)
    li = np.round(-rng.uniform(1.4, 2.1, n), 6)
    ln = np.round(-rng.uniform(0.3, 0.5, n), 6)
    bess = np.round(np.where(h % 24 < 6, -0.5, np.where(h % 24 > 18, 0.8, 0.0)), 6)
    dg = np.zeros(n)
    grid = np.round(-(pv + wt + li + ln + bess + dg), 6)
    return {
        "P_PV": pv, "P_WT": wt, "P_BESS": bess, "P_DG": dg, "P_GRID": grid,
        "P_LOAD_IMP": li, "P_LOAD_NON": ln,
        "STATE": np.array(["G"] * n, dtype=object), "MIXED": np.zeros(n, int),
        "ON_PV": np.ones(n, int), "ON_WT": np.ones(n, int), "ON_BESS": np.ones(n, int),
        "ON_DG": np.zeros(n, int), "SOC": np.full(n, 0.5),
    }


def set_hours(d: dict, hours, state: str, on: tuple, P: dict | None = None, mixed: int = 0, soc=None):
    """把若干小时改成指定状态 / 投运 / 功率（P 给 7 类中的部分，P_GRID 自动补平衡，孤网态需自行保证）。"""
    for h in hours:
        d["STATE"][h] = state
        d["MIXED"][h] = mixed
        for t, v in zip(ON_TYPES, on):
            d[f"ON_{t}"][h] = v
        if P is not None:
            for c in P_COLS:
                d[c][h] = P.get(c, 0.0)
        if soc is not None:
            d["SOC"][h] = soc


def _fmt(v) -> str:
    if isinstance(v, (str, np.str_)):
        return str(v)
    if isinstance(v, (int, np.integer)):
        return str(int(v))
    return f"{float(v):.6f}".rstrip("0").rstrip(".") if float(v) != 0 else "0"


def make_batch(tmp: Path, groups: list[dict], *, checks_passed: bool = True,
               reps: list[dict] | None = None, extra_modes: list[dict] | None = None,
               extra_reps: list[dict] | None = None) -> Path:
    """groups: [{name, scenario_class, windows_h, probability, base_group, data}]；
    modes / reps 由逐小时数据自动推出（时段 = 小时，dt_h = 1），也可直接给 reps；
    extra_modes / extra_reps：追加只在原始段中出现、小时平均后消失的方式。"""
    tmp.mkdir(parents=True, exist_ok=True)
    header = ["hour"]
    for g in groups:
        header += [f"{g['name']}__{c}" for c in P_COLS + STATE_COLS]
    with open(tmp / "p_curves.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        for h in range(8760):
            row = [str(h)]
            for g in groups:
                row += [_fmt(g["data"][c][h]) for c in P_COLS + STATE_COLS]
            w.writerow(row)

    modes, auto_reps = [], []
    for g in groups:
        d = g["data"]
        hrs = range(8760) if g["scenario_class"] == "year" else \
            [h for a, b in g["windows_h"] for h in range(int(a), int(b))]
        seen: dict = {}
        for h in hrs:
            key = (d["STATE"][h],) + tuple(int(d[f"ON_{t}"][h]) for t in ON_TYPES)
            seen.setdefault(key, []).append(h)
        for key, hs in seen.items():
            modes.append({"group": g["name"], "state": key[0], **{f"on_{t}": key[i + 1] for i, t in enumerate(ON_TYPES)},
                          "duration_h": float(len(hs)), "n_segments": len(hs)})
            rows = {}
            for kind, col, sign in (("BESS_DIS_MAX", "P_BESS", 1), ("BESS_CH_MAX", "P_BESS", -1),
                                    ("IMPORT_MAX", "P_GRID", 1), ("EXPORT_MAX", "P_GRID", -1)):
                vals = [sign * d[col][h] for h in hs]
                if max(vals) > 1e-9:
                    best = hs[int(np.argmax(vals))]
                    rows.setdefault(best, []).append(kind)
            if not rows:
                rows[hs[0]] = ["IDLE"]
            for best, kinds in rows.items():
                auto_reps.append({"group": g["name"], "state": key[0],
                                  **{f"on_{t}": key[i + 1] for i, t in enumerate(ON_TYPES)},
                                  "rep_kind": ";".join(kinds), "t_start_h": float(best), "dt_h": 1.0,
                                  **{c: d[c][best] for c in P_COLS}, "SOC": d["SOC"][best], "below_min_dt": 0})
    modes += extra_modes or []
    auto_reps += extra_reps or []
    mode_cols = ["group", "state"] + [f"on_{t}" for t in ON_TYPES] + ["duration_h", "n_segments"]
    with open(tmp / "p_curves_modes.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=mode_cols)
        w.writeheader()
        for m in modes:
            w.writerow({k: _fmt(v) for k, v in m.items()})
    rep_cols = ["group", "state"] + [f"on_{t}" for t in ON_TYPES] + ["rep_kind", "t_start_h", "dt_h"] + \
        list(P_COLS) + ["SOC", "below_min_dt"]
    with open(tmp / "p_curves_mode_reps.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=rep_cols)
        w.writeheader()
        for r in (reps if reps is not None else auto_reps):
            w.writerow({k: _fmt(v) for k, v in r.items()})

    summary = {"p_curves": {
        "file": "p_curves.csv", "rows": 8760, "modes_file": "p_curves_modes.csv",
        "reps_file": "p_curves_mode_reps.csv", "template": "reserve_first__load_following",
        "curtail_split": "pro_rata",
        "sign": "+ delivers into the system, - absorbs; P_BESS discharge +, P_GRID import +, loads -",
        "state_columns": list(STATE_COLS), "registry": REGISTRY, "rep_min_dt_h": None,
        "groups": [{"name": g["name"], "scenario": g.get("scenario", g["name"]),
                    "scenario_class": g["scenario_class"], "base_group": g.get("base_group"),
                    "windows_h": g.get("windows_h", []), "probability": g.get("probability")} for g in groups],
        "checks": {"passed": checks_passed,
                   "items": [{"id": "P1", "desc": "", "passed": checks_passed, "n_fail": 0 if checks_passed else 3}]},
    }}
    (tmp / "batch_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1))
    return tmp


@pytest.fixture(scope="session")
def m5_batch_dir(tmp_path_factory) -> Path:
    """fsm-mg v0.23（main 8b1fffd）示例 batch_p_curves.json 的批算产物（只含第 2 步读取的四个文件）。"""
    d = tmp_path_factory.mktemp("m5_batch")
    for name in ("batch_summary.json", "p_curves_modes.csv", "p_curves_mode_reps.csv"):
        shutil.copy(DATA / name, d / name)
    with gzip.open(DATA / "p_curves.csv.gz", "rb") as fi, open(d / "p_curves.csv", "wb") as fo:
        shutil.copyfileobj(fi, fo)
    return d


def alloc_raw(**over) -> dict:
    """allocation.v1 原始配置：默认每类 1 条馈线（equal），over 覆盖某类的 spec。"""
    types = {t: {"n": 1} for t in ("PV", "WT", "BESS", "DG", "GRID", "LOAD_IMP", "LOAD_NON")}
    for t, spec in over.items():
        types[t] = spec
    return {"schema": "allocation.v1", "types": types}


def write_alloc(path: Path, raw: dict) -> Path:
    path.write_text(json.dumps(raw, ensure_ascii=False))
    return path
