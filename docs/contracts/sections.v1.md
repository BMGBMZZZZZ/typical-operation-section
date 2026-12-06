# 输出契约 sections.v1（草案）

> 版本 v0.1 草案。字段名在第 2 步编码时可能微调；定稿后补 `contracts/sections.v1.schema.json`（JSON Schema 2020-12）。

## 目录

每个模板一个目录：`out/<template>/`

| 文件 | 内容 |
|---|---|
| `manifest.json` | 元数据、来源、门槛、统计与校核结果 |
| `instances.json` | 元件实例表（与输入的 `config/instances.json` 一致，补上计算出的分摊系数） |
| `sections.json` | 断面列表 |
| `sections.csv` | 同一内容的宽表（每行一个断面，便于人工查看） |

## manifest.json

```jsonc
{
  "schema": "sections.v1",
  "template": "reserve_first__load_following",
  "sources": [                       // 本次读入的全部第 1 步包
    {"scenario_id": "...", "scenario_class": "year", "pool": "typical",
     "probability": 1.0, "checks_passed": true, "manifest_sha256": "..."}
  ],
  "instances_sha256": "...",
  "params": {"curtail_split": "pro_rata", "short_state_share": 0.01, "energy_err_max": 0.02, "ldc_nrmse_max": 0.05,
             "warn_total": 100, "extreme_criteria": ["max_import", "max_export", "max_net_load",
             "min_net_load", "max_ess_discharge", "max_ess_charge"]},
  "counts": {"extreme": 0, "event": 0, "cluster": 0, "total": 0},
  "validation": [                    // 每个（year 场景, 层）一条
    {"scenario_id": "...", "stratum": "G|PV1|WIND1|ESS1|DG0", "hours": 0.0, "k": 0,
     "energy_err_max": 0.0, "ldc_nrmse": 0.0, "passed": true}
  ],
  "warnings": [],
  "code_version": "<git commit>"
}
```

## instances.json

每个实例一条：`instance_id`、`type_id`、`kind`、`rated_MW`、`rated_MVA`、`share`（最终使用的分摊系数）。

## sections.json（每个断面一条）

| 字段 | 说明 |
|---|---|
| `section_id` | 唯一编号，如 `S001` |
| `kind` | `extreme` / `event` / `cluster` |
| `criteria` | 极值判据列表（kind = extreme 时非空） |
| `event_type`、`event_id`、`state_before` | kind = event 时填写；取的是 POST 快照 |
| `scenario_id`、`scenario_class`、`pool` | 来源包 |
| `interval_id`、`t_start_min`、`duration_h` | 代表区间（事件断面为快照时刻，duration_h = 0） |
| `state`、`stratum` | 状态码与分层键 |
| `grid_connected` | true / false |
| `on` | `{type_id: 0/1}` 各电源投运标志 |
| `reference_source` | 并网时 GRID；孤网时为维持电压 / 频率的电源类型 |
| `P_MW` | `{instance_id: MW}` 各实例有功，符号沿用第 1 步 |
| `P_type_MW` | `{type_id: MW}` 类型级有功（核对用） |
| `P_GRID_MW` | 并网点有功，下网为正 |
| `SOC` | `{type_id: 0~1}` 储能 SOC |
| `weight_h` | 聚类断面 = 簇内区间时长之和；极值、事件断面 = 0（若同时是某簇 medoid，记该簇权重） |
| `probability` | 来源场景 manifest 中的值，原样写出（TMY 为 1.0，其余可能为 null）；不用于跨场景加权 |
| `cluster` | kind = cluster 时：`members`（区间数）、`P_type_range_MW`（簇内各类型 P 的最小值、最大值） |
| `binding` | 第 1 步该区间的约束触发代码 |
| `ext` | 原样带出的扩展信息（如 `dg_units_on`），第 3 步可选用 |

## 约定

- 单位 MW；符号：发电、储能放电、并网点下网为正，负荷以消耗为正。
- 每个断面都是第 1 步中真实存在的区间（medoid），铜板模型下 ΣP = 0。
- 不含：母线、开关、Q / cosφ、等效机组容量、网损、平衡节点设置。
