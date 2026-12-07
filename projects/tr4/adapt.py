"""TR4 第 2 步输入适配：把第 1 步两份交付（delivery/、delivery_day/）改造成 tos 的一个标准批算目录。

用法（在仓库根目录）：
    python projects/tr4/adapt.py --config projects/tr4/adapt_config.json --out projects/tr4/input

输入（只读，见 source/SHA256SUMS）：
    source/delivery/、source/delivery_day/：fsm-mg 批算的 p_curves 产物各 4 个文件
    （p_curves.csv、p_curves_modes.csv、p_curves_mode_reps.csv、batch_summary.json），
    格式见 fsm-mg docs/step1-design.md §9.5、§9.5.1。
输出（tos 标准输入，docs/contracts/p-curves-input.md）：
    <out>/p_curves.csv、p_curves_modes.csv、p_curves_mode_reps.csv、batch_summary.json，
    以及 adapt_report.json（逐项校核、改写明细、上游与适配后摘要）。

处理（参数见 adapt_config.json）：
  1. 核对上游：p_columns_sha256 重算 = 配置值；checks.passed = true。
  2. 合并：全年组（Y0001、Y0010）取 delivery/；delivery_day/ 的全年组须与之逐值相同（不重复计入）。
     两份交付的事件组按 rename 改名（上游固定组名 WORST_EVENT / MAX_IMPORT_EVENT 不反映内容）。
  2b. 子窗口组（sub_windows，用户确认 v0.2）：从已有事件组截取“孤网、储能与电网 P = 0”的连续小时作新的
     window 组（窗口外复制基准组），配一行 IDLE 代表段（弃光 = 可发 − 实际最大的小时，可发取第 1 步 profiles），
     使 tos 的方式补充出一张“储能满充 + 光伏限功率”断面（tos 极值判据不含弃光）。
  3. 并网柴发小出力改写（grid_dg_to_bess，用户确认 Q1 = A）：STATE = G 的小时与方式代表段，
     P_BESS += P_DG，P_DG = 0，ON_DG = 0；方式清单中 G + 柴发方式并入同投运的无柴发方式
     （时长、段数相加）；代表段按 fsm-mg 选段规则（指标最大 → 时长较长 → 较早）重选。
     全年组改写后只剩一种方式时 MIXED 全部置 0（只对全年组：其 MIXED 只来自柴发投退）。
     事件组窗口外的行复制改写后的基准组行（窗口外本与基准组相同，程序也不读）。
  4. 柴发登记（用户确认 Q2）：registry.DG 改为可用装机 1 套：rated_MW = 27、unit_MW = 1.0、n_units = 27。
  5. 写 batch_summary.json 的 p_curves 块：groups 改名，registry.DG 改写，checks 为本脚本对适配后
     数据的复核（A1–A9），p_columns_sha256 按适配后数据重算；上游原值写入 p_curves.adapted。

假设与适用范围：
  - SOC 不重算：并网柴发小时 SOC = 0.30（孤网预留线），改写后储能多放 ≤ 0.99 MWh/h，
    合计 Y0001 13.1 MWh、Y0010 15.1 MWh（≤ 0.04 SOC 量级，分散在 18–20 个小时），SOC 列保留上游值。
  - 只适用于本项目（全年组均为并网 G、无风电、并网柴发出力 ≤ grid_dg_max_MW）；数据改版时须重跑并核对报告。
  - 不改 tos 程序，不改上游文件。
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import sys
from decimal import Decimal
from pathlib import Path

ELEMENTS = ["P_PV", "P_WT", "P_BESS", "P_DG", "P_GRID", "P_LOAD_IMP", "P_LOAD_NON"]
STATE_COLS = ["STATE", "MIXED", "ON_PV", "ON_WT", "ON_BESS", "ON_DG", "SOC"]
KIND_ORDER = ["BESS_DIS_MAX", "BESS_CH_MAX", "IMPORT_MAX", "EXPORT_MAX"]
# 代表段指标：(列, 方向)。值 = 方向 × P，越大越优
KIND_METRIC = {"BESS_DIS_MAX": ("P_BESS", 1), "BESS_CH_MAX": ("P_BESS", -1),
               "IMPORT_MAX": ("P_GRID", 1), "EXPORT_MAX": ("P_GRID", -1)}
ACTIVE_EPS = 1e-9   # 同 fsm-mg §9.5.1 生效门槛
TOL_P = 1e-6        # 同 fsm-mg 自检 P5 / P8


def sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def fmt(x: Decimal) -> str:
    """与上游一致的数值写法：最多 6 位小数，去掉尾随 0，-0 写 0。"""
    s = f"{x.quantize(Decimal('0.000001')):f}"
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def p_columns_sha256(header: list[str], rows: list[dict], groups: list[str]) -> str:
    """fsm-mg pcurves.py 的 P 列投影摘要（hour + 各组 7 个 P 列，csv.writer 写出）。"""
    keep = ["hour"] + [f"{g}__{e}" for g in groups for e in ELEMENTS]
    buf = io.StringIO(newline="")
    w = csv.writer(buf)
    w.writerow(keep)
    for r in rows:
        w.writerow([r[k] for k in keep])
    return hashlib.sha256(buf.getvalue().encode("utf-8")).hexdigest()


def read_csv(p: Path) -> tuple[list[str], list[dict]]:
    with open(p, newline="", encoding="utf-8") as f:
        rd = csv.DictReader(f)
        return list(rd.fieldnames), list(rd)


def write_csv(p: Path, header: list[str], rows: list[dict]) -> None:
    with open(p, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=header, lineterminator="\r\n")
        w.writeheader()
        w.writerows(rows)


class Checks:
    def __init__(self):
        self.items = []

    def add(self, cid: str, desc: str, bad: list):
        self.items.append({"id": cid, "desc": desc, "passed": not bad, "n_fail": len(bad), "first": bad[:5]})

    @property
    def passed(self) -> bool:
        return all(i["passed"] for i in self.items)


def in_window(h: int, windows) -> bool:
    return any(a <= h < b for a, b in windows)


def to_bess(r: dict, prefix: str = "") -> bool:
    """G 态柴发出力并入储能：P_BESS += P_DG，P_DG = 0，ON_DG = 0。返回是否改动。"""
    kb, kd, ko = prefix + "P_BESS", prefix + "P_DG", prefix + ("ON_DG" if prefix else "on_DG")
    if Decimal(r[kd]) == 0 and r[ko] in ("0", "0.0"):
        return False
    r[kb] = fmt(Decimal(r[kb]) + Decimal(r[kd]))
    r[kd] = "0"
    r[ko] = "0"
    return True


def mode_key(r: dict) -> tuple:
    return (r["group"], r["state"], r["on_PV"], r["on_WT"], r["on_BESS"], r["on_DG"])


def better(a: dict, b: dict | None, kind: str) -> bool:
    """fsm-mg 选段规则：指标大 → 时长长 → 较早。a 是否优于 b。"""
    if b is None:
        return True
    col, d = KIND_METRIC[kind]
    va, vb = d * float(a[col]), d * float(b[col])
    if abs(va - vb) > ACTIVE_EPS:
        return va > vb
    if abs(float(a["dt_h"]) - float(b["dt_h"])) > 1e-12:
        return float(a["dt_h"]) > float(b["dt_h"])
    return float(a["t_start_h"]) < float(b["t_start_h"])


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--config", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    cfg_path = Path(a.config).resolve()
    base = cfg_path.parent
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    ck = Checks()
    report = {"config": cfg_path.name, "upstream": cfg["upstream"], "sources": [], "rewrites": {}}

    # ---------- 1 读上游并核对 ----------
    src = []
    bad_sha, bad_chk = [], []
    for s in cfg["sources"]:
        d = base / s["dir"]
        summ = json.loads((d / "batch_summary.json").read_text(encoding="utf-8"))
        pc = summ["p_curves"]
        header, rows = read_csv(d / "p_curves.csv")
        _, modes = read_csv(d / "p_curves_modes.csv")
        _, reps = read_csv(d / "p_curves_mode_reps.csv")
        gnames = [g["name"] for g in pc["groups"]]
        sha = p_columns_sha256(header, rows, gnames)
        if sha != s["p_columns_sha256"] or sha != pc["checks"]["p_columns_sha256"]:
            bad_sha.append({"dir": s["dir"], "recomputed": sha, "expected": s["p_columns_sha256"]})
        if not pc["checks"]["passed"]:
            bad_chk.append({"dir": s["dir"]})
        src.append({"cfg": s, "pc": pc, "header": header, "rows": rows, "modes": modes, "reps": reps})
        report["sources"].append({"dir": s["dir"], "p_columns_sha256": sha,
                                  "files_sha256": {f: sha256_file(d / f) for f in
                                                   ("batch_summary.json", "p_curves.csv", "p_curves_modes.csv",
                                                    "p_curves_mode_reps.csv")}})
    ck.add("A1", "upstream p_columns_sha256 recomputed = config value = batch_summary value", bad_sha)
    ck.add("A2", "upstream checks.passed (P1-P8) = true", bad_chk)

    # ---------- 2 合并 ----------
    prim = next(x for x in src if x["cfg"]["take_year_groups"])
    year_groups = [g for g in prim["pc"]["groups"] if g["scenario_class"] == "year"]
    year_names = [g["name"] for g in year_groups]
    bad = []
    for x in src:
        if x is prim:
            continue
        for g in x["pc"]["groups"]:
            if g["scenario_class"] != "year":
                continue
            if g["name"] not in year_names:
                bad.append({"dir": x["cfg"]["dir"], "group": g["name"], "why": "year group not in primary"})
                continue
            cols = [f"{g['name']}__{c}" for c in ELEMENTS + STATE_COLS]
            for r0, r1 in zip(prim["rows"], x["rows"]):
                if any(r0[c] != r1[c] for c in cols):
                    bad.append({"dir": x["cfg"]["dir"], "group": g["name"], "hour": r0["hour"]})
                    break
    ck.add("A3", "year groups of every other delivery equal the primary delivery value by value (not counted twice)", bad)

    # 组表：全年组 + 各交付的事件组（改名）
    groups = [dict(g, source={"dir": prim["cfg"]["dir"], "group": g["name"]}) for g in year_groups]
    gsrc = {g["name"]: (prim, g["name"]) for g in year_groups}
    for x in src:
        for g in x["pc"]["groups"]:
            if g["scenario_class"] == "year":
                continue
            new = x["cfg"]["rename"].get(g["name"], g["name"])
            if new in gsrc:
                raise SystemExit(f"组名冲突：{new}")
            groups.append(dict(g, name=new, source={"dir": x["cfg"]["dir"], "group": g["name"]}))
            gsrc[new] = (x, g["name"])
    gnames = [g["name"] for g in groups]

    # 事件组窗口外的行应与基准组相同（只记录，程序不读窗口外）
    bad = []
    for g in groups:
        if g["scenario_class"] != "window":
            continue
        x, old = gsrc[g["name"]]
        bg = g["base_group"]
        for r in x["rows"]:
            h = int(r["hour"])
            if in_window(h, g["windows_h"]):
                continue
            if any(r[f"{old}__{c}"] != r[f"{bg}__{c}"] for c in ELEMENTS + STATE_COLS):
                bad.append({"group": g["name"], "hour": h})
    ck.add("A4", "event groups outside windows_h equal their base group (upstream data)", bad)

    # 合并 p_curves 行
    header = ["hour"] + [f"{g}__{c}" for g in gnames for c in ELEMENTS + STATE_COLS]
    rows = []
    for i in range(len(prim["rows"])):
        r = {"hour": prim["rows"][i]["hour"]}
        for g in gnames:
            x, old = gsrc[g]
            for c in ELEMENTS + STATE_COLS:
                r[f"{g}__{c}"] = x["rows"][i][f"{old}__{c}"]
        rows.append(r)

    modes, reps = [], []
    for g in gnames:
        x, old = gsrc[g]
        modes += [dict(m, group=g) for m in x["modes"] if m["group"] == old]
        reps += [dict(m, group=g) for m in x["reps"] if m["group"] == old]
    mode_header = list(src[0]["modes"][0].keys())
    rep_header = list(src[0]["reps"][0].keys())

    # ---------- 2b 子窗口组（sub_windows）：储能空闲时段的弃光最大断面 ----------
    # tos 的 6 个极值判据不含弃光 / 可发功率，储能 P = 0 的“满充 + 光伏限功率”时段选不出来。
    # 从已有事件组截一段（全部为同一孤网方式、储能与电网 P = 0）作新的 window 组，配一行 IDLE 代表段
    # （取弃光 = 可发 − 实际最大的小时，并列取较早），由 tos 的方式补充出一张断面。只用 p_curves 的真实小时值。
    report["sub_windows"] = []
    bad = []
    for sw in cfg.get("sub_windows", []):
        fg = next(g for g in groups if g["name"] == sw["from_group"])
        a0, a1 = int(sw["window_h"][0]), int(sw["window_h"][1])
        if not any(w0 <= a0 and a1 <= w1 for w0, w1 in fg["windows_h"]):
            raise SystemExit(f"子窗口 {sw['name']} 不在 {fg['name']} 的窗口内")
        with open(base / sw["pv_avail_profile"], newline="", encoding="utf-8") as f:
            avail = [float(r["pv_mw"]) for r in csv.DictReader(f)]
        hs = list(range(a0, a1))
        fn = fg["name"]
        key0 = None
        for h in hs:
            r = rows[h]
            key = (r[f"{fn}__STATE"],) + tuple(r[f"{fn}__ON_{t}"] for t in ("PV", "WT", "BESS", "DG"))
            key0 = key0 or key
            if (key != key0 or r[f"{fn}__MIXED"] != "0" or key[0] not in ("I", "B")
                    or abs(float(r[f"{fn}__P_BESS"])) > ACTIVE_EPS or abs(float(r[f"{fn}__P_GRID"])) > ACTIVE_EPS):
                bad.append({"sub_window": sw["name"], "hour": h, "why": "not one pure island mode with BESS / GRID idle"})
        best = min(hs, key=lambda h: (-(avail[h] - float(rows[h][f"{fn}__P_PV"])), h))
        name = sw["name"]
        groups.append({**{k: v for k, v in fg.items() if k not in ("name", "windows_h", "window_h", "rule", "source")},
                       "name": name, "window_h": [float(a0), float(a1)], "windows_h": [[float(a0), float(a1)]],
                       "rule": "derived by projects/tr4/adapt.py: island hours with BESS and GRID idle; "
                               "IDLE rep = hour of max PV curtailment (P_PV_avail - P_PV), earliest on tie",
                       "source": {**fg["source"], "derived_from": fn}})
        gnames.append(name)
        header += [f"{name}__{c}" for c in ELEMENTS + STATE_COLS]
        for r in rows:
            for c in ELEMENTS + STATE_COLS:   # 窗口外由 3e 复制基准组
                r[f"{name}__{c}"] = r[f"{fn}__{c}"]
        rb = rows[best]
        st = dict(zip(("state", "on_PV", "on_WT", "on_BESS", "on_DG"), key0))
        modes.append({"group": name, **st, "duration_h": fmt(Decimal(a1 - a0)), "n_segments": str(a1 - a0),
                      "rep_t_start_h": f"{best:.1f}", "rep_dt_h": "1.0",
                      **{f"rep_{e}": rb[f"{fn}__{e}"] for e in ELEMENTS}, "rep_SOC": rb[f"{fn}__SOC"]})
        reps.append({"group": name, **st, "rep_kind": "IDLE", "t_start_h": f"{best:.1f}", "dt_h": "1.0",
                     **{e: rb[f"{fn}__{e}"] for e in ELEMENTS}, "SOC": rb[f"{fn}__SOC"], "below_min_dt": "0"})
        report["sub_windows"].append({"name": name, "from_group": fn, "window_h": [a0, a1], "rep_hour": best,
                                      "P_PV_MW": float(rb[f"{fn}__P_PV"]), "P_PV_avail_MW": avail[best],
                                      "curtail_MW": round(avail[best] - float(rb[f"{fn}__P_PV"]), 6)})
    ck.add("A10", "sub_windows: inside a source window; one pure I/B mode; P_BESS = P_GRID = 0 (IDLE rep legitimate)", bad)

    # ---------- 3 并网柴发小出力 → 储能 ----------
    if cfg["grid_dg_to_bess"]:
        gdict = {g["name"]: g for g in groups}
        # 3a 逐时
        for g in gnames:
            changed, sum_dg = [], Decimal(0)
            for r in rows:
                if r[f"{g}__STATE"] != "G":
                    continue
                h = int(r["hour"])
                if gdict[g]["scenario_class"] == "window" and not in_window(h, gdict[g]["windows_h"]):
                    continue  # 窗口外另行复制
                dg = Decimal(r[f"{g}__P_DG"])
                if to_bess(r, f"{g}__"):
                    changed.append(h)
                    sum_dg += dg
            report["rewrites"][g] = {"hours": changed, "sum_P_DG_MWh": float(sum_dg)}
        # 3b 方式清单：G + 柴发并入 G 无柴发
        merged = []
        idx = {mode_key(m): m for m in modes}
        new_modes = []
        for m in modes:
            if m["state"] == "G" and m["on_DG"] == "1":
                tgt_key = mode_key(dict(m, on_DG="0"))
                tgt = idx.get(tgt_key)
                if tgt is None:
                    m = dict(m, on_DG="0")
                    idx[tgt_key] = m
                    new_modes.append(m)
                else:
                    tgt["duration_h"] = fmt(Decimal(tgt["duration_h"]) + Decimal(m["duration_h"]))
                    tgt["n_segments"] = str(int(tgt["n_segments"]) + int(m["n_segments"]))
                merged.append({"group": m["group"], "duration_h": m["duration_h"], "n_segments": m["n_segments"]})
            else:
                new_modes.append(m)
        modes = new_modes
        report["merged_modes"] = merged
        # 3c 代表段：改写后按 fsm-mg 规则重选
        bad = []
        cand: dict[tuple, dict[str, dict]] = {}
        order: list[tuple] = []
        for rp in reps:
            moved = rp["state"] == "G" and rp["on_DG"] == "1"
            rp = dict(rp)
            if moved:
                to_bess(rp)
            key = mode_key(rp)
            if key not in cand:
                cand[key] = {}
                order.append(key)
            if moved:
                kinds = [k for k in KIND_ORDER
                         if KIND_METRIC[k][1] * float(rp[KIND_METRIC[k][0]]) > ACTIVE_EPS]
            else:
                kinds = [k for k in rp["rep_kind"].split(";") if k != "IDLE"]
            for k in kinds:
                if better(rp, cand[key].get(k), k):
                    cand[key][k] = rp
        # 断言：被并入方式没有代表的方向，改写后其段值不超过 grid_dg_max_MW，不会胜出
        for key, byk in cand.items():
            if key[1] == "G" and "BESS_DIS_MAX" in byk:
                if float(byk["BESS_DIS_MAX"]["P_BESS"]) <= cfg["grid_dg_max_MW"] + ACTIVE_EPS:
                    bad.append({"mode": list(key), "why": "BESS_DIS_MAX not above grid_dg_max_MW"})
        new_reps = []
        for key in order:
            byk = cand[key]
            segs: list[dict] = []
            for k in KIND_ORDER:
                if k not in byk:
                    continue
                s = byk[k]
                hit = next((t for t in segs if t["t_start_h"] == s["t_start_h"] and t["dt_h"] == s["dt_h"]), None)
                if hit is None:
                    segs.append(dict(s, rep_kind=k))
                else:
                    hit["rep_kind"] += ";" + k
            if not segs:  # 都不生效：沿用原 IDLE 行
                segs = [next(r for r in reps if mode_key(r) == key)]
            new_reps += segs
        reps = new_reps
        ck.add("A5", "re-selected reps: merged-mode segments cannot win kinds they never had (bound grid_dg_max_MW)", bad)

        # 3d MIXED：全年组改写后只剩一种方式 → MIXED 置 0
        for g in groups:
            if g["scenario_class"] != "year":
                continue
            n_modes = sum(1 for m in modes if m["group"] == g["name"])
            n0 = 0
            if n_modes == 1:
                for r in rows:
                    if r[f"{g['name']}__MIXED"] != "0":
                        r[f"{g['name']}__MIXED"] = "0"
                        n0 += 1
            report["rewrites"][g["name"]]["mixed_cleared"] = n0
        # 3e 事件组窗口外：复制改写后的基准组行
        for g in groups:
            if g["scenario_class"] != "window":
                continue
            for r in rows:
                if not in_window(int(r["hour"]), g["windows_h"]):
                    for c in ELEMENTS + STATE_COLS:
                        r[f"{g['name']}__{c}"] = r[f"{g['base_group']}__{c}"]

    # ---------- 4 柴发登记 ----------
    dgc = cfg["dg"]
    unit_MW = dgc["unit_MVA"] * dgc["pf"]
    n_per_set = round(dgc["set_MVA"] / dgc["unit_MVA"])
    n_avail = n_per_set * dgc["sets_duty"]
    registry = json.loads(json.dumps(prim["pc"]["registry"]))
    registry["DG"] = {"rated_MW": round(n_avail * unit_MW, 9), "unit_MW": round(unit_MW, 9), "n_units": n_avail,
                      "source": f"adapted: {dgc['sets_duty']} duty + {dgc['sets_standby']} standby set(s) of "
                                f"{dgc['set_MVA']} MVA = {n_per_set} x {dgc['unit_MVA']} MVA @ PF {dgc['pf']}; "
                                f"available = duty sets only",
                      "upstream": prim["pc"]["registry"]["DG"]}

    # ---------- 5 复核适配后数据（对应 fsm-mg P1–P8 中与改写相关的项）----------
    gdict = {g["name"]: g for g in groups}

    def participating(g):
        for r in rows:
            h = int(r["hour"])
            if gdict[g]["scenario_class"] == "year" or in_window(h, gdict[g]["windows_h"]):
                yield r

    bad = []
    for g in gnames:
        for r in rows:
            s = sum(Decimal(r[f"{g}__{e}"]) for e in ELEMENTS)
            if abs(s) > Decimal("4e-6"):
                bad.append({"group": g, "hour": r["hour"], "sum": float(s)})
    ck.add("A6", "p_curves.csv: |sum of the 7 P| <= 4e-6 MW on every row, every group (read-back tolerance)", bad)
    bad = []
    for g in gnames:
        for r in participating(g):
            if r[f"{g}__STATE"] == "G" and (Decimal(r[f"{g}__P_DG"]) != 0 or r[f"{g}__ON_DG"] != "0"):
                bad.append({"group": g, "hour": r["hour"]})
            if abs(float(r[f"{g}__P_BESS"])) > registry["BESS"]["rated_MW"] + 1e-9:
                bad.append({"group": g, "hour": r["hour"], "why": "|P_BESS| > rated"})
            if float(r[f"{g}__P_DG"]) > registry["DG"]["rated_MW"] + 1e-9:
                bad.append({"group": g, "hour": r["hour"], "why": "P_DG > available"})
            if r[f"{g}__STATE"] in ("I", "B") and r[f"{g}__MIXED"] == "0" and abs(float(r[f"{g}__P_GRID"])) > TOL_P:
                bad.append({"group": g, "hour": r["hour"], "why": "P3"})
    ck.add("A7", "participating hours: G has no DG; |P_BESS| <= rated; P_DG <= available; I/B pure hours P_GRID = 0", bad)
    bad = []
    for g in groups:
        want = 8760.0 if g["scenario_class"] == "year" else sum(b - a for a, b in g["windows_h"])
        got = sum(float(m["duration_h"]) for m in modes if m["group"] == g["name"])
        if abs(got - want) > 1e-6:
            bad.append({"group": g["name"], "sum_duration_h": got, "expected_h": want})
        if any(m["state"] == "G" and m["on_DG"] == "1" for m in modes if m["group"] == g["name"]):
            bad.append({"group": g["name"], "why": "G + DG mode left"})
    ck.add("A8", "p_curves_modes.csv: sum of duration_h = 8760 / window hours per group (P4); no G + DG mode", bad)
    bad = []
    mk = {mode_key(m) for m in modes}
    rk = {mode_key(r) for r in reps}
    bad += [{"mode": list(k), "why": "no representative"} for k in sorted(mk - rk)]
    bad += [{"mode": list(k), "why": "not in modes"} for k in sorted(rk - mk)]
    for r in reps:
        s = sum(Decimal(r[e]) for e in ELEMENTS)
        if abs(s) > Decimal(str(TOL_P)):
            bad.append({"mode": list(mode_key(r)), "sum": float(s)})
        for k in r["rep_kind"].split(";"):
            if k in KIND_METRIC and not KIND_METRIC[k][1] * float(r[KIND_METRIC[k][0]]) > 0:
                bad.append({"mode": list(mode_key(r)), "why": f"{k} direction"})
    ck.add("A9", "p_curves_mode_reps.csv: one-to-one with modes (P7), |sum of 7 P| <= 1e-6 (P8), kinds in direction", bad)

    # ---------- 写出 ----------
    write_csv(out / "p_curves.csv", header, rows)
    write_csv(out / "p_curves_modes.csv", mode_header, modes)
    write_csv(out / "p_curves_mode_reps.csv", rep_header, reps)
    pc = {k: v for k, v in prim["pc"].items() if k not in ("groups", "registry", "checks", "columns")}
    pc.update({"file": "p_curves.csv", "rows": len(rows), "columns": len(header),
               "groups": groups, "registry": registry,
               "max_abs_row_sum_mw": max(abs(sum(float(r[f"{g}__{e}"]) for e in ELEMENTS))
                                         for r in rows for g in gnames),
               "checks": {"passed": ck.passed, "items": ck.items,
                          "p_columns_sha256": p_columns_sha256(header, rows, gnames),
                          "by": "projects/tr4/adapt.py (re-check of adapted data; upstream P1-P8 in adapted.sources)"},
               "adapted": {"by": "projects/tr4/adapt.py", "config": cfg, "sources": report["sources"]}})
    summary = {"_note": "TR4 第 2 步适配输入（projects/tr4/adapt.py 生成）。只含 p_curves 块；上游原文件见 projects/tr4/source/。",
               "p_curves": pc}
    (out / "batch_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    report["checks"] = ck.items
    report["passed"] = ck.passed
    report["output_sha256"] = {f: sha256_file(out / f) for f in
                               ("batch_summary.json", "p_curves.csv", "p_curves_modes.csv", "p_curves_mode_reps.csv")}
    report["output_p_columns_sha256"] = pc["checks"]["p_columns_sha256"]
    (out / "adapt_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    for it in ck.items:
        print(f"{it['id']} {'通过' if it['passed'] else '不通过'}  {it['desc']}" + ("" if it["passed"] else f"  {it['first']}"))
    for g, v in report["rewrites"].items():
        if v["hours"]:
            print(f"改写 {g}：{len(v['hours'])} h，P_DG 合计 {v['sum_P_DG_MWh']:.3f} MWh 并入储能，MIXED 置 0 {v.get('mixed_cleared', 0)} h")
    print(f"→ {out}（p_columns_sha256 {pc['checks']['p_columns_sha256']}）")
    return 0 if ck.passed else 1


if __name__ == "__main__":
    sys.exit(main())
