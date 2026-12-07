# 输入：功率分配表 allocation.v1

> 版本 v0.7（与 `tos` v0.7.1 的实现一致）。代替 v0.6 及以前的 `config/instances.json`（逐个列实例）。第 2 步的定位：**把第 1 步的类型级有功 P，按你填写的馈线数与规则，分配成 N-0 下逐条馈线的功率分配表**，供各拓扑直接仿真。
> 标“假设值”的数值为行业惯例取值，不是标准条文，可调整。实现：`tos/alloc.py`（读入与校验）、`tos/dg.py`（柴发容量）。
> ✏️ v0.8：**schema 文件 `tos/schemas/allocation.v1.schema.json`**（JSON Schema 2020-12）定义单字段规则，`tos` 读入时先用它校验（装了 jsonschema 用 jsonschema，否则用 `tos/schemacheck.py` 的最小实现），再做下文的跨字段校验。编辑页 `tools/allocation-editor.html` 内嵌同一份 schema（`python tools/sync_schema.py` 同步）。规则与字段不变。

## 文件 `config/allocation.json`

```jsonc
{
  "schema": "allocation.v1",
  "types": {
    "PV":       {"n": 2, "rule": "equal"},
    "WT":       {"n": 1},
    "BESS":     {"n": 2, "rule": "equal", "grid_forming": "all"},
    "DG":       {"n": 1, "rho_max": 1.0, "low_loading": 0.3},
    "GRID":     {"n": 1},
    "LOAD_IMP": {"n": 4, "rule": "equal"},
    "LOAD_NON": {"n": 2, "rule": "weights", "weights": [0.6, 0.4]}
  },
  "names": {"PV": ["PV-F1", "PV-F2"]}
}
```

（即 `config/allocation.example.json`；仓库示例 `config/allocation.json` 为 PV 2、WT 1、BESS 2、DG 1、GRID 1、LOAD_IMP 2、LOAD_NON 2（0.6 / 0.4），不给 `names`。）

| 键 | 必填 | 含义 |
|---|---|---|
| `schema` | 是 | 固定 `"allocation.v1"` |
| `types.<T>.n` | 是 | 该类元件的馈线数，非负整数。7 类（PV、WT、BESS、DG、GRID、LOAD_IMP、LOAD_NON）都要给。DG 为等效机组数，取 0–2。某类在参与本步的小时与方式代表段中 P 恒为 0 时才允许填 0 |
| `types.<T>.rule` | 否 | `equal`（默认，均分 = 每条 1/n）/ `weights`（按 `weights` 分）。以后的规则（优先级、按状态设比例）在此扩展 |
| `types.<T>.weights` | rule = weights 时必填 | 长度 = n，各项 ≥ 0，之和 = 1（容差 1e-9）；rule = equal 时不得给 |
| `types.BESS.grid_forming` | 否 | 孤网（I / B 态）且 ON_BESS = 1 时构网的储能馈线：`"all"`（默认，全部构网，按分配比例分担平衡功率与网损）或非空的储能馈线编号列表（输出按馈线次序） |
| `types.DG.rho_max` | 否 | 柴发允许最大负载率，默认 1.0（已确认），取值 (0, 1]，用于最小方式容量 |
| `types.DG.low_loading` | 否 | 低负载标注门槛，默认 0.3（**假设值**，以厂家数据为准），取值 [0, 1)；只标注，不报错 |
| `types.DG.unit_MW` | 否 | 单台容量（> 0），默认取第 1 步 `registry.DG.unit_MW` |
| `names.<T>` | 否 | 馈线编号（长度 = n，非空字符串，全局唯一，与拓扑侧一致）；不填自动生成 `<T>-F1…Fn` |

键以 `_` 开头或顶层 `note` 视为注释；其他未知键（含 `types.<T>` 内的拼写错误）报错。

## 校验（不通过时 `run` 退出码 2）

分两层（`tos/alloc.py` 与编辑页相同）：① 单字段，由 schema 表达（必填、类型、取值范围、未知键、rule 与 weights 的对应、grid_forming 的形式、names 非空且同类不重复），全部错误一起报；② 跨字段，① 通过后检查（n 不得写成小数如 `2.0`、n = 0 与数据、weights 长度与之和、names 长度与全局唯一、grid_forming 指向储能馈线）。错误带字段位置（如 `types.PV.weights`）。一致性用例：`tests/data/allocation_cases/`。


