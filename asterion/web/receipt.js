// Explicit projections keep private run data out of the downloaded document.
import { changes as changeLabels, strategyName } from "./iteration.js"
import { esc } from "./ui.js"

const matched = (value) => value === true
const ratio = (values) => (values.length ? `${values.filter(matched).length} / ${values.length}` : "—")
const number = (value) => (Number.isFinite(value) ? String(value) : "—")
const finalFlags = (v) => v.effective ?? v.review?.verdicts ?? []
const checks = (v) => v.checks.filter((c) => c.source !== "fact" || !v.review)
const nameOf = (labels, key, other) => (Object.hasOwn(labels, key) ? labels[key] : other)
const labels = {
  artifact: "交付检查",
  training: "验证集评分",
  material: "材料复算",
  extension: "插件检查",
  revision: "本轮修订",
  fact: "程序复算",
}
const sourceOf = (row) => nameOf(labels, row.source, "规则检查")
const active = (status) => (status === "completed" ? "已完成" : "待检查")
const stops = {
  external: "外部操作待核对",
  stalled: "连续多轮无显著改进",
  blocked: "等待补充信息",
  goal: "达到寻优目标",
  direct: "单次执行结束",
  accepted: "达到验收标准",
  confirmation: "等待人工核对",
  decision: "已记录人工裁定",
  budget: "达到轮数上限",
  revision: "本轮修订结束",
}

function verdict(flag, unknown = "待确认") {
  if (flag === true) return '<span class="pass">通过</span>'
  if (flag === false) return '<span class="fail">未通过</span>'
  return `<span class="pending">${esc(unknown)}</span>`
}
function status(v) {
  if (v.ok === true) return verdict(true)
  const flags = finalFlags(v)
  if (v.passed === false || v.checks.some((c) => !c.ok) || flags.includes(false)) return verdict(false)
  return flags.includes(null) ? verdict(null) : verdict(false)
}
function source(v, criterion, i) {
  if (v.decision?.indices?.includes(i + 1)) return "人工裁定"
  if (Object.hasOwn(v.facts || {}, criterion)) {
    const measured = v.checks.some((c) => c.source === "material" && c.name === criterion)
    const fact = measured ? "材料复算" : "程序复算"
    return v.conflicts?.includes(i + 1) ? fact + "优先" : fact
  }
  if (v.disputed?.includes(i + 1)) return "复核有分歧"
  if (finalFlags(v)[i] == null) return "等待人工核对"
  return "复核结论"
}

// Labels and cell markup are assembled here, never taken from user-authored HTML.
function table(title, columns, rows, kind = "") {
  if (!rows.length) return ""
  const cells = (row) => row.map((html, i) => `<td data-label="${esc(columns[i])}">${html}</td>`).join("")
  return `<table class="${kind}" aria-label="${esc(title)}"><thead><tr>${columns.map((c) => `<th scope="col">${esc(c)}</th>`).join("")}</tr></thead>
  <tbody>${rows.map((row) => `<tr>${cells(row)}</tr>`).join("")}</tbody></table>`
}

