# 输入：第 1 步的场景合并有功表 p_curves（第 2 步读法）

> 版本 v0.3（🆕 本文件替代 v0.2 的 `balance-output.v1.md`）。第 2 步**只读第 1 步批算的 p_curves 产物**，不再读逐场景交付包。模板、场景、最恶劣事件的选择都由第 1 步完成，第 2 步不重复。
> 现有格式见 fsm-mg `docs/step1-design.md` §9.5（v0.20）；标 🆕 的字段由 [docs/step1-request.md](../step1-request.md) 向第 1 步提出，落地后以 fsm-mg 文档为准。

## 产出方式（在 fsm-mg 仓库中）

```bash
python -m fsm_mg batch <含 p_curves 块的 batch.json> --out <dir>
```

示例：`examples/m5_batch/batch_p_curves.json`。产物在 `<dir>/` 下。

## 第 2 步读取的三个文件

| 文件 | 内容 | 状态 |
|---|---|---|
| `p_curves.csv` | 8760 h 有功表：第一列 `hour`；每组 7 列 `<组>__P_PV`、`__P_WT`、`__P_BESS`、`__P_DG`、`__P_GRID`、`__P_LOAD_IMP`、`__P_LOAD_NON` | 已有 |
| | 🆕 每组再加：`<组>__STATE`（该小时内占时最长的第 1 层状态 G / I / D / B）、`<组>__MIXED`（本小时内第 1 层状态或任一投运标志有变化为 1）、`<组>__ON_PV` / `__ON_WT` / `__ON_BESS` / `__ON_DG`（与 STATE 取同一占时最长时段的投运标志）、`<组>__SOC`（小时末全站 SOC） | 待第 1 步补 |
| `batch_summary.json` → `p_curves` | `template`、`curtail_split`、`sign`、`elements`、`groups[]`（name、scenario、template、plan；事件组另有 `window_h`、`rule`） | 已有 |
| | 🆕 `groups[]` 每组再加：`scenario_class`（year / window）、`base_group`（window 组的基准组名）、`windows_h`（[[h0, h1), …]，year 组为 []）、`probability`；🆕 `registry`：元件额定值表（PV / WT / BESS / DG / GRID / LOAD_IMP / LOAD_NON 的 rated_MW，BESS 的 E_MWh、soc_min、soc_max，DG 的单台容量与台数，GRID 的上 / 下网限值） | 待第 1 步补 |
| 🆕 `p_curves_modes.csv` | 运行方式清单：按原始时段（不做小时平均）列出各组出现过的每一种（第 1 层状态, 投运标志）组合，每种一行：group、state、on_PV、on_WT、on_BESS、on_DG、duration_h、n_segments，及代表时段（该组合中 P_BESS 最大者）的 t_start_h、dt_h、7 个 P、SOC | 待第 1 步补 |

## 约定

- 符号（采用 p_curves 口径）：**正 = 向系统发出，负 = 从系统吸收**。P_BESS 放电为正，P_GRID 下网为正、上网为负，负荷为负。单位 MW、h。
- 每行 1 h，权重即小时数；7 列之和 ≈ 0（fsm-mg 自检 `max_abs_row_sum_mw` < 1e-6）。
- 弃电在第 1 步按 batch 的 `p_curves.curtail_split` 分摊到 PV / WT（fsm-mg 问题 14 移交的“次序”在这里按项目设定），第 2 步只记录，不重分摊。
- `probability`：TMY 为 1.0，其余为用户填写值或 null；不跨场景加权（fsm-mg 问题 10）。
- window 组（压力窗口场景、`WORST_EVENT`、`MAX_IMPORT_EVENT`）在窗口外与其基准组逐小时相同，第 2 步只读窗口内的小时。

## 不读的文件

逐场景交付包 `balance-output.v1`、`envelope.csv`、`combos.csv`、批算 `sections.json`。
