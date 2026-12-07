# typical-operation-section

> 版本 v0.8（`tos` v0.8.0）。✏️ 本次（v0.8）：新增**功率分配表编辑页** `tools/allocation-editor.html`（单个 HTML，双击即用，见下文“分配表编辑页”）；新增 `tos/schemas/allocation.v1.schema.json`，`tos` 读分配表时先用它校验单字段规则，再做跨字段校验，页面内嵌同一份 schema，判定由一致性用例保证相同；allocation.v1 的规则与字段不变（weights、柴发参数不再接受字符串和布尔）。v0.7.2：示例与测试数据换为 fsm-mg v0.23 批算产物（柴发紧急启动段按已投运分配，孤网低于最小负载的段消失；最恶劣事件由 P90_re@4217 h 换为 TMY@4167 h），断面 44 张（极值 9、聚类 30、方式补充 5），回归基准改为 `tests/data/baseline_section_keys.json`；代码不变。v0.7.1：柴发最小方式下限——出现过 ON_DG = 1 时 C_min 至少 1 台（P_DG 恒为 0 的热备用也有 1 台在转），示例结果不变。v0.7：第 2 步定位收敛为**功率分配表**并实现——工程师在 `config/allocation.json`（allocation.v1）填各类馈线数与规则（默认均分），本步输出 N-0 下逐条馈线的有功（`P_MW` 键为馈线编号，`instances.json` 改为馈线表）；断面新增构网馈线 `grid_forming`（孤网储能馈线默认全部构网）与柴发最小 / 最大运行方式容量 `DG_capacity_MW`、负载率 `DG_loading`、低负载标注 `DG_low_loading`；manifest 新增 `dg`、`allocation_sha256`；命令行 `--instances` 改为 `--allocation`。网络元件 N-1 / N-2 归第 3 步，负荷不做 n-1 / n-2，储能 PCS 馈线 N-1 预留；第 2 层状态码不进本步；更正“按比例分摊偏保守”。断面选取不变：示例 44 张与 v0.6 逐项相同。规格见 [docs/contracts/allocation-input.md](docs/contracts/allocation-input.md)。v0.6.1：已知局限补充方案比选的适用前提（各方案共用同一分配表）。v0.6：电量误差口径确认取 `load`（按层内负荷电量归一），设为默认，示例断面由 110 张降到 44 张；manifest 逐层校核新增 `energy_err_own`。v0.5：实现 M1–M4；行和容差 4×10⁻⁶ MW；方式覆盖按（组, 方式）判定；极值兼 medoid 记 `kind = cluster`；k-medoids 用平方欧氏距离 + 储能方向隔离特征。

