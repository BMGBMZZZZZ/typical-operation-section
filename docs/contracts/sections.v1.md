# 输出契约 sections.v1

> 版本 v0.6（与 `tos` v0.6.0 的实际输出一致）；🆕 v0.7 计划变更见下一节。✏️ 本次：`params.energy_err_basis` 默认 `load`；`validation[]` 增加 `energy_err_own`；示例数值更新。v0.5：删除“草案”；字段与程序输出逐项对齐；manifest 增加 `weight_check`、`extremes`、`input_checks`、`counts.extreme_criteria_sections`，`params` 增加 `k_max`、`energy_err_basis`、容差；`validation` 增加 `hours_mixed`、`energy_err`（逐类）、`reason`；`coverage` 增加 `rule`、`supplemented`、`uncovered`；`source.groups[]` 增加 `scenario`、`base_group`、`windows_h`、`hours`；`instances.json`、`sections.json` 外层加 `schema` 字段；极值兼 medoid 的断面记 `kind = cluster`。
>
> 机器可读定义：`tos/schemas/sections.v1.schema.json`（JSON Schema 2020-12），运行时复制到 `out/contracts/sections.v1.schema.json`。根对象把三个 JSON 文件合并校验：`{manifest, instances, sections}`；单个文件可用 `$defs/manifest`、`$defs/instancesFile`、`$defs/sectionsFile` 校验。

## 🆕 v0.7 计划变更（待实现，下文字段表仍为 v0.6 实际输出）

| 位置 | 变更 |
|---|---|
| 输入 | `config/instances.json` 改为 `config/allocation.json`（allocation.v1：各类馈线数 n + 规则，见 [allocation-input.md](allocation-input.md)） |
| `instances.json` | 改为馈线表：`instance_id`（馈线编号，如 `PV-F1`）、`type_id`、`share`（最终分配系数）、`rule`；`rated_MW` 删除（馈线额定在拓扑层标注） |
| `sections.json` 每个断面 | `P_MW` 的键改为馈线编号（N-0）；新增 `grid_forming`（构网馈线编号列表：G → GRID 馈线；I / B 且 ON_BESS = 1 → 储能馈线，默认全部；否则柴发馈线）；新增 `DG_capacity_MW`（`{min, max}`，ON_DG = 0 为 null）、`DG_loading`（`{min_mode, max_mode}`）、`DG_low_loading`（最大方式负载率 < 门槛为 true） |
| `manifest.json` | `instances_sha256` 改为 `allocation_sha256`；新增 `dg`：`P_DG_max_MW`、`unit_MW`、`rho_max`、`C_min_MW`、`C_max_MW`、`low_loading` |
| `sections.csv` | 馈线列 `P__<馈线编号>`；新增 `grid_forming`、`DG_C_min_MW`、`DG_C_max_MW`、`DG_low_loading` 列 |
| 不变 | 断面选取（极值 / 聚类 / 方式补充）、权重、校核、其余字段 |

## 目录 `out/`

| 文件 | 内容 |
|---|---|
| `manifest.json` | 元数据、来源、参数、统计与校核结果 |
| `instances.json` | `{"schema": "sections.v1", "instances": [...]}`：元件实例表（最终分摊系数） |
| `sections.json` | `{"schema": "sections.v1", "sections": [...]}`：断面列表 |
| `sections.csv` | 同一内容的宽表，每行一个断面 |
| `contracts/sections.v1.schema.json` | JSON Schema |

## manifest.json

```jsonc
{
  "schema": "sections.v1",
  "source": {
    "batch_summary_sha256": "…", "p_curves_sha256": "…", "modes_sha256": "…", "mode_reps_sha256": "…",
    "p_columns_sha256": "…",                       // 第 1 步 checks 中的 P 列投影摘要
    "template": "reserve_first__load_following", "curtail_split": "pro_rata", "rep_min_dt_h": null,
    "groups": [{"name": "TMY", "scenario": "TMY", "scenario_class": "year", "base_group": null,
                "windows_h": [], "probability": 1.0, "hours": 8760}]
  },
  "instances_sha256": "…",
  "params": {"short_stratum_share": 0.01, "energy_err_max": 0.02, "ldc_nrmse_max": 0.05, "warn_total": 100,
             "k_max": 40, "energy_err_basis": "load", "row_sum_tol_mw": 4e-6, "active_eps_mw": 1e-9,
             "tie_eps_mw": 1e-9,
             "extreme_criteria": ["max_import", "max_export", "max_net_load", "min_net_load",
                                  "max_bess_discharge", "max_bess_charge"]},
  "sign": "+ delivers into the system, - absorbs; P_BESS discharge +, P_GRID import +, loads -",
  "counts": {"extreme": 10, "cluster": 30, "mode": 4, "total": 44, "extreme_criteria_sections": 10},
  "validation": [{"group": "TMY", "stratum": "G|1|1|1|0", "hours": 8760, "hours_mixed": 0, "k": 11,
                  "energy_err_max": 0.0122, "energy_err": {"PV": 0.0122, "...": 0.0},
                  "energy_err_own": {"BESS": 0.0729, "PV": 0.053, "...": 0.0}, "ldc_nrmse": 0.0395,
                  "passed": true, "reason": null}],
  "weight_check": [{"group": "TMY", "hours_total": 8760, "hours_clustered": 8760, "weight_sum_h": 8760.0,
                    "hours_short_strata": 0, "hours_D": 0}],
  "coverage": {"rule": "per (group, mode)", "modes_total": 9, "modes_covered": 9,
               "supplemented": [{"group": "WORST_EVENT", "stratum": "G|1|1|1|0", "n_sections": 1}],
               "uncovered": []},
  "extremes": [{"stratum": "G|1|1|1|0", "criterion": "max_import", "group": "MAX_IMPORT_EVENT",
                "hour": 3956, "value_MW": 4.0}],
  "input_checks": {"max_abs_row_sum_mw": 1.0e-6, "row_sum_tol_mw": 4e-6},
  "warnings": [],
  "code_version": "tos 0.6.0 @ <git commit>"
}
```

