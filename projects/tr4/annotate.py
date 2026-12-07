"""TR4 断面表：在 tos 输出（sections.v1）上补充项目注释，不改 tos 输出本身。

用法（在仓库根目录）：
    python projects/tr4/annotate.py --tos-out projects/tr4/out --input projects/tr4/input \
        --profiles Y0001=projects/tr4/source/profiles_y1.csv Y0010=projects/tr4/source/profiles_y10.csv \
        --out projects/tr4/out/tr4_sections

输入：
    tos 输出目录（manifest.json、sections.json）；适配输入目录（batch_summary.json、adapt_report.json）；
    第 1 步光伏可发功率曲线 profiles_y*.csv（列 pv_mw，MW，已按 104 MW 削峰，第 1 步程序的光伏输入）。
输出：
    <out>.csv（每张断面一行）与 <out>.md（Markdown 表）。

补充的列：
  - 时刻：2026-01-01 00:00 + hour（第 1 步日历，无夏令时）；
  - 光伏可发 PV_avail_MW（profiles 中该小时值，方式补充段取起点所在小时）与弃光 = 可发 − 实际；
  - 柴发台数假设：最小 / 最大运行方式 = C_min / C_max ÷ 单台 1.0 MW（1.25 MVA，PF 0.8）；
  - 数据来源：组、第 1 步原组名与目录、小时 / 时段、代表类型（criteria）、代表小时数 weight_h；
  - 标注：Q1 改写（并网柴发小出力并入储能）、短时段（dt_h < 1）、柴发零负载在线、低负载；
  - 给 --element-p（split_motor.py 输出）时：标注电动机停机的断面；
  - 给 --feeder-map（topology_map.py 输出）时：光伏逆变器、储能 PCS 单台有功负载率（|P| ÷ 额定 MVA，
    未计无功），超过 1.0 标注；超过 --overload-max（默认 1.10，用户确认“超额定 ≤ 10% 合理”）报错。
适用范围：只用于 TR4；SOC、P 均为 tos 输出原值。
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
from pathlib import Path

T0 = dt.datetime(2026, 1, 1)
TYPES = ["PV", "WT", "BESS", "DG", "GRID", "LOAD_IMP", "LOAD_NON"]


def load_profiles(spec: list[str]) -> dict[str, list[float]]:
    out = {}
    for s in spec:
        k, p = s.split("=", 1)
        with open(p, newline="", encoding="utf-8") as f:
            out[k] = [float(r["pv_mw"]) for r in csv.DictReader(f)]
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tos-out", required=True)
    ap.add_argument("--input", required=True)
    ap.add_argument("--profiles", nargs="+", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--feeder-map")
    ap.add_argument("--overload-max", type=float, default=1.10)
    ap.add_argument("--element-p", help="split_motor.py 输出；给出时标注电动机停机")
    a = ap.parse_args(argv)
    tos_out, inp = Path(a.tos_out), Path(a.input)
    man = json.loads((tos_out / "manifest.json").read_text(encoding="utf-8"))
    secs = json.loads((tos_out / "sections.json").read_text(encoding="utf-8"))["sections"]
    pc = json.loads((inp / "batch_summary.json").read_text(encoding="utf-8"))["p_curves"]
    rep = json.loads((inp / "adapt_report.json").read_text(encoding="utf-8"))
    prof = load_profiles(a.profiles)
    gmeta = {g["name"]: g for g in pc["groups"]}
    unit = man["dg"]["unit_MW"]
    unit_mva = pc["adapted"]["config"]["dg"]["unit_MVA"]
    rewritten = {g: set(v["hours"]) for g, v in rep["rewrites"].items()}
    rating = {}
    if a.feeder_map:
        with open(a.feeder_map, newline="", encoding="utf-8") as f:
            rating = {r["feeder"]: (r["type"], float(r["rating"])) for r in csv.DictReader(f)
                      if r["role"].find("standby") < 0 and r["type"] in ("PV", "BESS")}

    elp = {}
    if a.element_p:
        with open(a.element_p, newline="", encoding="utf-8") as f:
            elp = {r["section_id"]: r for r in csv.DictReader(f)}
    rows, bad = [], []
    for s in secs:
        g = gmeta[s["group"]]
        scen = g["scenario"]
        base = g["base_group"] or g["name"]
        h0 = int(s["t_start_h"])
        avail = prof[scen][h0]
        p = s["P_type_MW"]
        if p["PV"] > avail + 1e-6:
            bad.append(f"{s['section_id']}: P_PV {p['PV']} > 可发 {avail}")
        notes = []
        rw = rewritten.get(base, set())
        if s["hour"] is not None and s["hour"] in rw and s["state"] == "G":
            notes.append("Q1 改写：并网柴发出力并入储能")
        if s["cluster"]:
            n_rw = len(rw & set(s["cluster"]["members"]))
            if n_rw:
                notes.append(f"簇内 {n_rw} h 经 Q1 改写")
        if s["section_id"] in elp:
            e = elp[s["section_id"]]
            off = [m for m in ("MOTOR_I", "MOTOR_II") if m in e and float(e[m]) == 0]
            if off:
                notes.append(f"{'、'.join(off)} 停机（{e['operation_state']}）")
        if s["dt_h"] < 1:
            notes.append(f"短时段 {s['dt_h'] * 60:.1f} min")
        if s["on"]["DG"] and p["DG"] == 0:
            notes.append("柴发在线零负载（第 1 步 p_min_pu = 0）")
        if s["state"] in ("I", "B") and avail - p["PV"] > 1:
            notes.append(f"孤网弃光 {avail - p['PV']:.1f} MW")
        ld = {"PV": 0.0, "BESS": 0.0}
        for fid, (t, mva) in rating.items():
            ld[t] = max(ld[t], abs(s["P_MW"][fid]) / mva)
        for t, nm in (("PV", "光伏逆变器"), ("BESS", "储能 PCS")):
            if ld[t] > a.overload_max + 1e-9:
                bad.append(f"{s['section_id']}: {nm}单台有功负载率 {ld[t]:.3f} > {a.overload_max}")
            elif ld[t] > 1 + 1e-9:
                notes.append(f"{nm}单台 P 超额定 {(ld[t] - 1) * 100:.1f}%（≤ {(a.overload_max - 1) * 100:.0f}% 可接受）")
        cap = s["DG_capacity_MW"]
        t = T0 + dt.timedelta(hours=s["t_start_h"])
        rows.append({
            "section_id": s["section_id"], "kind": s["kind"], "criteria": ";".join(s["criteria"]),
            "group": s["group"], "upstream": f"{g['source']['dir'].split('/')[-1]}/{g['source']['group']}",
            "hour": "" if s["hour"] is None else s["hour"], "t_start_h": s["t_start_h"], "dt_h": s["dt_h"],
            "time": t.strftime("%Y-%m-%d %H:%M"), "state": s["state"], "stratum": s["stratum"],
            **{f"P_{k}": round(p[k], 6) for k in TYPES if k != "WT"},
            "PV_avail_MW": round(avail, 4), "PV_curtail_MW": round(max(avail - p["PV"], 0.0), 4),
            "SOC": s["SOC"],
            "PV_inv_loading_max": round(ld["PV"], 4) if rating else "",
            "PCS_loading_max": round(ld["BESS"], 4) if rating else "",
            "DG_units_min": "" if cap is None else round(cap["min"] / unit),
            "DG_units_max": "" if cap is None else round(cap["max"] / unit),
            "DG_loading_min": "" if cap is None else s["DG_loading"]["min_mode"],
            "DG_loading_max": "" if cap is None else s["DG_loading"]["max_mode"],
            "grid_forming": ";".join(s["grid_forming"]),
            "weight_h": s["weight_h"], "probability": "" if s["probability"] is None else s["probability"],
            "notes": "；".join(notes),
        })
    if bad:
        raise SystemExit("断面表校核不通过：" + "; ".join(bad))

    out = Path(a.out)
    with open(out.with_suffix(".csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    def num(v, nd=2):
        return f"{v:.{nd}f}" if isinstance(v, float) else str(v)

    lines = [
        "# TR4 典型运行断面表（N-0，类型级）",
        "",
        f"由 `annotate.py` 从 tos 输出生成（{man['code_version']}；适配输入 p_columns_sha256 "
        f"`{man['source']['p_columns_sha256'][:12]}…`）。单位 MW；正 = 向系统发出（储能放电、下网为正，负荷为负）。"
        f"柴发台数 = 容量 ÷ 单台 {unit:g} MW（{unit_mva} MVA，PF 0.8）；C_min = {man['dg']['C_min_MW']:g} MW，"
        f"C_max = {man['dg']['C_max_MW']:g} MW。元件级功率（电动机已按代表小时实际值拆出）见 `tr4_element_P.csv`。",
        "",
        "| 断面 | 类别 | 判据 / 代表类型 | 组（第 1 步来源） | 时刻 | dt h | 层 | PV 实际 / 可发 | BESS | DG | GRID | 重要 | 非重要 | SOC | 柴发台数 min / max | 权重 h | 备注 |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        dgu = f"{r['DG_units_min']} / {r['DG_units_max']}" if r["DG_units_min"] != "" else "—"
        lines.append(
            f"| {r['section_id']} | {r['kind']} | {r['criteria'] or '—'} | {r['group']}（{r['upstream']}） | "
            f"{r['time']}（h {num(r['t_start_h'], 3) if r['hour'] == '' else r['hour']}） | {num(r['dt_h'], 3)} | {r['stratum']} | "
            f"{num(r['P_PV'])} / {num(r['PV_avail_MW'])} | {num(r['P_BESS'])} | {num(r['P_DG'])} | {num(r['P_GRID'])} | "
            f"{num(r['P_LOAD_IMP'])} | {num(r['P_LOAD_NON'])} | {num(r['SOC'], 3)} | {dgu} | {num(r['weight_h'], 0)} | {r['notes']} |")
    out.with_suffix(".md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"{len(rows)} 张断面 → {out.with_suffix('.csv')}、{out.with_suffix('.md')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
