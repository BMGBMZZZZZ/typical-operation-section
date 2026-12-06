# typical-operation-section

> 版本 v0.5-M3（编码中）。✏️ 本次：M3 分层与断面（`tos/extremes.py`、`tos/cluster.py`、`tos/sections.py`；k-medoids 用平方欧氏距离 + 储能方向隔离特征；电量误差口径参数 `energy_err_basis`）；M2 分摊（`tos/alloc.py`，示例实例表 `config/instances.json`）；M1 读入与检查（`tos/inputs.py`）；参数配置 `config/params.json`（门槛为假设值）；行和容差定为 4e-6（fsm-mg §9.5 读回误差上限，1e-6 在示例数据上会误报）；方式覆盖按（组, 方式）判定。

**结论**：本仓库是工作流第 2 步：典型运行断面提取（Typical Snapshot Extraction）。它读取第 1 步 [fsm-mg](https://github.com/BMGBMZZZZZ/fsm-mg) 批算产出的场景合并有功表 `p_curves`（模板、场景、最恶劣事件都已由第 1 步选好），把 8760 h 的结果压缩成一组**带权重、物理自洽**的典型运行断面，交给第 3 步做批量潮流和短路扫描。每个断面只描述三件事：各元件实例注入多少有功、哪些电源在线、谁维持电压和频率。母线、开关、无功、等效机组容量全部归第 3 步起负责。

## 在 8 步工作流中的位置

```mermaid
flowchart LR
  S1["① 状态机驱动 8760h<br/>电力电量平衡<br/>（fsm-mg）"] -- "p_curves" --> S2["② 典型运行断面提取<br/>（本仓库）"]
  S2 -- "sections.v1" --> S3["③ 主接线方案比选<br/>批量潮流 + 短路扫描"]
  S3 --> S4["④ 运行方式<br/>（母联分合等）"] --> S5["⑤ 时序潮流再验证"] --> S6["⑥ 分开关状态短路"] --> S7["⑦ 保护定值"] --> S8["⑧ 定值逐状态校验"]
  S5 -. "发现漏掉的越限 → 回补极值判据" .-> S2
```

## 处理流程

```mermaid
flowchart LR
  IN["输入<br/>p_curves.csv<br/>batch_summary.json<br/>p_curves_modes.csv<br/>p_curves_mode_reps.csv"] --> CHK["读入与检查<br/>第 1 步自检不合格即停"]
  CHK --> ALLOC["类型总量 → 元件实例<br/>按 config/instances.json 分摊"]
  ALLOC --> STRAT["分层<br/>STATE + ON 标志<br/>D 态排除；MIXED 小时不作代表点"]
  STRAT --> EXT["① 极值<br/>全部组合并后每层 6 张"]
  STRAT --> CL["② 聚类<br/>仅 year 组、时长 ≥ 1% 的层<br/>k-medoids，k 从 1 增加"]
  EXT --> MERGE["合并去重"]
  CL --> MERGE
  MERGE --> MODE["③ 方式补充<br/>p_curves_modes 中未覆盖的运行方式<br/>按 mode_reps 每行补 1 张（≤ 4 张）"]
  MODE --> VAL{"校核<br/>电量误差 ≤ 2%<br/>LDC NRMSE ≤ 5%"}
  VAL -- "不达标：该层 k + 1" --> CL
  VAL -- "达标" --> OUT["输出 sections.v1<br/>总数 > 100 报警"]
```

详细规则见 [docs/framework.md](docs/framework.md)。

## 输入与输出

| | 内容 | 说明 |
|---|---|---|
| 输入 | 第 1 步批算的 `p_curves.csv`、`batch_summary.json`（p_curves 块）、`p_curves_modes.csv`、✏️ `p_curves_mode_reps.csv` | 读法见 [docs/contracts/p-curves-input.md](docs/contracts/p-curves-input.md)；对第 1 步的需求见 [docs/step1-request.md](docs/step1-request.md)（✏️ 已在 fsm-mg v0.22 落地） |
| 输入 | 元件实例表 `config/instances.json` | 示例见 [config/instances.example.json](config/instances.example.json) |
| 输出 | `sections.v1`（manifest + instances + sections） | 字段见 [docs/contracts/sections.v1.md](docs/contracts/sections.v1.md)；给第 3 步的说明见 [docs/handoff-to-step3.md](docs/handoff-to-step3.md) |

## 已确定的决策

| 项目 | 决定 |
|---|---|
| 方法 | 先抽典型断面，再做后续批量计算；全量时序潮流放在第 5 步兜底 |
| 输入 | 只读第 1 步的 p_curves 产物；模板、场景、最恶劣事件由第 1 步选定，本步不重复 |
| 步长 | 1 h（p_curves 为小时平均，电量守恒） |
| 分摊 | 类型总量 → **元件实例**（最小可挂接单元），默认按额定容量比例，可逐个覆盖；实例挂哪条母线由第 3 步各拓扑方案定义 |
| 分层 | 第 1 层状态 + 各电源投运标志；D 态不出断面；状态有切换的小时（MIXED）不作代表点 |
| 断面类型 | 极值、聚类、方式补充三类；取消事件断面。✏️ 方式补充取 `p_curves_mode_reps.csv` 的代表段（放电 / 充电 / 下网 / 上网最大） |
| 短时层 | 全年时长 < 1% 的层只取极值，不聚类（不再丢弃） |
| 聚类 | k-medoids，代表点为真实小时，权重 = 簇内小时数；只对 year 组 |
| 场景权重 | 不做跨场景概率加权；probability 原样写出（✏️ 事件组为 null） |
| 弃电分摊 | 次序在第 1 步 batch 的 `p_curves.curtail_split` 按项目设定，本步只记录 |
| 符号 | 正 = 向系统发出，负 = 从系统吸收（与 p_curves 一致） |
| 数量 | 不设硬上限，由误差门槛决定；参考 30–80 个，超过 100 个报警 |
| 无功、多台构网电源、仿真引擎 | 不在本步处理，第 2 步只交契约 |
| 柴发在线台数、第 2 层状态码 | 🆕 第 1 步不提供（fsm-mg 问题 22b），由本步处理；是否进分层键待定（framework §3 第 9 条） |

## 目录

```
README.md                          本文件：结论、流程、决策
CLAUDE.md                          给后续编码会话的约定
docs/framework.md                  详细规则、难点与失效模式、决策记录
docs/contracts/p-curves-input.md   第 2 步如何读第 1 步的 p_curves 产物
docs/contracts/sections.v1.md      第 2 步输出契约
docs/step1-request.md              对第 1 步的补充需求（已在 fsm-mg v0.22 落地，留作记录）
docs/handoff-to-step3.md           交给第 3 步的成果说明
config/instances.example.json      元件实例分摊配置示例
```

## 状态

v0.5-M3：M1 读入与检查、M2 分摊、M3 分层与断面已实现。v0.4：思路框架与契约草案。✏️ 第 1 步的 p_curves 扩展已在 fsm-mg v0.22 落地（main），可在编码会话中实现本步。
