"""M4 校核：`python -m tos check out/`。

1. JSON Schema 2020-12 校验（需要 jsonschema ≥ 4.18；没有安装时报错退出，不静默跳过）；
2. 语义校核：编号唯一；同一（组, 小时）只有一张；每个断面 7 个 P 之和 ≤ 容差；
   馈线与 instances.json 一致、同类馈线 ΣP = 类型 P、符号一致；
   构网馈线（G 为 GRID 馈线，孤网非空且为储能 / 柴发馈线）；
   柴发容量（C_min ≤ C_max、与 manifest.dg 一致、负载率与 P_DG 一致、低负载标注一致）；
   权重守恒（每个 year 组聚类权重之和 = 参与聚类各层的小时数）；方式覆盖；counts 与断面一致；
   sections.csv 行数与 sections.json 一致。
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

from .output import SCHEMA_PATH

KINDS = ("extreme", "cluster", "mode")
LOADING_TOL = 1e-8


def check_dir(out_dir: str | Path) -> list[str]:
    """返回错误列表（空 = 通过）。"""
    out = Path(out_dir)
    errors: list[str] = []
    try:
        manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
        instances = json.loads((out / "instances.json").read_text(encoding="utf-8"))
        sections = json.loads((out / "sections.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        return [f"读取失败：{e}"]

    # 1. schema
    schema_file = out / "contracts" / "sections.v1.schema.json"
    schema = json.loads((schema_file if schema_file.exists() else SCHEMA_PATH).read_text(encoding="utf-8"))
    try:
        from jsonschema import Draft202012Validator
    except ImportError:
        return ["未安装 jsonschema（≥ 4.18），无法做 schema 校验：pip install 'jsonschema>=4.18'"]
    v = Draft202012Validator(schema)
    bundle = {"manifest": manifest, "instances": instances, "sections": sections}
    for e in sorted(v.iter_errors(bundle), key=lambda e: list(e.absolute_path)):
        errors.append(f"schema：/{'/'.join(map(str, e.absolute_path))}：{e.message}")
    if errors:
        return errors

    # 2. 语义
    secs = sections["sections"]
    tol = manifest["params"]["row_sum_tol_mw"]
    ids = [s["section_id"] for s in secs]
    if len(set(ids)) != len(ids):
        errors.append("section_id 重复")
    keys = [(s["group"], s["hour"]) for s in secs if s["hour"] is not None]
    if len(set(keys)) != len(keys):
        errors.append("同一（组, 小时）有多张断面")
    inst_list = instances["instances"]
    inst_type = {i["instance_id"]: i["type_id"] for i in inst_list}
    if len(inst_type) != len(inst_list):
        errors.append("instances.json：馈线编号重复")
    dg = manifest["dg"]
    errors += _check_dg_manifest(dg, inst_list)
    for t in {i["type_id"] for i in instances["instances"]}:
        sh = sum(i["share"] for i in instances["instances"] if i["type_id"] == t)
        if abs(sh - 1) > 1e-9:
            errors.append(f"instances.json：类型 {t} 的 share 之和 = {sh}")
    for s in secs:
        sid = s["section_id"]
        rs = abs(sum(s["P_type_MW"].values()))
        if rs > tol:
            errors.append(f"{sid}：7 个 P 之和 {rs:.3e} 超过 {tol}")
        if set(s["P_MW"]) != set(inst_type):
            errors.append(f"{sid}：P_MW 的实例与 instances.json 不一致")
            continue
        for t, pt in s["P_type_MW"].items():
            tot = sum(p for i, p in s["P_MW"].items() if inst_type[i] == t)
            has = any(inst_type[i] == t for i in s["P_MW"])
            if has and abs(tot - pt) > 1e-8:
                errors.append(f"{sid}：类型 {t} 馈线之和 {tot} ≠ {pt}")
            if not has and abs(pt) > 1e-8:
                errors.append(f"{sid}：类型 {t} 没有馈线，但 P = {pt}")
            if any(inst_type[i] == t and p * pt < 0 and abs(p) > 1e-9 for i, p in s["P_MW"].items()):
                errors.append(f"{sid}：类型 {t} 馈线功率与类型 P 符号不一致")
        errors += _check_grid_forming(s, inst_type)
        errors += _check_dg_section(s, dg)
        if s["kind"] == "cluster" and s["weight_h"] != len(s["cluster"]["members"]):
            errors.append(f"{sid}：weight_h ≠ 簇成员数")
        if s["kind"] == "cluster" and s["hour"] not in s["cluster"]["members"]:
            errors.append(f"{sid}：medoid 不在簇成员中")
        stratum = "|".join([s["state"]] + [str(s["on"][t]) for t in ("PV", "WT", "BESS", "DG")])
        if stratum != s["stratum"]:
            errors.append(f"{sid}：stratum 与 state / on 不一致")

    for wc in manifest["weight_check"]:
        w = sum(s["weight_h"] for s in secs if s["group"] == wc["group"])
        if abs(w - wc["hours_clustered"]) > 1e-9:
            errors.append(f"权重不守恒：{wc['group']} Σweight_h = {w} ≠ {wc['hours_clustered']}")
        members = [h for s in secs if s["group"] == wc["group"] and s["cluster"] for h in s["cluster"]["members"]]
        if len(members) != len(set(members)):
            errors.append(f"{wc['group']}：同一小时属于多个簇")
    cov = manifest["coverage"]
    if cov["modes_covered"] != cov["modes_total"] or cov["uncovered"]:
        errors.append(f"方式未全覆盖：{cov['modes_covered']}/{cov['modes_total']}")
    have = {(s["group"], s["stratum"]) for s in secs}
    for sup in cov["supplemented"]:
        if (sup["group"], sup["stratum"]) not in have:
            errors.append(f"方式补充缺断面：{sup}")
    cnt = {k: sum(1 for s in secs if s["kind"] == k) for k in KINDS}
    for k in KINDS:
        if manifest["counts"][k] != cnt[k]:
            errors.append(f"counts.{k} = {manifest['counts'][k]} 与断面实际 {cnt[k]} 不一致")
    if manifest["counts"]["total"] != len(secs):
        errors.append("counts.total 与断面数不一致")
    with open(out / "sections.csv", newline="", encoding="utf-8") as f:
        n_csv = sum(1 for _ in csv.DictReader(f))
    if n_csv != len(secs):
        errors.append(f"sections.csv 行数 {n_csv} ≠ {len(secs)}")
    return errors


def _check_dg_manifest(dg: dict, inst_list: list[dict]) -> list[str]:
    errs = []
    cmin, cmax = dg["C_min_MW"], dg["C_max_MW"]
    if cmin is not None and cmax is not None and cmin > cmax + 1e-9:
        errs.append(f"manifest.dg：C_min {cmin} > C_max {cmax}")
    if cmin is not None and dg["P_DG_max_MW"] > cmin * dg["rho_max"] + 1e-6 and cmin < (cmax or 0) - 1e-9:
        errs.append(f"manifest.dg：C_min {cmin} × rho_max 不足以带 P_DG_max {dg['P_DG_max_MW']}")
    dg_ids = [i["instance_id"] for i in inst_list if i["type_id"] == "DG"]
    if [f["instance_id"] for f in dg["feeders"]] != dg_ids:
        errs.append("manifest.dg.feeders 与 instances.json 的柴发馈线不一致")
    share = {i["instance_id"]: i["share"] for i in inst_list}
    for f in dg["feeders"]:
        if f["instance_id"] not in share:
            continue
        if abs(f["share"] - share[f["instance_id"]]) > 1e-12:
            errs.append(f"manifest.dg.feeders：{f['instance_id']} 的 share 与 instances.json 不一致")
        for k, c in (("C_min_MW", cmin), ("C_max_MW", cmax)):
            if c is not None and (f[k] is None or abs(f[k] - c * f["share"]) > 1e-8):
                errs.append(f"manifest.dg.feeders：{f['instance_id']} 的 {k} ≠ 总容量 × share")
    return errs


def _check_grid_forming(s: dict, inst_type: dict) -> list[str]:
    sid, gf = s["section_id"], s["grid_forming"]
    errs = []
    bad = [x for x in gf if x not in inst_type]
    if bad:
        return [f"{sid}：grid_forming 中的馈线不在 instances.json：{bad}"]
    types = {inst_type[x] for x in gf}
    if s["state"] == "G":
        grid = sorted(i for i, t in inst_type.items() if t == "GRID")
        if sorted(gf) != grid:
            errs.append(f"{sid}：并网断面 grid_forming 应为全部 GRID 馈线 {grid}，实际 {gf}")
    else:
        if not gf:
            errs.append(f"{sid}：孤网断面 grid_forming 为空")
        elif s["on"]["BESS"] == 1 and types != {"BESS"}:
            errs.append(f"{sid}：孤网且储能在线，grid_forming 应为储能馈线：{gf}")
        elif s["on"]["BESS"] == 0 and types != {"DG"}:
            errs.append(f"{sid}：孤网且储能不在线，grid_forming 应为柴发馈线：{gf}")
    return errs


def _check_dg_section(s: dict, dg: dict) -> list[str]:
    sid = s["section_id"]
    cap, ld, low = s["DG_capacity_MW"], s["DG_loading"], s["DG_low_loading"]
    if s["on"]["DG"] == 0:
        if cap is not None or ld is not None or low is not None:
            return [f"{sid}：ON_DG = 0 时柴发容量字段应为 null"]
        return []
    if dg["C_max_MW"] is None:
        return []
    if cap is None or ld is None or low is None:
        return [f"{sid}：ON_DG = 1 但柴发容量字段为 null"]
    errs = []
    if cap["min"] != dg["C_min_MW"] or cap["max"] != dg["C_max_MW"]:
        errs.append(f"{sid}：DG_capacity_MW 与 manifest.dg 不一致")
    if cap["min"] is not None and cap["max"] is not None and cap["min"] > cap["max"] + 1e-9:
        errs.append(f"{sid}：DG C_min {cap['min']} > C_max {cap['max']}")
    p = s["P_type_MW"]["DG"]
    for k, c in (("min_mode", cap["min"]), ("max_mode", cap["max"])):
        expect = p / c if c else None
        got = ld[k]
        if (expect is None) != (got is None) or (expect is not None and abs(got - expect) > LOADING_TOL):
            errs.append(f"{sid}：DG_loading.{k} = {got} 与 P_DG / C = {expect} 不一致")
    if ld["max_mode"] is not None and low != (ld["max_mode"] < dg["low_loading"]):
        errs.append(f"{sid}：DG_low_loading 与最大方式负载率不一致")
    return errs