**结论**：本仓库是工作流第 2 步：典型运行断面提取（Typical Snapshot Extraction）。它读取第 1 步 [fsm-mg](https://github.com/BMGBMZZZZZ/fsm-mg) 批算的场景合并有功表 `p_curves`（模板、场景、最恶劣事件已由第 1 步选好），压缩成一组**带权重、物理自洽**的典型运行断面 `sections.v1`，交给第 3 步做批量潮流和短路扫描。每个断面是一行**功率分配表**：N-0 下各条馈线注入多少有功、哪些电源在线、哪些馈线构网（维持电压和频率），以及柴发最小 / 最大运行方式容量。母线、开关、无功全部归第 3 步起负责。

用 fsm-mg v0.23 示例数据（main `8b1fffd`，合成数据，**不能用于工程结论**）跑出的结果：

| 电量误差口径 | 极值 | 聚类 | 方式补充 | 合计 | 耗时 |
|---|---|---|---|---|---|
| `load`（默认，v0.6 确认：按层内负荷电量归一） | 9 | 30（k = 11 / 8 / 11） | 5 | **44** | 约 1.5 min |
| `per_type`（v0.5 及以前：各类按自身电量归一，可在参数中切回） | 9 | 96（k = 35 / 25 / 36） | 5 | 110（超过 100，报警） | 约 5 min |

✏️ 示例功率分配表（`config/allocation.json`）：PV 2、WT 1、BESS 2、DG 1、GRID 1、LOAD_IMP 2、LOAD_NON 2（0.6 / 0.4），共 11 条馈线。柴发：P_DG,max = 1.6 MW，单台 0.8 MW × 3 台 → **C_min = 1.6 MW、C_max = 2.4 MW**；ON_DG = 1 的断面 2 张（S006、S009），无低负载标注（fsm-mg v0.22 数据中 WORST_EVENT 4217 h 的 P_DG = 0.0224 MW、负载率 0.9%，是“储能先放、柴发补缺”且不受最小负载约束的结果，v0.23 已修正）。孤网断面 `grid_forming = [BESS-F1, BESS-F2]`。

## 在 8 步工作流中的位置

```mermaid
flowchart LR
  S1["① 状态机驱动 8760h<br/>电力电量平衡<br/>（fsm-mg）"] -- "p_curves" --> S2["② 典型运行断面提取<br/>（本仓库）"]
  S2 -- "sections.v1" --> S3["③ 主接线方案比选<br/>批量潮流 + 短路扫描"]
  S3 --> S4["④ 运行方式<br/>（母联分合等）"] --> S5["⑤ 时序潮流再验证"] --> S6["⑥ 分开关状态短路"] --> S7["⑦ 保护定值"] --> S8["⑧ 定值逐状态校验"]
  S5 -. "发现漏掉的越限 → 回补极值判据" .-> S2
```

## 用法

```bash
pip install numpy jsonschema   # jsonschema ≥ 4.18：check 与分配表校验用；没装时分配表用内置的最小实现（判定相同）
```

在 fsm-mg 仓库生成输入（先 `python examples/m5_batch/make_weather.py`）：

```bash
python -m fsm_mg batch examples/m5_batch/batch_p_curves.json --out <batch_dir>
```

在本仓库运行（`run` 结束时自动执行 `check`）：

```bash
python -m tos run --batch-dir <batch_dir> --allocation config/allocation.json --out out/ --params config/params.json
```

```bash
python -m tos check out/
```

退出码：0 = 通过；1 = 输出校核不通过；2 = 输入不可用（第 1 步自检不通过、缺字段、行和超差、分配表错误）。

不重跑 fsm-mg 时，可用仓库自带的示例批算产物：把 `tests/data/m5_batch/` 复制到临时目录，将 `p_curves.csv.gz` 解压为 `p_curves.csv`，作为 `<batch_dir>`。

测试（约 4 min，含示例数据全流程、v0.6 回归比对与分配表编辑页的 Playwright 测试）：

```bash
python -m pytest -q
```

## 分配表编辑页

`tools/allocation-editor.html`：编辑功率分配表 `config/allocation.json`（allocation.v1）的单文件网页。不需要服务器、不联网、不依赖外部库，**双击或用 `file://` 打开即可**（Chrome / Edge 可直接写回原文件；其他浏览器保存时下载文件，再替换 `config/allocation.json`）。

**`config/allocation.json` 是唯一数据源**：页面只打开、编辑、校验、保存这个文件，不另存任何数据（不用浏览器存储），不引入第二种格式。校验未通过时不能保存。保存时按统一格式排版（缩进 2，短对象 / 数组写成一行），未改动的数值保持文件原文（`1.0` 不变成 `1`），`_` 开头的注释键与 `note` 原样保留。

| 功能 | 说明 |
|---|---|
| ① 编辑分配表 | 7 类元件（PV、WT、BESS、DG、GRID、LOAD_IMP、LOAD_NON）各自填 n、选规则（未填 = equal 均分 / weights 按权重，带“均分”“归一化”）、填权重、可选自定义馈线编号 names；储能 `grid_forming` 选“未填（默认 all）/ all / 勾选馈线”；柴发 `rho_max`、`low_loading`、`unit_MW`（留空取默认）。改 n 时同步 names / weights 长度。错误实时显示在对应类型的字段下，右侧按“① 单字段（schema）② 跨字段 ③ 提醒”列出，点击跳到字段 |
| ② 导入馈线清单 CSV | 列 `feeder_id, type_id`（可有其他列，忽略；支持 BOM、CRLF）。按类型生成 names 并设置 n；CSV 中没有的类型不变。类型非法或编号为空的行、编号重复、与已填 n 不同时，逐项列出，由用户选择以哪一方为准（跳过 / 取消；先出现 / 后出现的行；以 CSV / 以分配表为准） |
| ③ 预览分配结果 | 载入 `out/sections.json`（可同时载入 `out/manifest.json`），下拉选择断面（section_id、类别、判据、来源组、小时）；用**当前编辑中的**分配表重新分配该断面的类型 P，显示每条馈线的 MW、与文件原值的差、同类之和是否守恒、构网馈线；载入 manifest 时显示柴发 C_min / C_max 与该断面负载率。载入断面后，断面中出现过非零 P 的类型 n = 0 时报错（与 `tos run` 相同） |

**一份规则**：单字段规则只写在 `tos/schemas/allocation.v1.schema.json`（JSON Schema 2020-12，`x-errors` 为中文报错），页面内嵌同一份（改 schema 后运行 `python tools/sync_schema.py` 同步，测试检查逐字相同）。JSON Schema 表达不了的跨字段规则（weights 长度 = n、之和 = 1；names 长度 = n、全局唯一；grid_forming 指向储能馈线；n 不得写成小数；n = 0 只允许 P 恒为 0 的类型）在 `tos/alloc.py` 与页面各有一份实现，由 `tests/data/allocation_cases/` 的 53 个用例（合法 9、非法 44）保证 Python（jsonschema 与内置最小实现两种）和页面的判定、错误位置逐项相同。

页面测试（Node + Playwright，用环境预装的 Chromium，不需要另装浏览器）：

```bash
python -m pytest -q tests/test_editor_page.py tests/test_alloc_schema.py
```

只运行页面脚本并保留截图（写到 `<目录>`）：

```bash
node tests/page/editor_test.js --out <目录>
```

页面脚本的流程：一致性用例逐个判定；对示例 44 张断面计算馈线 MW；打开 `config/allocation.json` → 非法输入报错 → 改 LOAD_IMP 的 n 与规则后保存 → 导入有冲突的 CSV 后保存 → 导入另一份 CSV、指定构网储能馈线 → 预览 S006。`tests/test_editor_page.py` 把结果与 Python 比较（馈线 MW 容差 1e-9），并用 `python -m tos run --allocation <保存出的文件>` 跑通全流程。没有 node / playwright 时页面部分自动跳过。

## 处理流程

```mermaid
flowchart LR
  IN["输入<br/>p_curves.csv<br/>batch_summary.json<br/>p_curves_modes.csv<br/>p_curves_mode_reps.csv"] --> CHK["M1 读入与检查<br/>checks.passed = false 即停<br/>行和 ≤ 4e-6"]
  CHK --> ALLOC["M2 功率分配表<br/>类型 → 馈线（N-0）<br/>config/allocation.json"]
  ALLOC --> STRAT["M3 分层<br/>STATE + ON 标志<br/>D 态排除；MIXED 不作代表点"]
  STRAT --> EXT["① 极值<br/>全部组合并后每层 6 判据"]
  STRAT --> CL["② 聚类<br/>仅 year 组、时长 ≥ 1% 的层<br/>k-medoids，k 从 1 增加到达标"]
  EXT --> MERGE["合并去重<br/>同一（组, 小时）一张"]
  CL --> MERGE
  MERGE --> MODE["③ 方式补充<br/>按（组, 方式）判定覆盖<br/>未覆盖取 mode_reps 全部行"]
  MODE --> DG["构网馈线 grid_forming<br/>柴发 C_min / C_max"]
  DG --> OUT["M4 输出 sections.v1 + 校核<br/>总数 > 100 报警"]
```

详细规则见 [docs/framework.md](docs/framework.md)，输出字段见 [docs/contracts/sections.v1.md](docs/contracts/sections.v1.md)，给第 3 步的说明见 [docs/handoff-to-step3.md](docs/handoff-to-step3.md)。

## 三类断面的用法（供第 3 步）

| 类别 | 内容 | 用途 | 权重 |
|---|---|---|---|
| 极值 `extreme` | 每个“状态 + 投运”层按 6 个判据取的最严小时：下网最大、上网最大、净负荷最大 / 最小、储能放电 / 充电最大 | 技术判定：热稳定、电压、开关组合下的越限 | 0，不参与期望值 |
| 聚类 `cluster` | year 组每层 k-medoids 的代表小时（真实小时） | 方案经济比较：每个 year 组单独算，**年值 = Σ（断面结果 × weight_h）**；TMY 为期望口径，其他年级场景逐一校核，不跨场景加权 | 簇内小时数 |
| 方式补充 `mode` | 第 1 步原始段（可能不足 1 h），保证每个（组, 方式）至少一张 | 小时平均后消失的短时运行方式（如储能单独带孤网的桥接段、复网后满充下网），供第 6 步定最小短路方式 | 0 |

- **取用规则**：算年值时对**全部**断面求 Σ（结果 × weight_h），极值和方式补充的权重为 0，不影响结果；做技术判定时取 `criteria` 非空的断面，**不要按 `kind` 筛**（极值小时同时是 medoid 时记 `kind = cluster`，`criteria` 照常列出极值判据）。
- window 组（压力窗口、最恶劣事件、下网峰值事件）只提供极值（和方式补充）；全年时长 < 1% 的层只有极值；D 态不出断面。
- `probability` 原样写出（事件组为 null），不用于跨场景加权。

## 本步不包含（属于第 3 步）

馈线挂哪条母线、开关分合、Q / cosφ、多台构网电源的下垂 / 虚拟同步参数、网损、网络元件 N-1 / N-2（用同一张分配表切换拓扑）、柴发等效机阻抗（以 `DG_capacity_MW` 为基准）。

## 已知局限

- 小时平均会摊薄小时内的峰值（例：TMY 储能放电最大小时值 1.6827 MW，段值 2.0 MW）；需要段级峰值时看方式补充断面，或由第 5 步时序潮流兜底。
- 断面不含时序耦合（SOC 演变、爬坡），由第 5 步兜底。
- 极值判据可能漏掉起约束作用的时刻。验收标准：**第 5 步没有发现第 2 步漏掉的越限**；发现漏项时回本步补判据，而不是加大聚类数。
- 极值并列只取一张（例：TMY 上网被 1.0 MW 限值卡住的 7 个小时只取最早的 h3181），同值不同风光组合的其他小时不出断面。
- 均分 / 按容量比例分摊对主变、母线等公共元件正确；对**单条馈线可能偏低**（各馈线峰值不同时），单条馈线热稳定宜按额定另做包络校核（v0.6 以前写的“偏保守”只对公共元件成立）。
- ✏️ 柴发不按台数分层，按容量给最小 / 最大运行方式（v0.7），理想情况不考虑柴发故障（“1 台故障”事件中最大方式偏大）；最小方式为项目级值，出力小的断面偏大（已确认接受）；第 2 层状态码（如 `G_N1`）是能量层事件假设，不代表网架状态，不进本步。
- **稀疏变量的电量误差**：电量误差按全年负荷电量归一（`load`）判定 ≤ 2%。按各类自身电量算，示例中储能误差 6.7%–14.6%、光伏约 5%，下网 ≤ 1.2%、负荷 ≤ 1.1%（manifest `validation[].energy_err_own`）。用聚类断面算储能吞吐、储能损耗或光伏发电量相关的年值时误差偏大，应改用第 1 步的全年结果或第 5 步时序计算。该误差只在加权求和的年度量中出现，不影响单个断面的潮流 / 短路结果和技术判定。方案比选的前提：各方案风光储容量相同、由同等数量的馈线分担（共用同一 `allocation.json`），误差对各方案同向、比较差值时大部分抵消；分配表不同的方案须在第 5 步核对排序。
- year 组中时长 < 1% 的层只取极值、权重为 0，年值不含这些小时（manifest `weight_check.hours_short_strata` 给出小时数，非 0 时告警）。
- 门槛（1%、2%、5%、100、k_max 40）为**假设值**（行业惯例取值，不是标准条文），见 `config/params.json`；柴发低负载门槛 `low_loading` 0.3 为假设值（以厂家数据为准），见 `config/allocation.json`。
- 示例数据为合成数据，不能用于工程结论。

## 手算验算（TMY 组 G 层 6 个极值）

数据：fsm-mg v0.23（main `8b1fffd`）`examples/m5_batch/batch_p_curves.json` 的批算产物（`tests/data/m5_batch/`）。TMY 组与 v0.22 逐小时相同。

1. 打开 `p_curves.csv`，只看 `TMY__*` 列。TMY 全年 8760 h 均为 `STATE = G`、`MIXED = 0`、`ON = (1,1,1,0)`，即全部属于 G 层 `G|1|1|1|0`，候选 8760 h。
2. 净负荷 = −(P_LOAD_IMP + P_LOAD_NON) − P_PV − P_WT（MW）。
3. 逐判据求最大（或最小），并列（差 ≤ 1e-9 MW）取最早的小时：

| 判据 | 小时 | 该小时数据（MW） | 取值 |
|---|---|---|---|
| 下网最大 `max_import` | 4171 | PV 0，WT 0，BESS 0，GRID 2.6125，LOAD_IMP −2.1125，LOAD_NON −0.5 | P_GRID = 2.6125 |
| 上网最大 `max_export` | 3181 | PV 1.749669，WT 1.335931，BESS 0，GRID −1.0，LOAD_IMP −1.5856，LOAD_NON −0.5 | P_GRID = −1.0（上网限值；7 h 并列，取最早） |
| 净负荷最大 `max_net_load` | 4171 | 同上 | −(−2.1125 − 0.5) − 0 − 0 = 2.6125 |
| 净负荷最小 `min_net_load` | 4068 | PV 1.886，WT 1.6476，BESS −1.3237，GRID 0，LOAD_IMP −1.7099，LOAD_NON −0.5 | −(−1.7099 − 0.5) − 1.886 − 1.6476 = −1.3237 |
| 放电最大 `max_bess_discharge` | 3690 | PV 0，WT 0.5119，BESS 1.6827，GRID 0.2543，LOAD_IMP −1.9489，LOAD_NON −0.5 | P_BESS = 1.6827 |
| 充电最大 `max_bess_charge` | 4068 | 同 `min_net_load` | P_BESS = −1.3237 |

4. 6 个判据落在 4 个小时（4171、3181、4068、3690），合并后出 4 张断面，`criteria` 分别为 `[max_import, max_net_load]`、`[max_export]`、`[min_net_load, max_bess_charge]`、`[max_bess_discharge]`。每行 7 个 P 之和：h4171 为 0 + 0 + 0 + 0 + 2.6125 − 2.1125 − 0.5 = 0。
5. `tests/test_handcalc.py` 把上表写成断言，与程序（只给 TMY 组时）逐项比对，全部一致。全部组合并后，G 层的下网最大改由 `MAX_IMPORT_EVENT` h3956（4.0 MW，并网点限值）给出，净负荷最小和充电最大改由 `P10_re` h3466（−1.636 MW）给出，这是“跨组合并后再取极值”的预期结果。

### 柴发容量手算（`tests/test_dg.py`）

registry.DG：单台 0.8 MW × 3 台 = 2.4 MW。P_DG 只在 WORST_EVENT（4168–4174 h）、MAX_IMPORT_EVENT 的孤网小时（`I|1|1|1|1`）非零，全部组参与本步的小时与方式代表段中最大 P_DG,max = 1.6 MW。ρ_max = 1.0：C_min = min(max(⌈1.6 ÷ 1.0 ÷ 0.8⌉, 1) × 0.8, 2.4) = 2 × 0.8 = 1.6 MW；C_max = 2.4 MW。S006（WORST_EVENT 4170 h，P_DG = 1.6）负载率 1.0 / 0.667；S009（MAX_IMPORT_EVENT 3952 h，P_DG = 1.2735）负载率 0.796 / 0.531。

## 目录

```
README.md                          本文件：结论、用法、三类断面用法、局限、手算验算
CLAUDE.md                          给后续编码会话的约定
config/params.json                 门槛（假设值）与容差
config/allocation.json             与 fsm-mg 示例对应的功率分配表（allocation.v1）
config/allocation.example.json     分配表格式示例（与 allocation-input.md 一致）
tools/allocation-editor.html       分配表编辑页（单文件，file:// 打开）；tools/sync_schema.py 同步内嵌 schema
tos/                               代码：inputs（M1）、alloc（M2 分配表）、extremes / cluster / sections（M3）、dg（柴发容量）、output / check / cli（M4）
tos/schemas/sections.v1.schema.json  输出 JSON Schema 2020-12（运行时复制到 out/contracts/）
tos/schemas/allocation.v1.schema.json 分配表 JSON Schema 2020-12（tos 读入与编辑页共用）
tests/                             单元测试、手算验算；tests/data/allocation_cases/ 分配表一致性用例；tests/page/ 编辑页的 Playwright 脚本；tests/data/m5_batch/ 为 fsm-mg v0.23 示例批算产物；tests/data/baseline_section_keys.json 为断面选取回归基准
out/                               示例输出（fsm-mg 示例数据，load 口径，44 张，11 条馈线）
docs/framework.md                  详细规则、难点与失效模式、决策记录
docs/contracts/p-curves-input.md   第 2 步如何读第 1 步的 p_curves 产物
docs/contracts/allocation-input.md 功率分配表 allocation.v1（输入）与柴发容量规则
docs/contracts/sections.v1.md      输出契约
docs/handoff-to-step3.md           交给第 3 步的成果说明
docs/step1-request.md              对第 1 步的补充需求（已在 fsm-mg v0.22 落地，留作记录）
```

## 版本

| 版本 | 内容 |
|---|---|
| v0.1–v0.4 | 思路框架与契约草案（见 docs/framework.md §5） |
| v0.5 | M1–M4 实现：读入与检查、分摊、分层与三类断面、输出与校核；示例全流程通过 schema 与语义校核 |
| v0.6 | 电量误差口径确认取 `load`（默认）；manifest 增加 `energy_err_own` |
| v0.6.1 | 文档：方案比选的适用前提（共用同一实例表） |
| v0.7 | 功率分配表 allocation.v1（`--allocation`，馈线表，只出 N-0）；构网馈线 `grid_forming`；柴发最小 / 最大运行方式（`DG_capacity_MW`、`DG_loading`、`DG_low_loading`、manifest `dg`）；check 增加馈线 / 构网 / 柴发校核；断面选取与 v0.6 逐项相同 |
| v0.7.1 | 柴发最小方式至少 1 台（出现过 ON_DG = 1 时） |
| v0.7.2 | 示例与测试数据换为 fsm-mg v0.23 批算产物；断面 44 张（9 / 30 / 5）；回归基准改为 baseline_section_keys.json |
| v0.8 | 功率分配表编辑页 `tools/allocation-editor.html`（编辑、导入馈线 CSV、预览分配结果）；`tos/schemas/allocation.v1.schema.json`，读入先过 schema 再做跨字段校验，`AllocError` 带字段位置；53 个一致性用例与页面测试；allocation.v1 规则与字段不变 |
