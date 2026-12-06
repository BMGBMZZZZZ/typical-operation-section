# 输出契约 sections.v1（草案）

> 版本 v0.4 草案。✏️ 本次：方式补充断面取自 `p_curves_mode_reps.csv`（`criteria` 记 `rep_kind`）；`source` 加 `mode_reps_sha256` 与 `rep_min_dt_h`；事件组 probability 为 null（对齐 fsm-mg v0.22）。

## 目录 `out/`

| 文件 | 内容 |
|---|---|
| `manifest.json` | 元数据、来源、参数、统计与校核结果 |
| `instances.json` | 元件实例表（补上最终分摊系数） |
| `sections.json` | 断面列表 |
| `sections.csv` | 同一内容的宽表，每行一个断面 |

## manifest.json

```jsonc
{
  "schema": "sections.v1",
  "source": {"batch_summary_sha256": "...", "p_curves_sha256": "...", "modes_sha256": "...", "mode_reps_sha256": "...",
             "template": "reserve_first__load_following", "curtail_split": "pro_rata",
             "rep_min_dt_h": null,
             "groups": [{"name": "TMY", "scenario_class": "year", "probability": 1.0}]},
  "instances_sha256": "...",
  "params": {"short_stratum_share": 0.01, "energy_err_max": 0.02, "ldc_nrmse_max": 0.05,
             "warn_total": 100, "extreme_criteria": ["max_import", "max_export", "max_net_load",
             "min_net_load", "max_bess_discharge", "max_bess_charge"]},
  "sign": "+ delivers into the system, - absorbs; P_BESS discharge +, P_GRID import +, loads -",
  "counts": {"extreme": 0, "cluster": 0, "mode": 0, "total": 0},
  "validation": [{"group": "TMY", "stratum": "G|1|1|1|0", "hours": 0, "k": 0,
                  "energy_err_max": 0.0, "ldc_nrmse": 0.0, "passed": true}],
  "coverage": {"modes_total": 0, "modes_covered": 0},
  "warnings": [],
  "code_version": "<git commit>"
}
```

## sections.json（每个断面一条）

| 字段 | 说明 |
|---|---|
| `section_id` | 唯一编号，如 `S001` |
| `kind` | `extreme` / `cluster` / `mode` |
| `criteria` | kind = extreme：极值判据列表；✏️ kind = mode：`p_curves_mode_reps.csv` 该行的 `rep_kind` 拆分后的列表（`BESS_DIS_MAX` / `BESS_CH_MAX` / `IMPORT_MAX` / `EXPORT_MAX` / `IDLE`）；kind = cluster 为空 |
| `group`、`scenario`、`scenario_class` | 来源组 |
| `hour` | p_curves 中的小时（0…8759）；kind = mode 时为 null |
| `t_start_h`、`dt_h` | kind = mode 时为代表段（✏️ 取自 `p_curves_mode_reps.csv`，可能是秒级段）；其余为 hour 与 1 |
| `state`、`stratum` | 第 1 层状态与分层键 |
| `grid_connected` | state = G 为 true |
| `on` | `{PV, WT, BESS, DG: 0/1}` |
| `reference_source` | 推导：G → GRID；I / B 且 ON_BESS = 1 → BESS；否则 DG |
| `P_MW` | `{instance_id: MW}` |
| `P_type_MW` | `{PV, WT, BESS, DG, GRID, LOAD_IMP, LOAD_NON: MW}` |
| `SOC` | 全站 SOC |
| `weight_h` | 聚类 = 簇内小时数；极值、方式补充 = 0（极值同时是 medoid 时记簇权重） |
| `probability` | 来源组的值原样写出，可能为 null（✏️ 事件组恒为 null），不用于跨场景加权 |
| `cluster` | kind = cluster 时：`members`、`P_type_range_MW`（簇内各类型最小、最大值） |

## 约定

- 单位 MW、h；**正 = 向系统发出，负 = 从系统吸收**（P_BESS 放电为正，P_GRID 下网为正，负荷为负）。
- 极值与聚类断面是 p_curves 中真实存在的小时；方式补充断面是第 1 步原始时段；7 个 P 之和 ≈ 0。
- 不含：母线、开关、Q / cosφ、等效机组容量、网损、平衡节点设置。
