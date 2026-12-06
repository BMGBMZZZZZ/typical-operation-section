# 对第 1 步（fsm-mg）的补充需求：p_curves 扩展

> 版本 v0.3。第 2 步改为只读 p_curves 产物后，需要第 1 步补以下内容。可直接作为 fsm-mg 编码会话的提示词（见末尾）。
>
> **状态（v0.4）：已在 fsm-mg v0.22 落地**（fsm-mg `docs/step1-design.md` §9.5.1，例 43）。下文保留原文作记录，实现与原文的差异以 fsm-mg 文档和 [contracts/p-curves-input.md](contracts/p-curves-input.md) 为准：
> - ON_* 落实为“STATE 下累计占时最长的投运组合”，保证 ON_* 属于 STATE 本身；`n_segments` 为引擎段数，不是连续区间数。
> - fsm-mg 问题 21：新增 `p_curves_mode_reps.csv`（每种方式按放电 / 充电 / 下网 / 上网最大各一段，并列先比时长，可选门槛 `p_curves.rep_min_dt_h`）；`p_curves_modes.csv` 的 `rep_*` 按原文规则保留，只为兼容。
> - fsm-mg 问题 22：事件组 `probability` 固定为 null；柴发在线台数与第 2 层状态码不进 p_curves，由第 2 步处理。
> - 自检扩为 P1–P8。

## 为什么要补

| 第 2 步要做的事 | 现有 p_curves 缺什么 |
|---|---|
| 按“第 1 层状态 + 投运标志”分层 | 没有状态和投运标志 |
| 排除状态切换的小时（小时平均会摊薄） | 没有“本小时有切换”标记 |
| 聚类特征、断面 SOC | 没有 SOC |
| 标幺化、分摊到实例 | 只有 PV / WT / 负荷的铭牌，没有 BESS / DG / GRID 额定值 |
| 区分 year / window 组、只读窗口内小时 | 场景组没有类别、基准组、窗口 |
| 不丢失小时内的运行方式（如储能单独带孤网的桥接段，对应最小短路方式） | 小时平均后看不到 |

## 提示词（粘贴到 fsm-mg 编码会话）

```text
# 任务：扩展 p_curves 产物，供第 2 步（典型运行断面提取）作为唯一输入

## 背景
第 2 步（仓库 https://github.com/BMGBMZZZZZ/typical-operation-section）改为只读本仓库批算的
p_curves 产物（p_curves.csv + batch_summary.json 的 p_curves 块），不再读逐场景交付包。
模板、场景、最恶劣事件的选择由本步完成，第 2 步不重复。第 2 步按“第 1 层状态 + 各电源投运标志”分层，
每层取极值断面并聚类（权重 = 小时数），并保证每种运行方式至少有一张断面。
请在不改变现有 7 列数值的前提下补充以下内容；交付包 balance-output.v1 不变。

## 1. p_curves.csv 每组新增 7 列（放在该组 7 个 P 列之后）
- <组>__STATE：该小时内占时最长的第 1 层状态（G / I / D / B；第 2 层码取前缀）；
  并列时取该小时内较早的那个。
- <组>__MIXED：本小时内第 1 层状态或任一投运标志发生变化为 1，否则为 0。
- <组>__ON_PV、<组>__ON_WT、<组>__ON_BESS、<组>__ON_DG：投运标志 0/1，
  取与 STATE 同一个“占时最长的时段”的值；口径与交付包 on__X 相同（D 态全 0，B 态并入前新能源 0）。
- <组>__SOC：小时末全站 SOC（0~1）。

## 2. 新文件 p_curves_modes.csv（运行方式清单）
按原始时段（不做小时平均），对每组列出出现过的每一种（第 1 层状态, ON_PV, ON_WT, ON_BESS, ON_DG）
组合，每种一行。列：
group, state, on_PV, on_WT, on_BESS, on_DG, duration_h（累计时长）, n_segments,
rep_t_start_h, rep_dt_h, rep_P_PV, rep_P_WT, rep_P_BESS, rep_P_DG, rep_P_GRID, rep_P_LOAD_IMP, rep_P_LOAD_NON, rep_SOC
代表时段 rep_* 取该组合中 P_BESS 最大的时段（并列取 |P_GRID| 大者，再并列取最早）；
符号与 p_curves.csv 相同（发出为正、吸收为负）。
window 组（压力窗口场景、WORST_EVENT、MAX_IMPORT_EVENT）只统计窗口内的时段。

## 3. batch_summary.json 的 p_curves 块补充
- groups[] 每组加：scenario_class（year / window）、base_group（window 组的基准组名，year 组为 null）、
  windows_h（[[h0, h1), …]，year 组为 []；压力窗口场景取窗口到恢复段结束；事件组沿用 window_h）、
  probability（与交付包口径相同：TMY 1.0，其余为用户填写值或 null）。
- registry：元件额定值表，每类一条：
  PV、WT（铭牌 rated）、BESS（rated_MW、E_MWh、soc_min、soc_max）、DG（rated_MW = 单台 × 台数、unit_MW、n_units）、
  GRID（import_max_MW、export_max_MW）、LOAD_IMP、LOAD_NON（铭牌 rated）。
- modes_file: "p_curves_modes.csv"。

## 4. 自检（写入 batch_summary.json 的 p_curves.checks，任一不通过即批算退出码 1）
- 新增 7 列无空值；ON_* ∈ {0,1}；STATE ∈ {G,I,D,B}；SOC ∈ [soc_min, soc_max]。
- STATE = D 且 MIXED = 0 的小时：ON_* 全为 0，7 个 P 全为 0。
- STATE ∈ {I,B} 且 MIXED = 0 的小时：P_GRID = 0。
- p_curves_modes.csv：每组 year 组的 duration_h 之和 = 8760，window 组 = 窗口小时数之和；
  每行代表时段 7 个 P 之和 |·| ≤ 1e-6。
- 原有 7 列与 v0.21 输出逐字节相同（只新增列与文件）。

## 5. 文档与测试
- 更新 docs/step1-design.md §9.5 与 README；版本号递增，写明本次改动。
- 用 examples/m5_batch/batch_p_curves.json 生成一次，附手算核对：任取一个含离网的小时，
  手工核对 STATE、MIXED、ON_*、SOC；任取一种运行方式，核对 duration_h。
- 不要直接推到 main，在分支上提交后告诉我。
```
