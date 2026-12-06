"""M4 输出：写 sections.v1（manifest.json、instances.json（馈线表）、sections.json（功率分配表）、
sections.csv、contracts/sections.v1.schema.json）。"""
from __future__ import annotations

import csv
import json
import shutil
import subprocess
from pathlib import Path

from . import __version__
from .alloc import Allocation
from .inputs import ON_TYPES, TYPES, BatchInput
from .params import params_for_manifest
from .sections import Result

SCHEMA_NAME = "sections.v1"
SCHEMA_PATH = Path(__file__).parent / "schemas" / "sections.v1.schema.json"
SIGN = "+ delivers into the system, - absorbs; P_BESS discharge +, P_GRID import +, loads -"


def code_version() -> str:
    repo = Path(__file__).resolve().parents[1]
    try:
        rev = subprocess.run(["git", "rev-parse", "--short=12", "HEAD"], cwd=repo, capture_output=True,
                             text=True, check=True).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=repo,
                               capture_output=True, text=True, check=True).stdout.strip()
        return f"tos {__version__} @ {rev}{'-dirty' if dirty else ''}"
    except (OSError, subprocess.CalledProcessError):
        return f"tos {__version__} @ unknown"


def build_manifest(bi: BatchInput, alloc: Allocation, params: dict, res: Result) -> dict:
    pc = bi.pc
    return {
        "schema": SCHEMA_NAME,
        "source": {
            **bi.sha256,
            "p_columns_sha256": pc.get("checks", {}).get("p_columns_sha256"),
            "template": pc["template"],
            "curtail_split": pc["curtail_split"],
            "rep_min_dt_h": pc.get("rep_min_dt_h"),
            "groups": [{"name": g.name, "scenario": g.scenario, "scenario_class": g.scenario_class,
                        "base_group": g.base_group, "windows_h": g.windows_h, "probability": g.probability,
                        "hours": int(len(g.hours))}
                       for g in sorted(bi.groups, key=lambda x: x.order)],
        },
        "allocation_sha256": alloc.sha256,
        "params": params_for_manifest(params),
        "dg": res.dg,
        "sign": SIGN,
        "counts": res.counts(),
        "validation": res.validation,
        "weight_check": res.weight_check,
        "coverage": res.coverage,
        "extremes": res.extremes_table,
        "input_checks": {"max_abs_row_sum_mw": bi.max_abs_row_sum_mw,
                         "row_sum_tol_mw": params["row_sum_tol_mw"]},
        "warnings": bi.warnings + alloc.warnings + res.warnings,
        "code_version": code_version(),
    }


def csv_columns(alloc: Allocation) -> list[str]:
    return (["section_id", "kind", "criteria", "group", "scenario", "scenario_class", "hour", "t_start_h",
             "dt_h", "state", "stratum", "grid_connected"] + [f"ON_{t}" for t in ON_TYPES] +
            ["reference_source", "grid_forming"] + [f"P_{t}" for t in TYPES] +
            [f"P__{f.instance_id}" for f in alloc.feeders] +
            ["DG_C_min_MW", "DG_C_max_MW", "DG_low_loading", "SOC", "weight_h", "probability", "n_members"])


def section_csv_row(s: dict, alloc: Allocation) -> dict:
    def v(x):
        if x is None:
            return ""
        if isinstance(x, bool):
            return "1" if x else "0"
        return x
    row = {k: v(s[k]) for k in ("section_id", "kind", "group", "scenario", "scenario_class", "hour",
                                "t_start_h", "dt_h", "state", "stratum", "grid_connected",
                                "reference_source", "SOC", "weight_h", "probability")}
    row["criteria"] = ";".join(s["criteria"])
    row["grid_forming"] = ";".join(s["grid_forming"])
    cap = s["DG_capacity_MW"] or {}
    row["DG_C_min_MW"] = v(cap.get("min"))
    row["DG_C_max_MW"] = v(cap.get("max"))
    row["DG_low_loading"] = v(s["DG_low_loading"])
    for t in ON_TYPES:
        row[f"ON_{t}"] = s["on"][t]
    for t in TYPES:
        row[f"P_{t}"] = s["P_type_MW"][t]
    for f in alloc.feeders:
        row[f"P__{f.instance_id}"] = s["P_MW"][f.instance_id]
    row["n_members"] = len(s["cluster"]["members"]) if s["cluster"] else ""
    return row


def write_outputs(out_dir: str | Path, bi: BatchInput, alloc: Allocation, params: dict, res: Result) -> dict:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    manifest = build_manifest(bi, alloc, params, res)
    _dump(out / "manifest.json", manifest)
    _dump(out / "instances.json", {"schema": SCHEMA_NAME, "instances": alloc.to_json()})
    _dump(out / "sections.json", {"schema": SCHEMA_NAME, "sections": res.sections})
    cols = csv_columns(alloc)
    with open(out / "sections.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for s in res.sections:
            w.writerow(section_csv_row(s, alloc))
    (out / "contracts").mkdir(exist_ok=True)
    shutil.copy(SCHEMA_PATH, out / "contracts" / "sections.v1.schema.json")
    return manifest


def _dump(path: Path, obj) -> None:
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
