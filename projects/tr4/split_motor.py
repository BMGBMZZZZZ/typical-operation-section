"""TR4 元件级功率表：把 tos 断面中并入重要负荷的电动机按代表小时实际值拆出（方案 B，用户确认 v0.5）。

用法（在仓库根目录）：
    python projects/tr4/split_motor.py --tos-out projects/tr4/out \
        --load projects/tr4/source/TR4_load_8760_v0_2.csv --feeder-map projects/tr4/out/feeder_map.csv \
        --motor MOTOR_I=P_motor_1_kw MOTOR_II=P_motor_2_kw --out projects/tr4/out/tr4_element_P.csv

输入：
    tos 输出 sections.json（不改）；第 1 步负荷源数据 TR4_load_8760_v0_2.csv（fsm-mg 92ee7fc
    projects/tr4/source，逐小时 kW：P_load_kw、P_motor_1_kw、P_motor_2_kw、operation_state）；
    topology_map.py 输出 feeder_map.csv（馈线、备用、并入元件及额定）。
    --motor 电动机元件=负荷源数据列：对应关系（假设：motor_1 接Ⅰ段、motor_2 接Ⅱ段）。
输出：
    <out>：每张断面一行，拓扑全部源 / 荷元件各一列（MW，正 = 发出，负 = 吸收），另有 hour_used、operation_state。
做法：
    1. 取代表小时 h = floor(t_start_h)（短时段取起点所在小时；负荷在小时内恒定）；
    2. 电动机元件 P = −负荷源数据该小时电动机功率；
    3. 重要负荷去掉电动机后的部分 = −(LOAD_IMP 合计) − Σ电动机，在所并馈线（LOAD_I/II_IMPORTANT）间均分
       （假设：两段重要负载额定相同 2.7 MW，用户确认）；
    4. 其他馈线原样取 tos 的 P_MW；备用元件（GEN_B、GRID_35_NEW）为 0，第 3 步按方式从主用整体移来。
校核（任一不通过退出码 1）：
    a. 负荷源数据该小时 P_load_kw = −(LOAD_IMP + LOAD_NON)（小时对齐）；
    b. 重要负荷去掉电动机后 ≥ 0；电动机 ≤ 额定（MW 电功率，feeder_map）；
    c. 拆分前后重要负荷合计相等；全部元件之和 = tos 各类型之和（功率平衡不变）。
电动机起动前状态（v0.6，用户确认；给 --motor-start 时）：
    对每张指定的基础断面、每台电动机，派生一个“该电动机停机、待起动”的起动前状态：
    该电动机 P = 0，停掉的功率由该断面的构网元件（tos grid_forming）均分承担，其余元件不变；起动后状态即原断面。
    孤网：全部构网储能均分。并网：先减少 PCC 下网，但 PCC 不低于 −--grid-export-max（默认 0，第 1 步
    registry GRID.export_max_MW = 0，防逆流），不足部分由储能（BESS 各回）均分减少放电 / 增加充电。
    编号 <基础断面>-MS-<电动机>。
    校核：基础断面中该电动机在运行（P < 0）；派生前后元件之和不变；储能单台 |P| ≤ 额定 × --overload-max。
    输出 --motor-start-out。
适用范围：只用于 TR4 v0.5 分配（LOAD_IMP 2 回，电动机并入）；不改 tos 输出。
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from pathlib import Path

TOL = 1e-6


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tos-out", required=True)
    ap.add_argument("--load", required=True)
    ap.add_argument("--feeder-map", required=True)
    ap.add_argument("--motor", nargs="+", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--motor-start", nargs="*", default=[], help="起动前状态的基础断面编号")
    ap.add_argument("--motor-start-out")
    ap.add_argument("--grid-export-max", type=float, default=0.0)
    ap.add_argument("--overload-max", type=float, default=1.10)
    a = ap.parse_args(argv)
    secs = json.loads((Path(a.tos_out) / "sections.json").read_text(encoding="utf-8"))["sections"]
    with open(a.load, newline="", encoding="utf-8-sig") as f:
        load = list(csv.DictReader(f))
    with open(a.feeder_map, newline="", encoding="utf-8") as f:
        fmap = list(csv.DictReader(f))
    motor_col = dict(s.split("=", 1) for s in a.motor)
    merged = {}  # 电动机 → 所并馈线
    for r in fmap:
        if r["role"].startswith("merged into "):
            merged[r["feeder"]] = r["role"].split()[2]
    if set(merged) != set(motor_col):
        print(f"✗ --motor {sorted(motor_col)} 与 feeder_map 并入元件 {sorted(merged)} 不一致")
        return 1
    rating = {r["feeder"]: float(r["rating"]) for r in fmap}
    hosts = sorted(set(merged.values()))
    elements = [r["feeder"] for r in fmap]

    rows, bad = [], []
    for s in secs:
        sid, p, pt = s["section_id"], s["P_MW"], s["P_type_MW"]
        h = int(math.floor(s["t_start_h"] + 1e-9))
        L = load[h]
        tot = float(L["P_load_kw"]) / 1e3
        if abs(tot + pt["LOAD_IMP"] + pt["LOAD_NON"]) > 1e-3:
            bad.append(f"{sid}: h {h} 负荷源数据 {tot} MW ≠ 断面负荷 {-(pt['LOAD_IMP'] + pt['LOAD_NON']):.4f} MW")
        out = {e: 0.0 for e in elements}
        for k, v in p.items():
            out[k] = v
        m = {e: float(L[c]) / 1e3 for e, c in motor_col.items()}
        imp_total = -sum(p[f] for f in hosts)
        rest = imp_total - sum(m.values())
        if rest < -TOL:
            bad.append(f"{sid}: 重要负荷 {imp_total:.4f} < 电动机合计 {sum(m.values()):.4f}")
        for e, v in m.items():
            if v > rating[e] + TOL:
                bad.append(f"{sid}: {e} {v} MW > 额定 {rating[e]} MW")
            out[e] = -v
        for f in hosts:
            out[f] = -rest / len(hosts)
        if abs(sum(out[e] for e in list(merged) + hosts) + imp_total) > TOL:
            bad.append(f"{sid}: 拆分前后重要负荷合计不等")
        if abs(sum(out.values()) - sum(pt.values())) > 1e-6:
            bad.append(f"{sid}: 元件之和 ≠ 类型之和")
        rows.append({"section_id": sid, "kind": s["kind"], "group": s["group"], "t_start_h": s["t_start_h"],
                     "dt_h": s["dt_h"], "state": s["state"], "hour_used": h,
                     "operation_state": L["operation_state"],
                     **{e: round(out[e], 6) + 0.0 for e in elements}})
    with open(a.out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    if a.motor_start:
        by_id = {r["section_id"]: r for r in rows}
        gf = {s["section_id"]: s["grid_forming"] for s in secs}
        ms = []
        for sid in a.motor_start:
            if sid not in by_id:
                bad.append(f"起动前状态：基础断面 {sid} 不存在")
                continue
            for mot in merged:
                base = by_id[sid]
                if not base[mot] < -TOL:
                    bad.append(f"{sid}: {mot} 在基础断面中未运行，不能作起动前状态")
                    continue
                r = dict(base)
                pm = -base[mot]
                r[mot] = 0.0
                bal = {g: pm / len(gf[sid]) for g in gf[sid]}
                bess = [e for e in elements if e.startswith("BESS_")]
                for g in [g for g in gf[sid] if g.startswith("GRID")]:
                    room = max(base[g] + a.grid_export_max, 0.0)
                    if bal[g] > room:
                        extra = bal[g] - room
                        bal[g] = room
                        for b in bess:
                            bal[b] = bal.get(b, 0.0) + extra / len(bess)
                for g, d in bal.items():
                    r[g] = round(base[g] - d, 6) + 0.0
                for b in bess:
                    if abs(r[b]) > rating[b] * a.overload_max + TOL:
                        bad.append(f"{sid}-MS-{mot}: {b} {r[b]} MW 超额定 × {a.overload_max}")
                by = ";".join(f"{g}:{d:.4f}" for g, d in bal.items() if d > TOL)
                if abs(sum(r[e] for e in elements) - sum(base[e] for e in elements)) > 1e-6:
                    bad.append(f"{sid}-MS-{mot}: 元件之和改变")
                r = {"section_id": f"{sid}-MS-{mot}", "base_section": sid, "motor_started": mot,
                     "motor_P_after_MW": round(pm, 6), "balanced_by": by,
                     **{k: v for k, v in r.items() if k != "section_id"}}
                ms.append(r)
        if ms:
            with open(a.motor_start_out, "w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=list(ms[0].keys()))
                w.writeheader()
                w.writerows(ms)
            print(f"电动机起动前状态 {len(ms)} 个 → {a.motor_start_out}")
    for b in bad:
        print("✗", b)
    n_off = sum(1 for r in rows if any(r[e] == 0 for e in merged))
    print(f"{len(rows)} 张断面 × {len(elements)} 个元件 → {a.out}；电动机停机断面 {n_off} 张；"
          f"{'校核通过' if not bad else '校核不通过'}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
