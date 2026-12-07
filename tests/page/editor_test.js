/* 分配表编辑页 tools/allocation-editor.html 的页面测试（Node + Playwright，用环境预装的 chromium）。
 *
 *   node tests/page/editor_test.js --out <目录>
 *
 * 在 <目录> 写出 results.json、保存出的分配表与截图（deviceScaleFactor 1）；判定由 tests/test_editor_page.py 完成
 * （与 Python 逐项比较）。本脚本自身只在页面报 JS 错误或流程断言失败时以非 0 退出。
 *   1. 一致性：tests/data/allocation_cases/ 每个用例的 ALLOC.check 判定与错误位置；
 *   2. out/sections.json 全部断面：用 config/allocation.json 计算的馈线 MW 与构网馈线；
 *   3. 界面：打开 config/allocation.json → 非法输入报错 → 改 LOAD_IMP 的 n 与规则 → 保存（下载）；
 *      导入 CSV（冲突选“以分配表为准”）→ 保存；导入另一份 CSV、指定构网储能馈线 → 预览 S006 并读出数值。
 */
"use strict";
const { chromium } = require("playwright");
const fs = require("fs");
const path = require("path");

const ROOT = path.resolve(__dirname, "..", "..");
const PAGE = "file://" + path.join(ROOT, "tools", "allocation-editor.html");
const TYPES = ["PV", "WT", "BESS", "DG", "GRID", "LOAD_IMP", "LOAD_NON"];

function arg(name, dflt) { const i = process.argv.indexOf(name); return i > 0 ? process.argv[i + 1] : dflt; }
function assert(cond, msg) { if (!cond) throw new Error("断言失败：" + msg); }

