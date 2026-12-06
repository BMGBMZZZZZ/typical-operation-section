# typical-operation-section

> 版本 v0.2（思路框架，尚无代码）。✏️ 本次：对齐 fsm-mg v0.21（probability 口径、弃电次序、铭牌额定值、p_curves.csv）。工作流第 2 步：典型运行断面提取（Typical Snapshot Extraction）。

**结论**：本仓库读取第 1 步 [fsm-mg](https://github.com/BMGBMZZZZZ/fsm-mg) 输出的交付包 `balance-output.v1`，把 8760 h 的电力电量平衡结果压缩成一组**带权重、物理自洽**的典型运行断面，交给第 3 步做批量潮流和短路扫描。每个断面只描述三件事：各元件实例注入多少有功、哪些电源在线、谁维持电压和频率。母线、开关、无功、等效机组容量全部归第 3 步起负责。

## 在 8 步工作流中的位置

```mermaid
flowchart LR
  S1["① 状态机驱动 8760h<br/>电力电量平衡<br/>（fsm-mg）"] -- "balance-output.v1" --> S2["② 典型运行断面提取<br/>（本仓库）"]
  S2 -- "sections.v1" --> S3["③ 主接线方案比选<br/>批量潮流 + 短路扫描"]
  S3 --> S4["④ 运行方式<br/>（母联分合等）"] --> S5["⑤ 时序潮流再验证"] --> S6["⑥ 分开关状态短路"] --> S7["⑦ 保护定值"] --> S8["⑧ 定值逐状态校验"]
  S5 -. "发现漏掉的越限 → 回补断面判据" .-> S2
```

## 处理流程

```mermaid
flowchart LR
  IN["输入<br/>balance-output.v1 包<br/>（year / window）"] --> CHK["数据检查<br/>读 checks.json，不合格即停"]
  CHK --> ALLOC["类型总量 → 元件实例<br/>按 config/instances.json 分摊"]
  ALLOC --> FEAT["特征构造<br/>P/P_rated + SOC"]
  FEAT --> STRAT["分层<br/>第 1 层状态 + 各电源 on 标志<br/>时长 < 1% 的层不单独成层"]
  STRAT --> EXT["① 极值断面<br/>跨场景合并后每层取 6 张"]
  STRAT --> EVT["② 事件断面<br/>事件类型 × 事件前状态，每类 1 张 POST"]
  STRAT --> CL["③ 聚类断面<br/>仅 year 包；k-medoids<br/>k 从 1 增加到满足门槛"]
  EXT --> MERGE["合并去重<br/>同一区间只留一张"]
  EVT --> MERGE
  CL --> MERGE
  MERGE --> VAL{"校核<br/>电量误差 ≤ 2%<br/>LDC NRMSE ≤ 5%"}
  VAL -- "不达标：该层 k + 1" --> CL
  VAL -- "达标" --> OUT["输出 sections.v1<br/>总数 > 100 报警"]
```

详细规则见 [docs/framework.md](docs/framework.md)。

## 输入与输出

| | 内容 | 说明 |
|---|---|---|
| 输入 | 第 1 步交付包 `balance-output.v1`（每个场景一个目录） | 由 fsm-mg 的 `package` / `batch` 命令产出；契约原文在 fsm-mg 的 `docs/contracts/balance-output.v1-requirements.md`，第 2 步怎么读见 [docs/contracts/balance-output.v1.md](docs/contracts/balance-output.v1.md) |
| 输入 | 元件实例表 `config/instances.json` | 类型总量 → 元件实例的分摊配置，示例见 [config/instances.example.json](config/instances.example.json) |
| 输出 | `sections.v1`（manifest + instances + sections） | 字段定义见 [docs/contracts/sections.v1.md](docs/contracts/sections.v1.md)；给第 3 步的说明见 [docs/handoff-to-step3.md](docs/handoff-to-step3.md) |

## 已确定的决策

| 项目 | 决定 |
|---|---|
| 方法 | 先抽典型断面，再做后续批量计算；全量时序潮流放在第 5 步作兜底验证 |
| 步长 | 与第 1 步输出一致（事件切开的区间长度不等，权重用时长） |
| 分摊 | 类型总量 → **元件实例**（最小可挂接单元），默认按额定容量比例，可逐个覆盖；实例挂哪条母线由第 3 步各拓扑方案定义 |
| 分层 | 第 1 层状态（G / I / D / B）+ 各电源投运标志 `on__X`；全年时长 < 1% 的层不单独成层，只出事件断面；D 态（全岛失电）没有潮流意义，不出断面 |
| 聚类 | 保留，用于表征权重；k-medoids，代表点取真实区间（medoid），权重 = 簇内区间时长之和 |
| 场景 | 年级（year）包各自聚类；窗口级（window）包（压力窗口、事件组合）只出极值和事件断面 |
| 模板 | fsm-mg 的分配模板是设计备选，不是概率场景：**每个模板单独输出一套断面** |
| 数量 | 不设硬上限，由误差门槛决定；参考 30–80 个，超过 100 个报警 |
| 场景权重 | ✏️ 不做跨场景概率加权；每个年级场景各自聚类、各自计权；probability 原样写出（fsm-mg v0.21） |
| 弃电分摊 | 🆕 次序由本步配置 `curtail_split`（默认 `pro_rata`，或次序列表），保持弃电总量不变（fsm-mg v0.21 移交） |
| 输入范围 | 🆕 只读 balance-output.v1 包；fsm-mg 的 `p_curves.csv`、`envelope.csv` 等批算辅助输出不作输入 |
| 无功 | 不生成，留给第 3 步 |
| 多台构网电源 | 不处理，第 2 步只给参考源，平衡节点怎么分担由第 3 步定 |
| 仿真引擎 | 第 2 步不依赖任何潮流程序，只交契约 |

## 目录

```
README.md                         本文件：结论、流程、决策
CLAUDE.md                         给后续编码会话的约定
docs/framework.md                 详细规则、难点与失效模式、决策记录
docs/contracts/balance-output.v1.md   第 2 步如何读第 1 步的交付包
docs/contracts/sections.v1.md     第 2 步输出契约
docs/handoff-to-step3.md          交给第 3 步的成果说明
config/instances.example.json     元件实例分摊配置示例
```

## 状态

v0.1：思路框架与契约草案。代码未开始，下一步按 [CLAUDE.md](CLAUDE.md) 在编码会话中实现。