function changes(v, run) {
  const r = run.revisions?.find((x) => x.round === v.round)
  const items = []
  if (r) {
    items.push(`由第 ${number(r.source)} 轮修订`)
    if (r.preserve?.length) items.push(`保持原值 ${r.preserve.length} 项`)
    const count = Object.keys(r.max_chars || {}).length
    if (count) items.push(`限长 ${count} 项`)
  } else if (v.parent) items.push(`参考第 ${number(v.parent)} 轮`)
  else if (v.round === 1) items.push("首次生成")
  if (v.repeat_of) items.push(`与第 ${number(v.repeat_of)} 轮原文相同`)
  else if (v.equivalent_to) items.push(`与第 ${number(v.equivalent_to)} 轮等价`)
  if (v.repair?.applied) items.push("已修复并复验")
  return items.join("，") || "—"
}
function metrics(run, version, details) {
  const metric = run.versions.find((v) => v.metric)?.metric || run.task.goal
  const name = details && metric?.name ? metric.name : "指标"
  const heading = metric ? [name + (metric.direction === "min" ? " ↓" : " ↑")] : []
  const rows = run.versions.map((v) => {
    const labels = []
    if (v.round === version.round) labels.push("所选")
    if (v.round === run.best && v.ok) labels.push("推荐")
    return [
      `<b>第 ${number(v.round)} 轮</b>${labels.length ? `<small class="selected">${labels.join(" · ")}</small>` : ""}`,
      esc(changes(v, run)) +
        (v.iteration
          ? `<small>${esc(changeLabels[v.iteration.change])} · ${v.iteration.action === "stop" ? "结束" : "继续"}</small>`
          : ""),
      ratio(checks(v).map((c) => c.ok)),
      ratio(finalFlags(v)),
      ...(metric ? [number(v.metric?.value)] : []),
      status(v),
    ]
  })
  const goal = run.task.goal
  const hint = goal
    ? `<p class="note">目标为 ${esc(name)} ${goal.direction === "min" ? "≤" : "≥"} ${number(goal.value)}，通过验收后才算达成目标。</p>`
    : ""
  return (
    table("版本记录", ["轮次", "变化", "本机检查", "逐项验收", ...heading, "结论"], rows, "versions") + hint
  )
}

function criteria(task, v, details) {
  const flags = finalFlags(v)
  if (!flags.length) return '<p class="note">本轮没有逐项复核记录，结论仅涵盖本机检查。</p>'
  const local = v.review?.source === "local"
  const rows = flags.map((adopted, i) => {
    const criterion = task.criteria?.[i] || "按任务说明完整交付，内容与给定材料一致。"
    return [
      details ? esc(criterion) : `第 ${i + 1} 项`,
      local ? "—" : verdict(v.review?.verdicts?.[i], "无结论"),
      verdict(adopted),
      source(v, criterion, i),
    ]
  })
  return table("逐项验收", ["标准", "原始复核", "最终采用", "依据"], rows, details ? "criteria" : "compact")
}