(async () => {
  const out = path.resolve(arg("--out", path.join(ROOT, "out", "page-test")));
  fs.mkdirSync(out, { recursive: true });
  const browser = await chromium.launch();
  const ctx = await browser.newContext({ viewport: { width: 1400, height: 1000 }, deviceScaleFactor: 1, acceptDownloads: true });
  const page = await ctx.newPage();
  const pageErrors = [];
  page.on("pageerror", (e) => pageErrors.push(String(e)));
  page.on("console", (m) => { if (m.type() === "error") pageErrors.push(m.text()); });
  page.on("dialog", (d) => d.accept());
  await page.goto(PAGE);
  const results = { cases: [], alloc: {}, steps: [] };

  // ---- 1. 一致性用例
  const cdir = path.join(ROOT, "tests", "data", "allocation_cases");
  const cases = JSON.parse(fs.readFileSync(path.join(cdir, "cases.json"), "utf8")).cases;
  for (const c of cases) {
    const text = fs.readFileSync(path.join(cdir, c.file), "utf8");
    const ta = c.type_active || Object.fromEntries(TYPES.map((t) => [t, true]));
    const r = await page.evaluate(([t, a]) => ALLOC.check(t, a), [text, ta]);
    results.cases.push({ file: c.file, valid: r.valid, locs: [...new Set(r.errors.map((e) => e.loc))].sort(),
      messages: r.errors.map((e) => e.message) });
  }

  // ---- 2. 示例断面的馈线 MW
  const allocText = fs.readFileSync(path.join(ROOT, "config", "allocation.json"), "utf8");
  const sections = JSON.parse(fs.readFileSync(path.join(ROOT, "out", "sections.json"), "utf8")).sections;
  results.alloc = await page.evaluate(([t, secs]) => {
    const r = ALLOC.check(t, null);
    if (!r.valid) return { error: r.errors };
    const o = {};
    for (const s of secs) {
      const a = ALLOC.allocate(r.feeders, s.P_type_MW);
      o[s.section_id] = { P_MW: a.P_MW, conserved: Object.values(a.types).every((x) => x.conserved && x.sign_ok),
        grid_forming: ALLOC.gridForming(s.state, s.on, r.feeders, r.gfIds) };
    }
    return o;
  }, [allocText, sections]);

  // ---- 3. 界面流程
  const text = (sel) => page.textContent(sel);
  const docText = () => page.textContent("#json-text");
  async function setField(ptr, value) {
    const el = page.locator(`input[data-ptr="${ptr}"]`);
    await el.fill(String(value));
    await el.dispatchEvent("change");
  }
  async function saveTo(name) {
    const [dl] = await Promise.all([page.waitForEvent("download"), page.click("#btn-save")]);
    const p = path.join(out, name);
    await dl.saveAs(p);
    return p;
  }

  await page.setInputFiles("#file-open", path.join(ROOT, "config", "allocation.json"));
  assert((await text("#verdict")).includes("校验通过"), "打开示例分配表后应校验通过");
  assert((await page.locator("#feeder-summary tr").count()) === 12, "馈线一览应有 11 条馈线");
  results.steps.push("打开 config/allocation.json：校验通过，11 条馈线");

  // 非法输入：PV 的 n 填 1.5 → 字段与右侧都报错，保存按钮不可用
  await setField("/types/PV/n", "1.5");
  assert((await text("#verdict")).includes("有错误"), "n = 1.5 应报错");
  assert((await text("#card-PV")).includes("types.PV.n 应为非负整数"), "错误应显示在 PV 的 n 字段");
  assert(await page.isDisabled("#btn-save"), "有错误时保存按钮应不可用");
  await page.screenshot({ path: path.join(out, "editor-error.png") });
  await setField("/types/PV/n", "2");
  assert((await text("#verdict")).includes("校验通过"), "改回 n = 2 后应通过");
  results.steps.push("PV.n = 1.5：字段与校验结果报错、不能保存；改回 2 后通过");

  // 改 LOAD_IMP：n = 3，rule = weights，权重 0.5 / 0.3 / 0.2
  await setField("/types/LOAD_IMP/n", "3");
  await page.selectOption('select[data-ptr="/types/LOAD_IMP/rule"]', "weights");
  const w0 = JSON.parse(await docText()).types.LOAD_IMP.weights;
  assert(JSON.stringify(w0) === JSON.stringify([0.333333, 0.333333, 0.333334]), "切到 weights 应自动均分：" + JSON.stringify(w0));
  for (const [k, v] of [[0, "0.5"], [1, "0.3"]]) await page.fill(`input[data-ptr="/types/LOAD_IMP/weights/${k}"]`, v);
  assert((await text("#card-LOAD_IMP")).includes("之和应为 1"), "权重之和不为 1 时应报错");
  await page.fill('input[data-ptr="/types/LOAD_IMP/weights/2"]', "0.2");
  assert((await text("#verdict")).includes("校验通过"), "权重 0.5/0.3/0.2 应通过");
  results.saved_edit = await saveTo("saved_edit.json");
  results.steps.push("LOAD_IMP n = 3、weights 0.5/0.3/0.2，保存为 saved_edit.json");

  // 导入有冲突的 CSV：PV 以分配表为准；类型非法行跳过；重复编号以先出现的为准
  await page.setInputFiles("#file-csv", path.join(ROOT, "tests", "data", "feeder_csv", "feeders_conflict.csv"));
  await page.waitForSelector("#csv-dialog");
  const dlg = await text("#csv-dialog");
  assert(dlg.includes("DIESEL") && dlg.includes("LD-I3") && dlg.includes("以 CSV 为准"), "对话框应列出非法类型、重复编号与 n 冲突");
  assert((await page.locator("#csv-plan tr.conflict").count()) === 1, "只有 PV 与已填 n 冲突");
  await page.screenshot({ path: path.join(out, "csv-dialog.png") });
  await page.check('input[name="csv-n-PV"][value="table"]');
  await page.click("#csv-apply");
  const d1 = JSON.parse(await docText());
  assert(!("PV" in d1.names) && d1.types.PV.n === 2, "PV 以分配表为准：不导入");
  assert(JSON.stringify(d1.names.LOAD_IMP) === JSON.stringify(["LD-I1", "LD-I2", "LD-I3"]), "LOAD_IMP 编号来自 CSV");
  assert((await text("#verdict")).includes("校验通过"), "导入后应通过");
  results.saved_csv = await saveTo("saved_csv.json");
  results.csv_names = d1.names;
  results.steps.push("导入 feeders_conflict.csv（PV 以分配表为准，跳过 DIESEL 行，LD-I3 取先出现的），保存为 saved_csv.json");

  // 再导入无冲突的 CSV（BOM + CRLF），并只让 ESS-A 构网
  await page.setInputFiles("#file-csv", path.join(ROOT, "tests", "data", "feeder_csv", "feeders_ok.csv"));
  await page.waitForSelector("#csv-dialog");
  await page.click("#csv-apply");
  await page.check('input[name="gf-mode"][value="list"]');
  await page.uncheck('input[data-gf="ESS-B"]');
  const d2 = JSON.parse(await docText());
  assert(JSON.stringify(d2.types.BESS.grid_forming) === JSON.stringify(["ESS-A"]), "grid_forming 应为 [ESS-A]");
  assert((await text("#verdict")).includes("校验通过"), "指定构网馈线后应通过");
  results.steps.push("导入 feeders_ok.csv（BOM、CRLF），grid_forming = [ESS-A]");

  // 预览：载入 sections.json + manifest.json，选 S006（孤网、柴发在线）
  await page.click('.tab[data-tab="preview"]');
  await page.setInputFiles("#file-sections", [path.join(ROOT, "out", "sections.json"), path.join(ROOT, "out", "manifest.json")]);
  await page.waitForSelector("#sec-select");
  assert((await page.locator("#sec-select option").count()) === sections.length, "下拉应列出全部断面");
  const k = sections.findIndex((s) => s.section_id === "S006");
  await page.selectOption("#sec-select", String(k));
  results.preview = {
    section_id: "S006",
    doc: await docText(),
    P_MW: Object.fromEntries(await page.$$eval("#alloc-table td[data-feeder]", (tds) => tds.map((td) => [td.dataset.feeder, Number(td.dataset.mw)]))),
    conserved: await page.$$eval("#alloc-table td[data-conserved]", (tds) => tds.every((td) => td.dataset.conserved === "true")),
    gf_now: (await text("#gf-now")).split("、"),
    dg_min: await text("#dg-min"),
    dg_max: await text("#dg-max"),
    option: await page.$eval("#sec-select", (s) => s.options[s.selectedIndex].textContent),
  };
  await page.screenshot({ path: path.join(out, "preview.png"), fullPage: true });
  await page.click('.tab[data-tab="edit"]');
  await page.evaluate(() => { document.getElementById("main").scrollTop = 0; });
  await page.screenshot({ path: path.join(out, "editor.png") });
  results.steps.push("预览 S006：读出馈线 MW、构网馈线与柴发负载率");

  results.page_errors = pageErrors;
  fs.writeFileSync(path.join(out, "results.json"), JSON.stringify(results, null, 1));
  await browser.close();
  if (pageErrors.length) { console.error("页面错误：", pageErrors); process.exit(1); }
  console.log(`页面测试完成：${results.cases.length} 个用例、${Object.keys(results.alloc).length} 张断面 → ${out}`);
})().catch((e) => { console.error(e); process.exit(1); });
