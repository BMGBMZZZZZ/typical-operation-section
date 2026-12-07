# 输入：第 1 步的场景合并有功表 p_curves（第 2 步读法）

> 版本 v0.4（对齐 fsm-mg v0.22；fsm-mg v0.23 只改调度数值，产物格式不变，本契约照常适用）。标注只针对本版：🆕 = 新增，✏️ = 修改。
> 第 2 步**只读第 1 步批算的 p_curves 产物**，不再读逐场景交付包。模板、场景、最恶劣事件的选择都由第 1 步完成，第 2 步不重复。
> ✏️ v0.3 中“待第 1 步补”的字段已在 fsm-mg v0.22 全部落地（fsm-mg `docs/step1-design.md` §9.5、§9.5.1，例 43）；格式以 fsm-mg 文档为准（main 分支）。
> ✏️ 本版要点：新增第四个文件 `p_curves_mode_reps.csv`，方式补充断面改从它取；事件组 `probability` 固定为 null；window 组只用 `windows_h` 内的小时；自检不通过的产物不得使用。

## 产出方式（在 fsm-mg 仓库中）

```bash
python -m fsm_mg batch <含 p_curves 块的 batch.json> --out <dir>
```

示例：`examples/m5_batch/batch_p_curves.json`（气象先用 `python examples/m5_batch/make_weather.py` 生成）。产物在 `<dir>/` 下。

🆕 batch.json 的 `p_curves` 块可选键 `rep_min_dt_h`（h，> 0，默认 null）：只影响 `p_curves_mode_reps.csv` 的代表段选取，见下文；其余三个文件不受影响（逐字节相同）。

## 第 2 步读取的四个文件 ✏️

| 文件 | 内容 |
|---|---|
| `p_curves.csv` | 8760 h 表，第一列 `hour`；每组 14 列，顺序为 7 个 P 列 + 7 个状态列（见下） |
| `batch_summary.json` → `p_curves` | 组的元数据、元件额定值表、自检结果（见下） |
| `p_curves_modes.csv` | 运行方式清单与统计（每组每种方式一行） |
| 🆕 `p_curves_mode_reps.csv` | 运行方式代表时段（每种方式最多 4 行）；**方式补充断面从这里取** |

### `p_curves.csv`

每组 14 列，列名 `<组名>__<列>`：

| 列 | 取值 | 规则 |
|---|---|---|
| `P_PV`、`P_WT`、`P_BESS`、`P_DG`、`P_GRID`、`P_LOAD_IMP`、`P_LOAD_NON` | MW | 与该小时重叠的段按时长加权的小时平均；7 列之和 ≈ 0 |
| ✏️ `STATE` | G / I / D / B | 该小时内**累计占时最长**的第 1 层状态（第 2 层码取前缀）；占时相同取该小时内先出现的 |
| ✏️ `MIXED` | 0 / 1 | 该小时内出现的（第 1 层状态, ON_PV, ON_WT, ON_BESS, ON_DG）组合多于一种为 1 |
| ✏️ `ON_PV`、`ON_WT`、`ON_BESS`、`ON_DG` | 0 / 1 | 取 **STATE 下累计占时最长的那一种投运组合**（并列取先出现的），保证 ON_* 属于 STATE 本身。口径与交付包 `on__X` 相同：D 态全 0；B 态并入前新能源 0；储能看 PCS 是否在役（不看调度功率）；柴发看是否有机组在线。铭牌为 0 的 PV / WT 恒为 0 |
| ✏️ `SOC` | soc_min…soc_max | 小时末全站 SOC（0~1） |

### `batch_summary.json` → `p_curves`

| 键 | 内容 |
|---|---|
| `template`、`curtail_split`、`sign`、`elements` | 同 v0.3 |
| `groups[]` | `name`、`scenario`、`template`、`plan`；事件组另有 `window_h`、`rule`（`MAX_IMPORT_EVENT` 另有 `p_grid_peak_mw`） |
| ✏️ `groups[].scenario_class` | `year` / `window`（压力窗口场景与两个事件组为 `window`） |
| ✏️ `groups[].base_group` | window 组的基准组名（压力窗口 = 嵌入场景；事件组 = 来源场景）；year 组为 null |
| ✏️ `groups[].windows_h` | `[[h0, h1), …]`；压力窗口取到恢复段结束，事件组同 `window_h`；year 组为 `[]` |
| ✏️ `groups[].probability` | 场景组：TMY 为 1.0，其余为用户填写值或 null。**事件组固定为 null**（fsm-mg 问题 22a）。注意与交付包事件窗口包的口径不同，第 2 步以本值为准 |
| ✏️ `registry` | `PV`、`WT`、`LOAD_IMP`、`LOAD_NON`：`rated_MW`（铭牌）；`BESS`：`rated_MW`、`E_MWh`、`soc_min`、`soc_max`；`DG`：`rated_MW`（单台 × 台数）、`unit_MW`、`n_units`；`GRID`：`import_max_MW`、`export_max_MW` |
| 🆕 `modes_file`、`reps_file`、`state_columns`、`rep_min_dt_h` | 文件名、状态列后缀、所用门槛（null = 未设） |
| 🆕 `checks` | 自检 P1–P8：`passed`、`items[]`、`p_columns_sha256` |

### `p_curves_modes.csv`

按引擎原始分段（不做小时平均），每组每种出现过的（第 1 层状态, ON_PV, ON_WT, ON_BESS, ON_DG）组合一行。

