import { $, api, btn, close, esc, fail, ib, icon, modal, opt } from "./ui.js"

const operations = {
  sum: "合计",
  mean: "平均值",
  min: "最小值",
  max: "最大值",
  count: "统计行数",
  lookup: "取唯一匹配行",
  copy: "按路径取值",
}
const tableFile = (name) => /\.(csv|tsv|json)$/i.test(name)
const pointer = (s) => {
  const text = s.trim()
  return !text || text.startsWith("/") ? text : "/" + text.replaceAll("~", "~0").replaceAll("/", "~1")
}
const whereLabel = (r) =>
  Object.entries(r.where || {})
    .map(([k, v]) => `${k} = ${JSON.stringify(v)}`)
    .join("")
const summarize = (r) =>
  [
    r.source,
    whereLabel(r),
    r.column,
    operations[r.operation],
    r.decimals == null ? "" : `保留 ${r.decimals} 位小数`,
  ]
    .filter(Boolean)
    .join(" · ")

const automatic = (r) => `${r.target} 与材料复算值一致（${summarize(r)}）`
export function ruleIssue(task, r) {
  if (!task.criteria.includes(r.criterion)) return "验收标准已改动，请重新绑定"
  if (!task.files.some((file) => file.name === r.source)) return "缺少同名材料"
  return ""
}

export function listRules(task) {
  const area = $("data-rules")
  if (!area) return
  area.hidden = !task.data_rules.length
  area.innerHTML = task.data_rules
    .map((r, index) => {
      const issue = ruleIssue(task, r)
      const num = task.criteria.indexOf(r.criterion) + 1
      return `<div class="data-line">
    <div><button class="data-label" data-act="edit-rule" data-id="${index}" type="button">
    ${num ? "第 " + num + " 条　" : ""}<code>${esc(r.target)}</code>　${esc(operations[r.operation])}</button>
    <p>${esc(summarize(r))}</p>${issue ? `<p class="red">${issue} · ${esc(r.criterion)}</p>` : ""}</div>
    <div class="row">${ib("edit-rule", "编辑复算规则 " + (index + 1), "edit", index)}${ib("remove-rule", "移除复算规则 " + (index + 1), "close", index)}</div>
   </div>`
    })
    .join("")
}

