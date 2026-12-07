# CLAUDE.md —— typical-operation-section（工作流第 2 步）

## 先读
1. `README.md`：结论、流程、已定决策。
2. `docs/framework.md`：详细规则与门槛、难点、验证方法。
3. `docs/contracts/p-curves-input.md`、`docs/contracts/allocation-input.md`（输入）和 `docs/contracts/sections.v1.md`（输出）。
4. `docs/step1-request.md`：对第 1 步的补充需求（已在 fsm-mg v0.22 落地，留作记录）。

## 上游
- 第 1 步仓库：https://github.com/BMGBMZZZZZ/fsm-mg （main 分支，Python 版）。只读，不在本仓库会话里修改它。
- 输入只用第 1 步批算的 p_curves 产物：`p_curves.csv`、`batch_summary.json` 的 `p_curves` 块、`p_curves_modes.csv`、`p_curves_mode_reps.csv`（fsm-mg v0.22 起）。格式以 fsm-mg `docs/step1-design.md` §9.5、§9.5.1 为准。方式补充断面取 `p_curves_mode_reps.csv`，不用 `p_curves_modes.csv` 的 `rep_*`。
- 不读逐场景交付包 balance-output.v1、`envelope.csv`、`combos.csv`、批算 `sections.json`。
- 联调数据：在 fsm-mg 仓库运行 `python -m fsm_mg batch examples/m5_batch/batch_p_curves.json --out <dir>` 生成。
- 需要第 1 步改输出时，写成问题清单交给用户，不自行改上游。

## 约定
- Python ≥ 3.10；运行依赖尽量少（numpy 可用；k-medoids 自己实现或用无编译依赖的实现），不依赖任何潮流程序。
- 符号：正 = 向系统发出，负 = 从系统吸收（P_BESS 放电为正，P_GRID 下网为正，负荷为负）。单位 MW / MWh / h。
- 文档、注释、提交说明用中文，关键术语附英文。
- 门槛数值放在配置里，不写死；标明“假设值”。
- 每个功能配测试；手算验算用 fsm-mg 示例批算产物。
- 示例数据为合成数据，不能用于工程结论。

## 代码（v0.8）
- `tos/inputs.py`（M1）、`tos/alloc.py`（M2 功率分配表 allocation.v1；先过 `tos/schemas/allocation.v1.schema.json` 再做跨字段校验，`tos/schemacheck.py` 为 schema 校验：有 jsonschema 用它，否则用最小实现）、`tos/extremes.py` / `tos/cluster.py` / `tos/sections.py`（M3，含构网馈线 `grid_forming`）、`tos/dg.py`（柴发最小 / 最大运行方式）、`tos/output.py` / `tos/check.py` / `tos/cli.py`（M4）；schema 在 `tos/schemas/`。
- 输入：第 1 步 p_curves 产物 + 功率分配表 `config/allocation.json`（`docs/contracts/allocation-input.md`）；命令行 `python -m tos run --batch-dir <dir> --allocation config/allocation.json --out out/`。只出 N-0。
- 分配表编辑页 `tools/allocation-editor.html`（v0.8）：单文件、无外部依赖，`file://` 打开；只编辑 `config/allocation.json`，不另存数据、不引入其他格式。内嵌 schema 须与 `tos/schemas/allocation.v1.schema.json` 逐字相同（改 schema 后运行 `python tools/sync_schema.py`）。改校验规则时 `tos/alloc.py` 与页面两处同改，并在 `tests/data/allocation_cases/` 加用例；页面测试 `tests/test_editor_page.py`（调用 `node tests/page/editor_test.js`，用预装 Playwright）。
- 参数在 `config/params.json`；`energy_err_basis` 已确认取 `load`（v0.6）。柴发参数（rho_max、low_loading、unit_MW）在分配表 `types.DG` 中。
- 测试 `python -m pytest -q`（约 4 min，含编辑页 Playwright 测试）；`tests/data/m5_batch/` 为 fsm-mg v0.23（main `8b1fffd`）示例批算产物（合成数据）；`tests/data/baseline_section_keys.json` 为断面选取回归基准，断面选取规则不变时须逐项相同；上游数据更新时重新生成基准，并在提交说明中列出断面增减。
- 重新生成 `out/` 须用已提交的代码（`code_version` 不带 `-dirty`）：覆盖写入，不要先删除 `out/`。
