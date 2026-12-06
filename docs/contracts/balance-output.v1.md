# 输入：第 1 步交付包 balance-output.v1（第 2 步读法）

> 契约原文以 fsm-mg 仓库 `docs/contracts/balance-output.v1-requirements.md` 为准；与状态机内部量的对应见 fsm-mg `docs/step1-design.md` §10.5，导出范围见 §9.3。本文件只写**第 2 步用到哪些字段、怎么解释**。

## 产出方式（在 fsm-mg 仓库中）

| 命令 | 产出 |
|---|---|
| `python -m fsm_mg package examples/m7_package/package.json --out <dir>` | 一组场景的包（一周样例已在 `examples/m7_package/out/`：year + window 各一个） |
| `python -m fsm_mg batch <batch.json> --out <dir>`（batch.json 含 `package` 块） | `<dir>/package/<scenario_id>/`：每个（场景, 模板）的基准包 + 确定性最恶劣 + 前 `export_top` 个最差事件组合 |
| `python -m fsm_mg check <包目录>` | 对已有包单独自检 |

## 第 2 步用到的字段

| 文件 | 字段 | 用途 |
|---|---|---|
| manifest.json | `scenario_id`、`scenario_class`、`base_scenario_id`、`windows[]`、`pool`、`probability`、`horizon_min`、`sign_convention`、`ext.template` | 分组（模板、year / window）、窗口段筛选、追溯 |
| elements.json | `type_id`、`kind`、`rated_MW`、`unit_rated_MW`、`n_installed`、`soc_min`、`soc_max` | 标幺化、分摊、校核 |
| states.json | `code`、`layer`、`grid_connected` | 第 1 层状态解析 |
| timeseries.csv | `interval_id`、`t_start_min`、`t_end_min`、`duration_h`、`state`、`grid_connected`、`event_id`、`window_id`、各 `P__X__MW`、`on__X`、`SOC__ESS`、`reference_source`、`binding`、`residual_MW` | 分层、聚类、极值、权重 |
| events.csv | `event_id`、`type`、`t_min`、`affected`、`state_before`、`state_after` | 事件断面归类 |
| snapshots.csv | `snapshot_id`、`event_id`、`kind`（PRE / POST）及与 timeseries 相同的列 | 事件断面取值（取 POST） |
| checks.json | C01–C10 结果 | 不合格即停 |

## 已知取值规则（来自 fsm-mg 实现，第 2 步须遵守）

- 符号：发电、储能放电、并网点下网为正；负荷以消耗为正。单位 MW / MWh / min。
- 第 1 层状态 G / I / D / B；第 2 层为“第 1 层 + 至多一个设备事件”，如 `G_N1`、`I_DG_N1`、`I_ESS_DR`、`G_RE_DROP`。
- D 态：所有电源 `on = 0`，`reference_source` 为空。B 态并入前新能源 `on = 0`。
- `reference_source`：G → GRID；I、B → ESS（储能在役时）；I 态无在役储能 → DG。
- `rated_MVA` 暂等于 `rated_MW`（PF = 1 占位），第 2 步不使用。
- `probability`：TMY 为 1.0，其余未给时为 null。
- 事件组合一律导出为 window 包，基准为年级基准包；其窗口 = 事件窗口。
- `P__LOSS__MW` 为 0。
