"""馈线 → 拓扑元件 / 母线对照，并核对分配表的馈线编号与拓扑元件编号一致。

用法（在仓库根目录）：
    python projects/tr4/topology_map.py --allocation projects/tr4/allocation.json \
        --topology-dir projects/tr4/source/topology --standby GEN_A=GEN_B GRID_35_MINE=GRID_35_NEW \
        --out projects/tr4/out/feeder_map.csv

输入：
    allocation.json（allocation.v1）；拓扑输入 <topology-dir>/<T>/network.json（schema 1.1.0，
    BMGBMZZZZZ/cases projects/tr4/topology-study/topologies，T1–T4）。
    --standby 主用=备用：一用一备的元件（柴发、PCC）。分配表只挂主用，备用元件在对照表中单列；
    第 3 步在备用运行的方式下把主用的功率整体移到备用元件。
    --merged 被并入元件=馈线：功率并入该馈线的元件（例：电动机并入同段重要负荷）。tos 断面中不单独给功率，
    须与馈线同一母线；由 split_motor.py 按代表小时实际值从馈线中拆出（元件级功率表）。
    --nameplate 馈线=值:单位：覆盖对照表中的额定（例：并入电动机后的重要负荷 5.5 MVA）。
输出：
    feeder_map.csv：每条馈线一行——类型、拓扑元件类别、各拓扑的并网母线、额定（MVA；负荷为 MW）。
校核（任一不通过退出码 1）：
    1. 分配表每个馈线编号在每套拓扑中都是源 / 荷元件（变流器、发电机、负荷、电动机、外网等值）；
    2. 每套拓扑的全部源 / 荷元件都被分配表或 --standby 覆盖，没有遗漏；
    3. 备用元件与主用元件同类、同额定。
并网母线：变流器沿 变流器交流母线 → 升压变高压侧 → 集电线路 → 35 kV 母线 追踪；外网取 pcc_bus。
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path


def elements(net: dict) -> dict[str, dict]:
    """源 / 荷元件：id → {kind, bus, rating, rating_unit}。"""
    tr_hv = {t["lv_bus"]: t["hv_bus"] for t in net["transformers"]}
    line_to = {}
    for ln in net["lines"]:
        line_to[ln["from_bus"]] = ln["to_bus"]
        line_to[ln["to_bus"]] = ln["from_bus"]
    out = {}
    for c in net["converters"]:
        hv = tr_hv.get(c["ac_bus"])
        out[c["id"]] = {"kind": f"converter:{c['kind']}", "bus": line_to.get(hv, hv),
                        "rating": c["sn_mva"], "unit": "MVA"}
    for g in net["generators"]:
        out[g["id"]] = {"kind": "generator", "bus": g["bus"], "rating": g["sn_mva"], "unit": "MVA"}
    for ld in net["loads"]:
        out[ld["id"]] = {"kind": f"load:{ld.get('label_importance')}", "bus": ld["bus"], "rating": ld["p_mw"],
                         "unit": "MW"}
    for m in net["motors"]:
        out[m["id"]] = {"kind": "motor", "bus": m["bus"],
                        "rating": round(m["pn_mech_mw"] / (m["efficiency_percent"] / 100), 6), "unit": "MW(elec)"}
    for e in net["external_grids"]:
        out[e["id"]] = {"kind": "external_grid", "bus": e["pcc_bus"], "rating": e["s_sc_max_mva"],
                        "unit": "MVA(Ssc,max)", "switch": e.get("switch_id")}
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--allocation", required=True)
    ap.add_argument("--topology-dir", required=True)
    ap.add_argument("--standby", nargs="*", default=[])
    ap.add_argument("--merged", nargs="*", default=[])
    ap.add_argument("--nameplate", nargs="*", default=[])
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    alloc = json.loads(Path(a.allocation).read_text(encoding="utf-8"))
    standby = dict(s.split("=", 1) for s in a.standby)
    merged = dict(s.split("=", 1) for s in a.merged)
    nameplate = {k: v.split(":", 1) for k, v in (s.split("=", 1) for s in a.nameplate)}
    tops = sorted(p.name for p in Path(a.topology_dir).iterdir() if (p / "network.json").exists())
    els = {T: elements(json.loads((Path(a.topology_dir) / T / "network.json").read_text(encoding="utf-8")))
           for T in tops}
    feeders = []
    for t, spec in alloc["types"].items():
        names = alloc.get("names", {}).get(t) or [f"{t}-F{i + 1}" for i in range(spec["n"])]
        w = spec.get("weights") or [1 / spec["n"]] * spec["n"] if spec["n"] else []
        feeders += [(t, nm, w[i]) for i, nm in enumerate(names)]
    bad = []
    for T in tops:
        for t, nm, _ in feeders:
            if nm not in els[T]:
                bad.append(f"{T}: 馈线 {nm} 不是拓扑源 / 荷元件")
        covered = {nm for _, nm, _ in feeders} | set(standby.values()) | set(merged)
        for m, f in merged.items():
            if m not in els[T] or f not in els[T] or els[T][m]["bus"] != els[T][f]["bus"]:
                bad.append(f"{T}: 并入元件 {m} 与馈线 {f} 不在同一母线")
        for eid in els[T]:
            if eid not in covered:
                bad.append(f"{T}: 拓扑元件 {eid} 未被分配表或备用覆盖")
        for p, s in standby.items():
            ep, es = els[T].get(p), els[T].get(s)
            if not ep or not es or ep["kind"] != es["kind"] or ep["rating"] != es["rating"]:
                bad.append(f"{T}: 备用 {s} 与主用 {p} 不同类或不同额定")
    rows = []
    T0 = tops[-1]
    for t, nm, share in feeders:
        e = els[T0].get(nm, {})
        role = "duty" if nm in standby else ""
        inc = [m for m, f in merged.items() if f == nm]
        if inc:
            role = "includes " + "+".join(inc)
        rt, un = (float(nameplate[nm][0]), nameplate[nm][1]) if nm in nameplate else (e.get("rating"), e.get("unit"))
        rows.append({"feeder": nm, "type": t, "share": round(share, 9), "role": role,
                     "element_kind": e.get("kind"), **{f"bus_{T}": els[T].get(nm, {}).get("bus") for T in tops},
                     "rating": rt, "rating_unit": un})
    for p, s in standby.items():
        e = els[T0].get(s, {})
        rows.append({"feeder": s, "type": next(t for t, nm, _ in feeders if nm == p), "share": "",
                     "role": f"standby of {p}", "element_kind": e.get("kind"),
                     **{f"bus_{T}": els[T].get(s, {}).get("bus") for T in tops},
                     "rating": e.get("rating"), "rating_unit": e.get("unit")})
    for m, fd in merged.items():
        e = els[T0].get(m, {})
        rows.append({"feeder": m, "type": next(t for t, nm, _ in feeders if nm == fd), "share": "",
                     "role": f"merged into {fd} (split by split_motor.py)", "element_kind": e.get("kind"),
                     **{f"bus_{T}": els[T].get(m, {}).get("bus") for T in tops},
                     "rating": e.get("rating"), "rating_unit": e.get("unit")})
    with open(a.out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    for b in bad:
        print("✗", b)
    print(f"{len(feeders)} 条馈线 + {len(standby)} 个备用 + {len(merged)} 个并入元件，拓扑 {', '.join(tops)}："
          f"{'核对通过' if not bad else '核对不通过'} → {a.out}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