| 列 | 含义 |
|---|---|
| `group, state, on_PV, on_WT, on_BESS, on_DG` | 方式键 |
| `duration_h` | 累计时长；window 组只计窗口内 |
| `n_segments` | 引擎段数（不是连续区间数） |
| `rep_t_start_h … rep_SOC` | 旧规则代表段（P_BESS 最大 → \|P_GRID\| 大 → 最早）。✏️ **只为兼容保留，第 2 步不用它取断面**，改用 `p_curves_mode_reps.csv` |

### 🆕 `p_curves_mode_reps.csv`

长表，与 `p_curves_modes.csv` 同一套方式键和窗口。

| 列 | 含义 |
|---|---|
| `group, state, on_PV, on_WT, on_BESS, on_DG` | 方式键，与 `p_curves_modes.csv` 一一对应 |
| `rep_kind` | `BESS_DIS_MAX`（放电最大）、`BESS_CH_MAX`（充电最大）、`IMPORT_MAX`（下网最大）、`EXPORT_MAX`（上网最大）；同一段代表多项时按此次序以 `;` 连接；一项都不生效时为 `IDLE` |
| `t_start_h, dt_h` | 代表段（window 组为窗口内的段片） |
| `P_PV … P_LOAD_NON` | 代表段的 7 个 P（**段值，不是小时平均**），符号同上 |
| `SOC` | 代表段末 SOC |
| `below_min_dt` | 1 = 设了门槛但该指标没有达标的段，已退回全部段选取 |

选段规则：沿指标方向的 P 最大；并列时取时长较长的，再取最早。设了 `rep_min_dt_h` 时短于门槛的段不参与，没有达标段时退回并标 1。

**读这张表须知**（fsm-mg §9.5.1“对接说明”）：
1. **每种方式最多 4 行，不是固定 4 行**。只出生效的指标：某方向的功率在该方式里从未出现（例如孤网 P_GRID 恒为 0，没有下网 / 上网两项）就不出这一行。缺行表示“没有这个方向的功率”，不是数据缺失。4 项都不生效（例如 D 态全 0）时出一行 `IDLE`（最长段），保证每种方式至少一行。
2. **断面以本表为准**。本表与 `p_curves_modes.csv` 的“放电最大”可能选到不同的段（两表并列规则不同，极值本身相同）；`p_curves_modes.csv` 只作方式清单与统计。
3. **门槛默认不开，可能出现秒级段**，但只在它本身就是该方向极值时出现。示例中 `MAX_IMPORT_EVENT` 的 G 方式充电最大 −1.8441 MW 只持续 0.007389 h（约 27 s，SOC 充满前的一段）。稳态断面需要排除短时过渡段时，在 batch 中设 `rep_min_dt_h`，或由第 2 步对 `dt_h` 过短的行另行处理。

## 约定

- 符号（采用 p_curves 口径）：**正 = 向系统发出，负 = 从系统吸收**。P_BESS 放电为正，P_GRID 下网为正、上网为负，负荷为负。单位 MW、h。
- `p_curves.csv` 每行 1 h，权重即小时数；7 列之和 ≈ 0（fsm-mg 自检 `max_abs_row_sum_mw` < 1e-6 是写出前的值；CSV 每格 6 位小数，读回后 ≤ 4×10⁻⁶，第 2 步按 4×10⁻⁶ 校核）。
- 弃电在第 1 步按 batch 的 `p_curves.curtail_split` 分摊到 PV / WT（fsm-mg 问题 14 移交的“次序”在这里按项目设定），第 2 步只记录，不重分摊。
- ✏️ `probability`：TMY 为 1.0，其余场景组为用户填写值或 null，**事件组为 null**；不跨场景加权（fsm-mg 问题 10），null 不当作 1.0。
- ✏️ **window 组只用 `windows_h` 内的小时**。window 组（压力窗口场景、`WORST_EVENT`、`MAX_IMPORT_EVENT`）的 8760 h 列在窗口外与其基准组逐小时相同；聚类、计小时数时若读整年，窗口外的小时会被重复计入。
- 🆕 **MIXED = 1 的小时**：7 个 P 是小时平均，可能与 STATE / ON_* 不自洽（例：复网小时 STATE = G、ON_DG = 0，但 P_DG > 0）。按过渡态单独处理，不要直接当作该 STATE 的稳态断面。
- 🆕 **先看自检**：`batch_summary.json` 的 `p_curves.checks.passed` 为 false（此时 fsm-mg 批算退出码为 1）的产物不得使用。P1–P8 的内容见 fsm-mg §9.5.1。

## 第 1 步不提供、由第 2 步处理的信息 🆕

fsm-mg 问题 22b 确认：以下信息第 1 步不进 p_curves，移交第 2 步（断面抽取）处理。需要时向第 1 步提列需求（引擎已有数据），或从交付包 `state`、`ext__dg_units_on` 取。

| 信息 | 影响 |
|---|---|
| 第 2 层状态码（如 `G_N1`、`I_DG_N1`） | `G_N1`（并网点降额）在工程上对应主变或进线 N-1，相应小时应换 N-1 拓扑 |
| 柴发在线台数 | 孤网最小 / 最大短路方式（保护灵敏度、开断能力），柴发负载率与旋转备用 |

第 2 步 v0.7 的处理：第 2 层状态码不进本步（能量层事件假设，不代表网架状态；网架 N-1 / N-2 由第 3 步定义）；柴发不按在线台数分层，改为按容量给最小 / 最大运行方式（见 [allocation-input.md](allocation-input.md)“柴发容量”），因此不需要第 1 步补充这两项。

## 不读的文件

逐场景交付包 `balance-output.v1`、`envelope.csv`、`combos.csv`、批算 `sections.json`。