- 7 类都要给出，不得有未知类型；`n` 为非负整数（布尔、小数、负数都报错），DG 的 n ≤ 2；
- `n = 0` 只允许出现在 P 恒为 0 的类型上（同时检查全部组参与本步的小时与 `p_curves_mode_reps.csv` 各段）；
- `weights` 长度 = n、各项 ≥ 0、之和 = 1；`names` 长度 = n、全局唯一（与其他类型的自动编号也不得重复）；
- `grid_forming` 列表中的编号必须是储能馈线、不重复、非空；
- `rho_max`、`low_loading`、`unit_MW` 的取值范围见上表。

## 分配规则（N-0）

- 每张断面、每类元件：馈线 P = 类型 P × 分配系数（`equal` 为 1/n）；该类最后一条馈线吸收舍入残差，同类馈线之和 = 类型 P（容差 1e-9），符号与类型一致。SOC、投运标志按类型给，不分配。
- **只出 N-0**。网络元件（主变、进线、母线分段、母联）的 N-1 / N-2 不改变馈线注入，由第 3 步用同一张分配表切换拓扑状态计算。
- 负荷馈线不做 n-1 / n-2（已确认）；2N 双路供电“一路带全部负荷”由设计选型保证，不在本流程仿真。
- 储能 PCS 馈线 N-1（剩余 PCS 承担，上限为馈线额定与剩余 PCS 额定）**预留为可选项**，本版不实现；表格式不因此改变。
- 光伏 / 风电馈线退出时出力损失（辐射式）或转供（有联络），属于第 3 步拓扑层判断，本版不处理。
- 输出：`out/instances.json` 为馈线表（`instance_id`、`type_id`、`share`、`rule`）；断面 `P_MW` 的键为馈线编号。见 [sections.v1.md](sections.v1.md)。

## 构网馈线 `grid_forming`

| 断面 | `grid_forming` |
|---|---|
| G 态 | GRID 馈线 |
| I / B 态，ON_BESS = 1 | `types.BESS.grid_forming` 的储能馈线（默认全部） |
| I / B 态，ON_BESS = 0、ON_DG = 1 | 柴发馈线 |
| I / B 态，储能、柴发都不在线 | 空列表（`run` 告警，`check` 报错，需人工确认） |

## 柴发容量（最小 / 最大运行方式）

只对 ON_DG = 1 的断面给出；ON_DG = 0 时为 null。按“理想情况”（不考虑柴发故障，可用容量 = 装机）：

| 量 | 规则 |
|---|---|
| P_DG,max | 全部组参与本步的小时（year 全年、window 窗口内）与 `p_curves_mode_reps.csv` 各段中 P_DG 的最大值（项目级一个值） |
| 装机 C_inst | `registry.DG.rated_MW`（单台 × 台数；缺失时取 `unit_MW × n_units`） |
| 最小方式 C_min | min（max(⌈P_DG,max ÷ ρ_max ÷ 单台⌉, 1) × 单台，C_inst）；项目级一个值。出现过 ON_DG = 1 时至少 1 台（v0.7.1：P_DG 恒为 0 的热备用也有 1 台在转，避免 C_min = 0）；从未在线时不取下限。取整前减 1e-9，避免整数台时浮点误差多进一台；被装机截断时告警 |
| 最大方式 C_max | C_inst |
| 负载率 | P_DG ÷ C_min、P_DG ÷ C_max；最大方式负载率 < `low_loading` 时 `DG_low_loading = true`（只标注） |
| 多台等效机 | n = 2 时容量按分配系数拆到各等效机，写入 `manifest.dg.feeders`（断面中的 `DG_capacity_MW` 为合计值；各等效机负载率与合计相同） |

示例（fsm-mg v0.23 示例数据）：P_DG,max = 1.6 MW（WORST_EVENT、MAX_IMPORT_EVENT 的孤网小时），单台 0.8 MW、3 台，ρ_max = 1.0 → C_min = 1.6 MW（2 台），C_max = 2.4 MW（3 台）。

**局限**：不考虑柴发故障。“1 台柴发故障”事件中的断面实际只有 1.6 MW 可用，最大方式按 2.4 MW 计，短路电流偏大（对开断能力校核偏保守）；最小方式按项目级值，出力较小的断面最小方式偏大（对灵敏度校核偏不保守，已确认接受）。P_DG 恒为 0 而 ON_DG = 1 时，C_min 取 1 台并告警（v0.7.1）。另：第 1 步调度不受柴发最低负载约束时，可能出现“储能满放 + 柴发补缺”的极低负载断面（fsm-mg v0.22 示例 WORST_EVENT 4217 h：P_DG = 0.0224 MW，最大方式负载率 0.9%；fsm-mg v0.23 已改为紧急启动段按已投运分配，示例中不再出现），本步只标注 `DG_low_loading`，不改数据。