| 字段 | 说明 |
|---|---|
| `params` | 全部门槛与容差。`short_stratum_share`、`energy_err_max`、`ldc_nrmse_max`、`warn_total`、`k_max` 为**假设值** |
| `counts.extreme_criteria_sections` | `criteria` 非空的小时断面数（含极值兼 medoid 的 cluster 断面），即“技术判定用”的断面数 |
| `validation[]` | 每个聚类层一条。`energy_err` 为逐类电量误差（按 `energy_err_basis` 的分母，默认 `load` = 层内负荷电量），`energy_err_max` 为其最大值，参与判定；`energy_err_own` 为各类按自身 Σ\|P\| 的误差，只记录不判定；`passed` = 两项门槛都满足；`reason`：null / `k_max`（到上限仍不达标）/ `saturated`（再加代表点无收益）/ `no_candidate`（层内全是 MIXED 小时） |
| `weight_check[]` | 每个 year 组：`weight_sum_h` = Σ该组 weight_h，须等于 `hours_clustered`；`hours_clustered + hours_short_strata + hours_D = hours_total` |
| `coverage` | `p_curves_modes.csv` 中非 D 的（组, 方式）行数与已覆盖行数；`supplemented` 为补了方式断面的（组, 方式） |
| `extremes[]` | 逐层逐判据的选取明细（`value_MW` 按 p_curves 符号：上网、充电、净负荷最小为负值），供第 5 步回补判据时对照 |
| `warnings` | 第 1 步代表段 `below_min_dt = 1`、实例额定与 registry 不一致、聚类未达标、短时层小时、总数超限等 |

## instances.json

| 字段 | 说明 |
|---|---|
| `instance_id` | 最小可挂接单元编号（与拓扑无关，所有主接线方案共用） |
| `type_id` | `PV` / `WT` / `BESS` / `DG` / `GRID` / `LOAD_IMP` / `LOAD_NON` |
| `rated_MW` | 实例额定（可为 null，例如唯一的并网点） |
| `share` | 最终分摊系数，同类之和 = 1 |

## sections.json（每个断面一条）

| 字段 | 说明 |
|---|---|
| `section_id` | `S001` 起编号；按 kind（extreme → cluster → mode）、组次序、层、起点排序 |
| `kind` | `extreme` / `cluster` / `mode`。极值小时同时是 medoid 时记 `cluster` |
| `criteria` | extreme：极值判据列表（`max_import` / `max_export` / `max_net_load` / `min_net_load` / `max_bess_discharge` / `max_bess_charge`）；cluster：通常为空，兼极值时列出判据；mode：`p_curves_mode_reps.csv` 该行 `rep_kind` 拆分后的列表（`BESS_DIS_MAX` / `BESS_CH_MAX` / `IMPORT_MAX` / `EXPORT_MAX` / `IDLE`） |
| `group`、`scenario`、`scenario_class` | 来源组 |
| `hour` | p_curves 中的小时（0…8759）；mode 为 null |
| `t_start_h`、`dt_h` | mode：代表段（取自 `p_curves_mode_reps.csv`，可能不足 1 h）；其余为 `hour` 与 1.0 |
| `state` | G / I / B（D 态不出断面） |
| `stratum` | 分层键 `STATE|ON_PV|ON_WT|ON_BESS|ON_DG`，如 `G|1|1|1|0` |
| `grid_connected` | state = G 为 true |
| `on` | `{PV, WT, BESS, DG: 0/1}` |
| `reference_source` | G → `GRID`；I / B 且 ON_BESS = 1 → `BESS`；I / B 且 ON_BESS = 0、ON_DG = 1 → `DG`；都不在线 → null（并告警） |
| `P_MW` | `{instance_id: MW}`，同类实例之和 = 该类 P |
| `P_type_MW` | `{PV, WT, BESS, DG, GRID, LOAD_IMP, LOAD_NON: MW}`，之和 \|·\| ≤ `row_sum_tol_mw` |
| `SOC` | 全站 SOC（hour：小时末；mode：段末） |
| `weight_h` | cluster：簇内小时数（含 MIXED 小时）；extreme、mode：0 |
| `probability` | 来源组的值原样写出，可能为 null（事件组恒为 null），不用于跨场景加权 |
| `cluster` | cluster：`{members: [小时…], P_type_range_MW: {类型: [最小, 最大]}}`；其余为 null |

## sections.csv

列：`section_id, kind, criteria（; 连接）, group, scenario, scenario_class, hour, t_start_h, dt_h, state, stratum, grid_connected（1/0）, ON_PV, ON_WT, ON_BESS, ON_DG, reference_source, P_PV … P_LOAD_NON, P__<instance_id>…, SOC, weight_h, probability, n_members`。空值写空串；簇成员列表只在 JSON 中给出。

## 约定

- 单位 MW、h；**正 = 向系统发出，负 = 从系统吸收**（P_BESS 放电为正，P_GRID 下网为正，负荷为负）。
- 极值与聚类断面是 p_curves 中真实存在的小时；方式补充断面是第 1 步原始段；7 个 P 之和 \|·\| ≤ 4×10⁻⁶ MW（p_curves.csv 每格 6 位小数的读回误差）。
- 年值 = 对全部断面 Σ（结果 × weight_h），每个 year 组单独算；技术判定取 `criteria` 非空的断面。
- 不含：母线、开关、Q / cosφ、等效机组容量、网损、平衡节点设置。
