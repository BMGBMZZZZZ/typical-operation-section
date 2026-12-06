"""命令行。

python -m tos run --batch-dir <fsm-mg 批算输出目录> --instances config/instances.json --out out/ [--params config/params.json]
python -m tos check out/
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from .alloc import AllocError, load_instances
from .check import check_dir
from .inputs import TYPES, InputError, load_batch
from .output import write_outputs
from .params import ParamError, load_params
from .sections import build_sections

DEFAULT_PARAMS = Path("config/params.json")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="tos", description="第 2 步 典型运行断面提取（sections.v1）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="读 p_curves 产物，输出 sections.v1")
    r.add_argument("--batch-dir", required=True, help="fsm-mg 批算输出目录（含 p_curves.csv 等）")
    r.add_argument("--instances", required=True, help="元件实例表 instances.json")
    r.add_argument("--out", required=True, help="输出目录")
    r.add_argument("--params", default=None, help="参数文件（默认 config/params.json，若存在）")
    r.add_argument("--quiet", action="store_true")
    c = sub.add_parser("check", help="校核输出目录（schema + 语义）")
    c.add_argument("out")
    a = ap.parse_args(argv)

    if a.cmd == "check":
        errs = check_dir(a.out)
        if errs:
            for e in errs:
                print("✗", e, file=sys.stderr)
            print(f"校核不通过：{len(errs)} 项", file=sys.stderr)
            return 1
        print("校核通过")
        return 0

    log = (lambda m: None) if a.quiet else (lambda m: print(m, file=sys.stderr, flush=True))
    t0 = time.time()
    try:
        ppath = a.params if a.params else (DEFAULT_PARAMS if DEFAULT_PARAMS.exists() else None)
        params = load_params(ppath)
        bi = load_batch(a.batch_dir, params["row_sum_tol_mw"])
        active = {t: any(abs(g.P[:, k]).max() > 0 for g in bi.groups) for k, t in enumerate(TYPES)}
        alloc = load_instances(a.instances, bi.registry, active)
    except (InputError, AllocError, ParamError) as e:
        print(f"输入错误：{e}", file=sys.stderr)
        return 2
    log(f"读入 {len(bi.groups)} 组；参数 {ppath or '默认'}；电量误差口径 {params['energy_err_basis']}")
    res = build_sections(bi, alloc, params, log=log)
    manifest = write_outputs(a.out, bi, alloc, params, res)
    c = manifest["counts"]
    print(f"断面 {c['total']} 张（极值 {c['extreme']}、聚类 {c['cluster']}、方式补充 {c['mode']}）"
          f"→ {a.out}（{time.time() - t0:.0f} s）")
    for w in manifest["warnings"]:
        print("⚠", w, file=sys.stderr)
    errs = check_dir(a.out)
    if errs:
        for e in errs:
            print("✗", e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
