"""M4 校核：`python -m tos check out/`。

1. JSON Schema 2020-12 校验（需要 jsonschema ≥ 4.18；没有安装时报错退出，不静默跳过）；
2. 语义校核：编号唯一；同一（组, 小时）只有一张；每个断面 7 个 P 之和 ≤ 容差；实例分摊守恒；
   权重守恒（每个 year 组聚类权重之和 = 参与聚类各层的小时数）；方式覆盖；counts 与断面一致；
   sections.csv 行数与 sections.json 一致。
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

from .output import SCHEMA_PATH

KINDS = ("extreme", "cluster", "mode")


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
    inst_type = {i["instance_id"]: i["type_id"] for i in instances["instances"]}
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
            if any(inst_type[i] == t for i in s["P_MW"]) and abs(tot - pt) > 1e-8:
                errors.append(f"{sid}：类型 {t} 实例之和 {tot} ≠ {pt}")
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
