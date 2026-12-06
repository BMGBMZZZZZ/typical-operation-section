# CLAUDE.md —— typical-operation-section（工作流第 2 步）

## 先读
1. `README.md`：结论、流程、已定决策。
2. `docs/framework.md`：详细规则与门槛、难点、验证方法。
3. `docs/contracts/balance-output.v1.md`（输入）和 `docs/contracts/sections.v1.md`（输出）。

## 上游
- 第 1 步仓库：https://github.com/BMGBMZZZZZ/fsm-mg （main 分支，Python 版）。只读，不在本仓库会话里修改它。
- 输入契约原文：fsm-mg `docs/contracts/balance-output.v1-requirements.md`；实现规则：fsm-mg `docs/step1-design.md` §9.3、§10.5。
- 联调数据：fsm-mg `examples/m7_package/out/`（一周样例，year + window）。全年包用 fsm-mg 的 `package` / `batch` 命令生成。
- 需要第 1 步改输出时，写成问题清单交给用户，不自行改上游。

## 约定
- Python ≥ 3.10；运行依赖尽量少（numpy 可用；k-medoids 自己实现或用无编译依赖的实现），不依赖任何潮流程序。
- 符号：发电、储能放电、并网点下网为正；负荷以消耗为正。单位 MW / MWh / min / h。
- 文档、注释、提交说明用中文，关键术语附英文。
- 门槛数值放在配置里，不写死；标明“假设值”。
- 每个功能配测试；手算验算用一周样例包。
- 示例数据为合成数据，不能用于工程结论。