function evidence(c) {
  if (c.source === "material")
    return `<small>${esc(c.target)}　${esc(c.basis)}</small><small>期望　${esc(c.expected)}　　实际　${esc(c.actual)}</small>`
  if (c.source === "revision" && c.detail) return `<small>${esc(c.detail)}</small>`
  return ""
}
function localChecks(version, details) {
  const items = checks(version)
  if (!items.length) return '<p class="note">程序事实已列入逐项验收。</p>'
  if (details)
    return table(
      "本机检查",
      ["来源", "检查项与依据", "结论"],
      items.map((c) => [sourceOf(c), esc(c.name) + evidence(c), verdict(c.ok)]),
      "detail"
    )
  const groups = new Map()
  for (const item of items) {
    const name = sourceOf(item)
    if (!groups.has(name)) groups.set(name, [])
    groups.get(name).push(item.ok)
  }
  return table(
    "本机检查",
    ["来源", "通过", "未通过", "合计"],
    [...groups].map(([label, values]) => [
      label,
      values.filter(matched).length,
      values.filter((x) => !x).length,
      values.length,
    ]),
    "group"
  )
}
function stamp(value) {
  if (!Number.isFinite(value)) return ""
  const dt = new Date(value)
  if (!Number.isFinite(dt.getTime())) return ""
  return new Intl.DateTimeFormat("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).format(dt)
}
function executionSummary(run, v, details) {
  const a = v.artifacts
  if (!a) return ""
  const mode = nameOf(
    { tools: "工具协作", python: "Python 流水线", ml: "机器学习" },
    run.task.execution?.kind,
    "执行"
  )
  const tools = (run.execution_log || []).filter((x) => x.round === v.round && x.kind === "tool")
  const summary = [
    mode,
    `工作文件 ${number(Object.keys(a.files).length)} 份`,
    `工具成功 ${ratio(tools.map((row) => row.ok))}`,
    `已压缩 ${number(a.folds)} 组调用记录`,
  ]
  if (a.training)
    summary.push(
      `训练 ${number(a.training.training_rows)} 行 · 验证 ${number(a.training.validation_rows)} 行`
    )
  const items = a.stages.map((s, i) => [
    details ? esc(s.name) : `第 ${i + 1} 阶段`,
    nameOf({ generate: "新建", reuse: "沿用", edit: "局部修改" }, s.mode, "已执行"),
    number(s.repairs),
    number(s.ms),
  ])
  return `<section><h2>执行概况</h2><p>${summary.join("　·　")}</p>${table("阶段与执行", ["阶段", "源码", "修复次数", "执行耗时（毫秒）"], items, "group")}</section>`
}
function overview(run) {
  const engine = nameOf({ api: "模型 API", manual: "逐步交接", local: "本机求解" }, run.engine, "模型 API")
  const mode = run.task.mode === "direct" ? "单次执行" : nameOf(strategyName, run.task.strategy, "迭代复核")
  const stop = nameOf(stops, run.stop_reason, "")
  const budget =
    run.task.mode === "review" && run.task.strategy === "adaptive"
      ? `已生成 ${number(run.versions.length)} / ${number(run.task.rounds)} 轮，连续 ${number(run.task.patience ?? 3)} 轮无显著改进时停止`
      : ""
  return [engine, mode, budget, `模型请求 ${number(run.requests)} 次`, `运行${active(run.status)}`, stop]
    .filter(Boolean)
    .join("　·　")
}

export function renderReceipt(run, version, { details = false, output = false } = {}) {
  if (!["completed", "needs_review"].includes(run.status) || !version)
    throw Error("请等待运行结束并选择一个版本。")
  const selected = run.versions.find((v) => v.round === version.round)
  if (!selected) throw Error("所选版本不存在。")
  const task = run.task
  const title = esc(task.title || "未命名任务")
  const flags = finalFlags(selected)
  const report = details === true
  const include = output === true
  const pending = flags.filter((f) => f === null).length
  return `<!doctype html>
<html lang="zh-CN"><head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
<title>${title} · 验收报告</title>
<style>${style}</style>
</head><body><main>
<header><b>Asterion Studio <span>验收报告</span></b><time>${esc(stamp(run.started))}</time></header>
<h1>${title}</h1>
<p class="meta">${esc(overview(run))}</p>
<dl>
<div><dt>所选版本</dt><dd>第 ${number(selected.round)} 轮</dd></div>
<div><dt>本轮结论</dt><dd>${status(selected)}</dd></div>
<div><dt>本机检查通过</dt><dd>${ratio(checks(selected).map((c) => c.ok))}</dd></div>
<div><dt>逐项验收通过</dt><dd>${ratio(flags)}</dd></div>
</dl>
${pending ? `<p class="note">本轮仍有 ${pending} 项需人工确认，请在工作台核对。</p>` : ""}
<section><h2>版本记录</h2>${metrics(run, selected, report)}</section>
${executionSummary(run, selected, report)}
<section><h2>逐项验收</h2>${criteria(task, selected, report)}</section>
<section><h2>本机检查</h2>${localChecks(selected, report)}</section>
${include ? `<section><h2>所选成品原文</h2><pre>${esc(selected.output)}</pre></section>` : ""}
<footer>${report ? "含标准、检查名称与复算明细" : "仅列序号与检查计数"}　·　${include ? "含本轮成品" : "未附成品"}　·　不含人工裁定理由与接口配置</footer>
</main></body></html>`
}

const style = `
*{box-sizing:border-box}
:root{color-scheme:light;--navy:#132b4c;--blue:#1e50cd;--muted:#4e6177;--line:#d7e1eb}
body{margin:0;background:white;color:var(--navy);font:15px/1.65 "Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
main{width:min(100%,990px);padding:38px 46px 52px;margin:auto}
header{display:flex;justify-content:space-between;align-items:baseline;gap:8px;flex-wrap:wrap;border-top:4px solid var(--blue);padding-top:13px;color:var(--blue)}
header b{font-size:18px;letter-spacing:-.4px}
header span{color:var(--navy);border-left:1px solid var(--line);padding-left:16px;margin-left:12px;letter-spacing:.04em;font-size:15px}
time,.meta,small,.note,footer{color:var(--muted);font-size:13px}
h1{margin:31px 0 7px;font-size:30px;line-height:1.35;letter-spacing:-.02em}
.meta,.note{margin:6px 0}
dl{border-block:1px solid var(--line);display:grid;grid-template-columns:repeat(4,minmax(0,1fr));padding:18px 0 16px;gap:14px;margin:23px 0 10px}
dt{font-size:13px;color:var(--muted)}
dd{margin:4px 0 0;font-size:22px;line-height:1.4;font-weight:650}
h2{margin:28px 0 8px;font-size:17px;break-after:avoid}
table{width:100%;border-collapse:collapse;table-layout:fixed;font-size:14px;text-align:left}
th,td{padding:10px 12px;vertical-align:top;border-bottom:1px solid var(--line)}
th{color:#405571;font-size:13px;font-weight:600;background:#f0f5fa;border-top:1px solid var(--line)}
.versions th:nth-child(2){width:35%}
.criteria th:first-child{width:45%}
.criteria th:last-child{width:23%}
.detail th:nth-child(2){width:66%}
small{display:block;margin-top:3px;white-space:pre-wrap}
.selected{color:var(--blue);font-weight:600}
.pass{color:#086241}
.fail{color:#a82c39}
.pending{color:#8a4d09}
.pass,.fail,.pending{font-weight:600}
pre{font:14px/1.65 ui-monospace,"Cascadia Mono",monospace;white-space:pre-wrap;overflow-wrap:anywhere;border-top:1px solid var(--line);padding:14px 0;margin:0}
footer{margin:28px 0 0;padding:13px 0 0;border-top:1px solid var(--line)}
@media screen and (max-width:760px) {
  main{padding:22px 18px 32px}
  h1{font-size:23px;margin-top:23px}
  dl{grid-template-columns:repeat(2,minmax(0,1fr));gap:14px}
  dd{font-size:20px}
  .compact th,.group th,.compact td,.group td{padding:8px 4px;font-size:13px}
  .compact th:first-child{width:21%}
  .compact th:last-child{width:31%}
  .group th:first-child{width:31%}
  :is(.versions,.criteria,.detail),:is(.versions,.criteria,.detail) tbody{display:block}
  :is(.versions,.criteria,.detail) thead{position:absolute;clip-path:inset(50%);width:1px;height:1px;overflow:hidden}
  :is(.versions,.criteria,.detail) tr{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));border-top:1px solid var(--line);gap:7px 12px;padding:11px 0}
  :is(.versions,.criteria,.detail) td{border:0;padding:0;min-width:0}
  :is(.versions,.criteria,.detail) td::before{content:attr(data-label);color:var(--muted);display:block;font-size:12px}
  .criteria td:first-child,.criteria td:last-child,.versions td:nth-child(2),.detail td:nth-child(2){grid-column:1/-1}
  .versions td:nth-child(2),.detail td:nth-child(2){grid-row:2}
  .versions .selected{display:inline;margin-left:7px}
}
@page{size:A4;margin:14mm 15mm 16mm}
@media print{
  main{width:100%;padding:0}
  body,table{font-size:10pt;line-height:1.45}
  h1{margin:15pt 0 4pt;font-size:18pt}
  h2{margin:14pt 0 5pt;font-size:12pt}
  header{padding-top:7pt}
  header b,dd{font-size:13pt}
  dt,th,time,small,.meta,.note,footer{font-size:9pt}
  dl{margin:10pt 0 4pt;padding:8pt 0;break-inside:avoid}
  th,td{padding:5pt 6pt}
  tr{break-inside:avoid}
  pre{font-size:9pt;orphans:3;widows:3}
  footer{margin-top:14pt;padding-top:7pt}
}
`