export function editRule(task, index, commit, attach) {
  const old = task.data_rules[index]
  const sources = task.files.filter((f) => tableFile(f.name))
  if (!sources.length) {
    modal(
      "从材料复算",
      `<p>先添加 CSV、TSV 或 JSON 材料，再选择需要独立验收的结果字段。工作台会按原始数据计算并保留依据。</p>
   <input type="file" id="rule-pick" accept=".csv,.tsv,.json" hidden>`,
      btn("close", "取消") +
        `<button type="button" id="rule-attach" class="btn primary">${icon("file")}添加材料</button>`
    )
    const picker = $("rule-pick")
    $("rule-attach").onclick = () => picker.click()
    picker.onchange = async () => {
      const file = picker.files[0]
      if (!file) return
      try {
        if (!tableFile(file.name)) throw Error("请添加 CSV、TSV 或 JSON 文件。")
        await attach([file])
        if (picker.isConnected) editRule(task, index, commit, attach)
      } catch (e) {
        if (picker.isConnected) fail(e)
      }
    }
    return
  }
  const free = task.criteria.filter((c) => !task.data_rules.some((r, i) => i !== index && r.criterion === c))
  const allowNew = task.criteria.length < 12
  const lostFile = old && !sources.some((f) => f.name === old.source)
  const lostCriterion = old && !free.includes(old.criterion)
  if (!free.length && !allowNew) throw Error("所有标准已绑定，最多 12 条。请编辑已有规则。")
  const choices = free
    .map((c) => opt(c, "第 " + (task.criteria.indexOf(c) + 1) + " 条　" + c, old?.criterion))
    .join("")
  const keys = task.json_keys
    .map((k) => `<option value="${esc("/" + k.replaceAll("~", "~0").replaceAll("/", "~1"))}"></option>`)
    .join("")
  modal(
    old ? "编辑复算规则" : "从材料复算",
    `<div id="rule-form">
    <div class="rule-choice">
     <label>材料<select id="rule-source">${lostFile ? opt("", "请重新选择材料", "") : ""}${sources.map((f) => opt(f.name, f.name, old?.source)).join("")}</select></label>
     <label>计算方式<select id="rule-operation"></select></label>
     <label id="data-column">数据列<select id="rule-column"></select></label>
     <label id="data-copy" class="span-full" hidden>材料中的字段路径<input id="rule-copy" type="text" value="${esc(old?.operation === "copy" ? old.column : "")}" placeholder="字段名或以 / 开头的路径" maxlength="350"></label>
     <label id="data-round">小数位数<select id="rule-decimals"></select></label>
     <label id="data-filter">筛选列<select id="rule-where"></select></label>
     <label id="data-equals">文本等于<input id="rule-filter" value="${esc(Object.values(old?.where || {})[0])}" type="text" maxlength="500" placeholder="逐字匹配，区分大小写"></label>
     <label class="span-full">成品中的字段路径<input id="rule-target" type="text" list="rule-keys" value="${esc(old?.target || "")}" placeholder="填顶层字段名，或用 / 分隔嵌套字段" maxlength="350" spellcheck="false"><datalist id="rule-keys">${keys}</datalist></label>
     <label class="span-full">绑定验收标准<select id="rule-criterion">${lostCriterion ? `<option selected disabled value="">请重新选择验收标准</option>` : ""}${allowNew ? opt("", "新增一条独立标准", old?.criterion || "") : ""}${choices}</select></label>
     <p class="span-full rule-caption" id="rule-caption"></p>
    </div>
    <div role="status" id="rule-preview"></div>
    <p class="hint">${task.format === "json" ? "" : "应用后，输出格式将切换为 JSON。"}只绑定能由该字段单独判定的标准。复算结果将优先于复核意见。${old ? "更换绑定时会保留原文字标准。" : ""}</p>
  </div>`,
    btn("close", "取消") +
      `<button class="btn primary" type="button" id="rule-apply" disabled>${icon("check")}应用规则</button>`,
    true
  )
  const form = $("rule-form"),
    apply = $("rule-apply"),
    preview = $("rule-preview")
  const get = (id) => $("rule-" + id).value
  const source = () => sources.find((f) => f.name === get("source"))
  let seq = 0,
    timer,
    ready = false,
    accepted = null
  function invalidate() {
    seq++
    clearTimeout(timer)
    accepted = null
    apply.disabled = true
  }
  function message(text, bad = false) {
    preview.className = bad ? "error" : ""
    preview.textContent = text
  }
  const renaming = () => old && get("criterion") === old.criterion && old.criterion === automatic(old)
  function draft() {
    const op = get("operation"),
      filter = get("where")
    const target = pointer(get("target"))
    const rule = {
      source: get("source"),
      target,
      operation: op,
      column: op === "count" ? "" : op === "copy" ? pointer(get("copy")) : get("column"),
      where: op !== "copy" && filter ? { [filter]: get("filter") } : {},
      decimals: $("data-round").hidden || get("decimals") === "" ? null : Number(get("decimals")),
    }
    const original = get("criterion")
    const name = automatic(rule)
    rule.criterion = renaming() ? name : original || name
    $("rule-caption").hidden = !target || original === rule.criterion
    $("rule-caption").textContent = rule.criterion
    return rule
  }
  function refresh() {
    invalidate()
    if (!ready) return
    const rule = draft()
    if (!rule.target) return message("填写成品字段后，在这里预览复算结果。")
    if ($("rule-criterion").selectedOptions[0]?.disabled)
      return message("原标准已更改，请重新选择绑定。", true)
    if (get("criterion") !== rule.criterion && task.criteria.includes(rule.criterion))
      return message("同名标准已存在，请直接选择对应的验收标准。", true)
    if ([...rule.criterion].length > 500)
      return message("自动生成的标准超过 500 字，请先手动填写一条简短标准。", true)
    const current = seq,
      material = source()
    message("正在本机复算…")
    timer = setTimeout(async () => {
      try {
        const r = await api("data/preview", "POST", { rule, material })
        if (!form.isConnected || current !== seq) return
        preview.innerHTML = `<div>${esc(r.basis)}</div><strong><code>${esc(r.target)}</code> 应为 <code>${esc(r.expected)}</code></strong>`
        accepted = rule
        apply.disabled = false
      } catch (e) {
        if (form.isConnected && current === seq) message(e.message, true)
      }
    }, 150)
  }

  function setMethod(initial = false) {
    const op = get("operation")
    const copy = op === "copy"
    $("data-column").hidden = copy || op === "count"
    $("data-round").hidden = !["mean", "sum", "min", "max"].includes(op)
    $("data-copy").hidden = !copy
    $("data-filter").hidden = $("data-equals").hidden = copy
    $("rule-filter").disabled = !get("where")
    const value = initial && old?.decimals != null ? old.decimals : op === "mean" ? 2 : ""
    $("rule-decimals").innerHTML =
      (op === "mean" ? "" : opt("", "保留原精度", value)) +
      Array.from({ length: 11 }, (_, i) => opt(i, "保留 " + i + " 位", value)).join("")
    refresh()
  }
  async function load(initial = false) {
    invalidate()
    ready = false
    const current = seq
    const file = source()
    if (!file) return message("未找到原材料，请确认数据来源并重新选择。", true)
    const saved = initial && old?.source === file.name ? old : null
    for (const id of ["operation", "where", "column", "decimals"]) $("rule-" + id).innerHTML = ""
    if (!saved) {
      $("rule-filter").value = ""
      $("rule-copy").value = ""
    }
    message("正在读取材料…")
    try {
      const desc = await api("data/columns", "POST", file)
      if (!form.isConnected || current !== seq) return
      const options = Object.entries(operations).filter(([op]) =>
        op === "copy" ? /\.json$/i.test(file.name) : desc.table
      )
      $("rule-operation").innerHTML = options
        .map(([k, name]) => opt(k, name, saved?.operation || (!desc.columns.length ? "count" : "sum")))
        .join("")
      const missing = (v) => (v && !desc.columns.includes(v) ? opt(v, "缺少列 · " + v, v) : "")
      $("rule-column").innerHTML =
        (saved?.operation === "copy" ? "" : missing(saved?.column)) +
        desc.columns.map((k) => opt(k, k, saved?.column)).join("")
      const originalFilter = Object.keys(saved?.where || {})[0] || ""
      $("rule-where").innerHTML =
        missing(originalFilter) +
        opt("", "全部记录", originalFilter) +
        desc.columns.map((k) => opt(k, k, originalFilter)).join("")
      ready = true
      setMethod(!!saved)
    } catch (e) {
      if (form.isConnected && current === seq) message(e.message, true)
    }
  }
  form.oninput = (e) => {
    if (e.target.id === "rule-source") return load()
    if (!ready) return
    if (e.target.id === "rule-operation") return setMethod()
    if (e.target.id === "rule-where") {
      $("rule-filter").disabled = !get("where")
      $("rule-filter").value = ""
    }
    refresh()
  }
  apply.onclick = () => {
    if (!ready || !accepted || !form.isConnected) return
    const r = accepted
    if (JSON.stringify(draft()) !== JSON.stringify(r)) {
      refresh()
      return
    }
    const rewrite = renaming()
    invalidate()
    close()
    commit(r, index, rewrite)
  }
  load(true)
}

// The two values are display strings supplied by the verifier. Keep them as-is
// instead of converting long identifiers and high-precision decimals to Number.
export function materialEvidence(checks) {
  const rows = checks.filter((c) => c.source === "material")
  if (!rows.length) return ""
  const counts = rows.filter((c) => c.ok).length
  const body = rows
    .map(
      (c) =>
        `<tbody><tr><th scope="row"><span class="row ${c.ok ? "matched" : "differs"}">${icon(c.ok ? "check" : "close", 15)}<span class="sr-only">${c.ok ? "通过" : "未通过"}</span><code>${esc(c.target)}</code></span></th>
   <td><code>${esc(c.expected)}</code></td><td class="${c.ok ? "matched" : "differs"}"><code>${esc(c.actual)}</code></td></tr>
   <tr><td colspan="3">${esc(c.basis)}</td></tr></tbody>`
    )
    .join("")
  return `<section class="data-proof">
 <table aria-label="材料复算明细"><caption>材料复算　${counts} / ${rows.length} 项通过</caption>
 <thead><tr><th>成品字段</th><th>按材料复算</th><th>实际提交</th></tr></thead>
 ${body}</table></section>`
}
