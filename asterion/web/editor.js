import {
  isCount,
  maxRounds,
  invalidField,
  validNumber,
  readCount,
  readDelta,
  policySummary,
} from "./iteration.js"
import {
  setup,
  applyExecution,
  testRuntime,
  selector,
  metricOf,
  budget as limit,
  perRound,
  permission,
} from "./execution.js"
import { showConfig } from "./config.js"
import { editRule, listRules, materialEvidence, ruleIssue } from "./data-rules.js"
import { showRoles, toolInfo, extensionFor, extensionOptions, metricName } from "./tools.js"
import {
  $,
  api,
  modalToken,
  isCurrentModal,
  btn,
  ib,
  esc,
  icon,
  modal,
  close,
  toast,
  download,
  opt,
  state,
  formats,
  fmt,
} from "./ui.js"

const empty = () => ({
  version: 1,
  output_schema: {},
  data_rules: [],
  strategy: "adaptive",
  patience: 3,
  min_delta: 0,
  goal: null,
  unordered_arrays: [],
  confirm_unverified: false,
  title: "",
  instructions: "",
  criteria: [],
  required: [],
  forbidden: [],
  json_keys: [],
  min_length: 0,
  max_length: 120000,
  files: [],
  rounds: 8,
  format: "markdown",
  mode: "review",
})
let draft = empty(),
  schemaText = "",
  goalText = "",
  engineKey = "api:",
  source = null,
  dirty = false,
  pending = null,
  serial = 0
const letters = (s) => [...s].length
const lines = (s) =>
  s
    .split(/\r?\n/)
    .map((x) => x.trim())
    .filter(Boolean)
const onEditor = () => !!$("instructions")

export function memoryQuery() {
  return [...[draft.title, draft.instructions, ...draft.criteria].join("\n")].slice(0, 35000).join("")
}
function setDirty(value = true) {
  dirty = value
  serial++
  if ($("save-state")) $("save-state").textContent = dirty ? "有未保存的更改" : source ? "已保存到任务库" : ""
  if ($("save-label")) $("save-label").textContent = source ? "保存更改" : "保存任务"
}
export function protectDraft(event) {
  if (!dirty) return
  event.preventDefault()
  event.returnValue = ""
}
export function detached(id) {
  if (source?.id === id) {
    source = null
    setDirty()
  }
}
export function replace(task = null, doc = null, requestedEngine = "") {
  if (dirty) {
    pending = () => load(task, doc, requestedEngine)
    modal(
      "替换当前草稿？",
      "<p>工作台有未保存的更改。继续后，这些更改将丢失。</p>",
      btn("close", "返回") + btn("replace", "放弃更改并继续", "", "danger")
    )
  } else load(task, doc, requestedEngine)
}
function load(task, doc, requestedEngine) {
  draft = { ...empty(), ...structuredClone(task || {}) }
  schemaText = Object.keys(draft.output_schema).length ? JSON.stringify(draft.output_schema, null, 2) : ""
  goalText = String(draft.goal?.value ?? "")
  engineKey = requestedEngine || "api:"
  if (requestedEngine) {
    try {
      extensionFor(requestedEngine)
    } catch {
      engineKey = ""
    }
  }
  source = doc
  setDirty(Boolean(task && !doc))
  close()
  if (location.hash !== "#editor") location.hash = "editor"
  else showEditor()
  requestAnimationFrame(() => $("instructions")?.focus())
}
function validate(task) {
  const invalid = invalidField(task)
  if (invalid) {
    $(invalid[0])?.focus()
    throw Error(invalid[1])
  }
  if (task === draft && goalText.trim() && !validGoal()) {
    $("goal")?.focus()
    throw Error("请输入有效的数字目标，或留空。")
  }
  if (task.data_rules?.some((r) => !task.criteria.includes(r.criterion))) {
    $("criteria")?.focus()
    throw Error("验收标准已改动。请编辑对应的复算规则，重新绑定当前标准。")
  }
  if (task === draft && task.format === "json") {
    try {
      const obj = JSON.parse(schemaText.trim() || "{}")
      if (!obj || Array.isArray(obj) || typeof obj !== "object") throw Error()
      draft.output_schema = obj
    } catch {
      if ($("match")) $("match").open = true
      $("output_schema")?.focus()
      throw Error("JSON 结构约束需要填写合法的 JSON 对象，也可以留空。")
    }
  }
  if (!task.instructions.trim()) {
    $("instructions")?.focus()
    throw Error("请先填写任务说明。")
  }
  if (letters(task.instructions) > 30000) throw Error("任务说明最多 30,000 个字符。")
  for (const [key, title] of [
    ["criteria", "验收标准"],
    ["required", "必含文本"],
    ["forbidden", "禁用文本"],
    ["json_keys", "JSON 顶层字段"],
  ]) {
    const a = task[key]
    const max = key === "json_keys" ? 24 : 12
    if (a.length > max || a.some((x) => letters(x) > 500) || new Set(a).size !== a.length) {
      if (key !== "criteria" && $("match")) $("match").open = true
      $(key)?.focus()
      throw Error(title + "最多 " + max + " 条，每条不超过 500 字，内容不能重复。")
    }
  }
}
function nameFor(task) {
  return (
    task.title.trim() ||
    task.instructions
      .trim()
      .split(/\r?\n/)[0]
      .replace(/^#+\s*/, "")
      .slice(0, 44) ||
    "未命名任务"
  )
}
function needsConnection() {
  return engineKey.startsWith("api:") && !state.settings.ready
}
function modelRow() {
  const s = state.settings
  const provider = s.endpoint ? new URL(s.endpoint).host : ""
  const label = s.ready ? s.model : s.model ? "重新填写 API Key" : "配置模型 API"
  const note = s.ready
    ? "已配置 · " + provider
    : s.model
      ? s.model + " · " + provider
      : "填写接口地址、模型 ID 和密钥"
  return `<button type="button" data-act="config" class="api-target" aria-label="配置模型接口">
    ${icon("plug", 18)}
    <span class="api-label"><strong class="truncate">${esc(label)}</strong><small class="truncate">${esc(note)}</small></span>
    ${icon("right", 16)}</button>`
}
export function syncModel() {
  if (!$("link-model")) return
  $("link-model").innerHTML = modelRow()
  const missing = needsConnection()
  $("execute-task").innerHTML =
    `${icon(missing ? "plug" : "play", 15)}${missing ? "配置 API" : "运行任务"}<kbd>Ctrl ↵</kbd>`
}
function stageArt(direct, local, advanced) {
  const stages = direct
    ? [
        [58, "输入", 0],
        [166, local ? "求解" : advanced ? "执行" : "生成", 1],
        [274, "检查", 2],
      ]
    : [
        [58, local ? "准备" : "规划", 0],
        [166, local ? "求解" : advanced ? "执行" : "生成", 1],
        [274, local ? "复算" : "复核", 2],
      ]
  const items = stages
    .map(
      ([x, name, n]) => `<g transform="translate(${x} 43)">
 <path d="M-23 5 0 17 23 5v6L0 23l-23-12z" fill="${n === 1 ? "#1445cf" : "#d2dfff"}" stroke="${n === 1 ? "#173fc0" : "#8eabef"}"/>
 <path d="M-23 5 0-7 23 5 0 17z" fill="${n === 1 ? "#628afa" : "#e5edff"}" stroke="${n === 1 ? "#1747d3" : "#8eabef"}"/>
 <path d="M-23-4 0 8 23-4v5L0 13l-23-12z" fill="${n === 1 ? "#2551de" : "#e6edff"}" stroke="${n === 1 ? "#1643ca" : "#7398ed"}"/>
 <path d="M-23-4 0-16 23-4 0 8z" fill="${n === 1 ? "#3565f8" : "#fff"}" stroke="${n === 1 ? "#1643ca" : "#7398ed"}"/>
 <path d="${["M-8-5l8-4 9 5M-8-1l5-2 4 2 7-4", "m-8-5 8-4 8 4-8 4zm2 4 6 3 6-3", "m-8-4 6 3 10-6"][n]}" stroke="${n === 1 ? "#fff" : "#2355d7"}" stroke-width="1.65" fill="none" stroke-linecap="round" stroke-linejoin="round"/>
 <text x="0" y="47" text-anchor="middle">${name}</text></g>`
    )
    .join("")
  return `<svg viewBox="0 0 332 ${direct ? 112 : 140}" class="process" role="img" aria-label="${stages.map((x) => x[1]).join("、")}">
 <g stroke="#6384d5" stroke-width="1.35" fill="none" stroke-linecap="round" stroke-linejoin="round">
 <path d="M90 44h42l-5-4m5 4-5 4M198 44h42l-5-4m5 4-5 4"/>
 ${direct ? "" : `<path d="M274 101v9q0 7-7 7h-94q-7 0-7-7v-9" stroke-dasharray="3 4"/><path d="m162 106 4-5 4 5"/>`}
 </g>${items}</svg>`
}
function goalLabel(g) {
  return g.name + (g.direction === "min" ? " ≤ " : " ≥ ")
}
function validGoal() {
  return validNumber(goalText)
}
function matchesGoal(t, ext) {
  return !t.goal || (t.goal.name === ext?.metric && t.goal.direction === ext?.direction)
}
function updateGoal(ext) {
  const g = draft.goal || (ext?.metric ? { name: ext.metric, direction: ext.direction } : null)
  const visible = draft.mode === "review" && draft.strategy !== "first" && !!g
  $("goal-box").hidden = !visible
  if (!visible) return
  const ok = matchesGoal(draft, ext)
  $("goal-label").textContent = goalLabel(g)
  $("goal").readOnly = !ok
  $("goal").setAttribute("aria-invalid", String(!!goalText.trim() && !validGoal()))
  $("clear-goal").hidden = !goalText
  $("goal-info").classList.toggle("red", !ok)
  $("goal-info").textContent = ok
    ? "选填。通过验收且达到目标时提前结束。"
    : "当前插件与目标不匹配。选择对应插件，或清除目标。"
}
function updateMode() {
  const direct = draft.mode === "direct"
  for (const b of document.querySelectorAll('[data-act="mode"]'))
    b.setAttribute("aria-pressed", String(b.dataset.id === draft.mode))
  const { engine, ext: plugin } = engineKey ? extensionFor(engineKey) : { engine: "" }
  const ext = metricOf(draft, plugin)
  $("engine-choice").hidden = engine !== "api"
  $("format").disabled = draft.execution?.kind === "ml"
  $("engine-choice").innerHTML = selector(draft)
  $("engine-missing").hidden = !!engineKey
  updateGoal(ext)
  const local = engine === "local"
  const optimize = draft.strategy === "optimize"
  $("model-setting").hidden = engine !== "api"
  syncModel()
  $("round-control").hidden = direct
  $("stop-rule").hidden = direct
  const adaptive = !direct && draft.strategy === "adaptive"
  $("adaptive-box").hidden = !adaptive
  $("delta-row").hidden = !adaptive || !(ext?.metric || draft.min_delta)
  $("delta-label").textContent = ext?.metric ? "最小改进值" : "最小改进值（无指标）"
  $("process").innerHTML = stageArt(direct, local, draft.execution)
  $("process-text").textContent = direct
    ? local
      ? "求解一次，按本机规则和插件验收。"
      : "生成一次，在本机检查格式和规则。"
    : optimize
      ? ext?.metric
        ? "按" + ext.metric + (ext.direction === "min" ? "从低到高" : "从高到低") + "择优，优先达标。"
        : "继续到指定轮数，优先保留较早达标的版本。"
      : local
        ? "逐轮求解和复算，全部达标就停止。"
        : "按验收标准逐项复核，未达标时修订。"
  if (engine === "manual")
    $("process-text").textContent = direct
      ? "提交一份成品，自动执行本机检查。"
      : "逐步复制请求、提交答复，可随时离开。"
  $("criteria-tip").textContent = local
    ? "未覆盖的标准需人工复核"
    : direct
      ? "随说明发送，每行一条"
      : "逐条复核，每行一条"
  document.querySelector('[data-act="mode"][data-id="direct"]').textContent = local ? "单次求解" : "直接生成"
  document.querySelector('[data-act="mode"][data-id="review"]').textContent = local ? "多轮求解" : "迭代复核"
  if (draft.execution && !local) {
    document.querySelector('[data-act="mode"][data-id="direct"]').textContent = "单轮执行"
    if (direct) $("process-text").textContent = "执行一轮并核对程序结果，跳过独立规划和模型复核。"
  }
  $("preview-label").textContent = local ? "预览输入" : "预览请求"
  updateCount()
}
function updateCount() {
  const invalid = invalidField(draft)
  const valid = isCount(draft.rounds)
  const metric = metricOf(draft, engineKey && extensionFor(engineKey).ext)?.metric
  $("less").disabled = valid && draft.rounds <= 1
  $("more").disabled = valid && draft.rounds >= maxRounds
  for (const key of ["rounds", "patience", "min_delta"])
    $(key).setAttribute("aria-invalid", String(invalid?.[0] === key))
  if (draft.strategy === "adaptive" && draft.mode === "review")
    $("process-text").textContent = policySummary(draft, metric)
  $("budget").textContent = invalid
    ? "检查轮数和停止设置"
    : !engineKey
      ? "请选择验收规则"
      : engineKey.startsWith("local:")
        ? "本机执行 · 0 次模型请求"
        : engineKey.startsWith("manual:")
          ? `最多 ${limit(draft)} 步交接`
          : `最多 ${limit(draft)} 次模型请求`
}
function showFiles() {
  if (!$("file-list")) return
  listRules(draft)
  $("file-list").innerHTML = draft.files
    .map(
      (f, i) =>
        `<span class="file-chip"><button type="button" data-act="read-file" data-id="${i}" title="${esc(f.name)}">${icon("sheet", 15)}<span class="truncate">${esc(f.name)}</span></button>${ib("remove-file", "移除 " + f.name, "close", i)}</span>`
    )
    .join("")
  $("material-info").textContent = draft.files.length
    ? `${draft.files.length} / 12 份 · ${fmt(draft.files.reduce((n, f) => n + letters(f.text), 0))} 字符`
    : "可拖入 MD、TXT、CSV、TSV 或 JSON"
}
function updateLength() {
  $("length").textContent = `${fmt(letters(draft.instructions))} / 30,000`
  const n =
    draft.required.length +
    draft.forbidden.length +
    draft.json_keys.length +
    draft.unordered_arrays.length +
    Number(!!draft.min_length || draft.max_length < 120000) +
    Number(!!schemaText.trim()) +
    Number(draft.format === "json")
  $("rule-count").textContent = n ? `另设 ${n} 条` : ""
}
export function showEditor() {
  $("content").innerHTML = `
 <div class="editor-bar">
  <div class="tools">${btn("new", "新建", "plus", "bare")}<span class="divider"></span>${btn("import", "导入任务", "import", "bare")}${btn("export", "导出任务包", "box", "bare")}</div>
  <div class="tools"><span id="save-state" role="status"></span>${source ? ib("save-copy", "另存为副本", "copy") : ""}<button class="btn" type="button" data-act="save" title="保存任务 (Ctrl + S)">${icon("save", 16)}<span id="save-label">保存任务</span></button></div>
 </div>
 <div class="desk">
 <section class="paper" aria-label="任务编辑器">
  <input id="title" aria-label="任务名称" type="text" autocomplete="off" maxlength="120" placeholder="未命名任务" value="${esc(draft.title)}">
  <section class="writing" id="writing">
   <div class="field-head"><label for="instructions">任务说明</label><div class="row">
   ${btn("pick-note", "引用经验", "bookmark", "bare small")}<span id="expand-button">${ib("expand", "展开编辑器", "expand")}</span></div></div>
   <div class="write-box">
   <textarea id="instructions" placeholder="描述你想完成的任务、需要遵守的限制，以及希望得到的结果…" spellcheck="false" aria-describedby="length"></textarea>
   <div id="file-list"></div>
   <div class="write-foot"><div class="row">${btn("attach", "添加材料", "file", "bare small")}<span id="material-info"></span></div><span id="length"></span></div>
   </div>
  </section>
  <div class="field-head criteria-line"><label for="criteria">验收标准</label><span id="criteria-tip"></span>${btn("new-rule", "从材料复算", "list", "bare small blue")}</div>
  <textarea id="criteria" class="field" rows="3" placeholder="写下合格条件（选填）"></textarea>
  <label class="check-line confirm-line"><input type="checkbox" id="confirm_unverified" ${draft.confirm_unverified ? "checked" : ""}>未由程序核实的条款须人工确认</label>
  <div id="data-rules" hidden></div>
  <div class="rules">
   <details id="match" ${draft.required.length || draft.forbidden.length || draft.json_keys.length || draft.unordered_arrays.length || schemaText || draft.min_length || draft.max_length < 120000 ? "open" : ""}>
    <summary>${icon("right", 15)}本机验收规则<span id="rule-count"></span></summary>
    <div class="rule-grid">
     <p class="hint">必含和禁用文本均按原文匹配，区分大小写。每条独占一行，最多 12 条。</p>
     <label>必含文本<textarea id="required" rows="2" class="field" placeholder="结果中必须出现的内容"></textarea></label>
     <label>禁用文本<textarea id="forbidden" rows="2" class="field" placeholder="结果中不能出现的内容"></textarea></label>
     <label>最少字符数<input id="min_length" type="number" min="0" max="120000" placeholder="0"></label>
     <label>最多字符数<input id="max_length" type="number" min="1" max="120000" placeholder="120,000"></label>
     <label class="span-full" id="keys-field" ${draft.format === "json" ? "" : "hidden"}>JSON 顶层必需字段<textarea id="json_keys" rows="2" class="field" placeholder="每行一个字段名，最多 24 个"></textarea></label>
     <label class="span-full" id="order-field" ${draft.format === "json" ? "" : "hidden"}>比较时忽略顺序的数组
     <span class="hint">选填。每行一个 JSON Pointer，最外层数组填 $。仅忽略排列，重复元素仍计数。原文保持不变。</span>
     <textarea id="unordered_arrays" rows="2" class="field" spellcheck="false" placeholder="每行一条路径，最多 24 条"></textarea></label>
     <label class="span-full" id="schema-field" ${draft.format === "json" ? "" : "hidden"}>JSON 结构约束<span class="hint">可选 · 支持类型、嵌套字段、枚举和范围</span>
     <textarea id="output_schema" rows="5" class="field" spellcheck="false" placeholder="粘贴 JSON Schema，支持的关键词见使用指南"></textarea></label>
    </div>
   </details>
   ${btn("evaluate", "检查已有结果", "list", "bare small")}
  </div>
 </section>
 <aside class="inspector" aria-label="运行设置">
  <div class="row between setting-head"><h2>运行设置</h2>${btn("show-roles", "角色与工具", "info", "bare small")}</div>
  ${extensionOptions(engineKey)}
  <p id="engine-missing" class="hint red" hidden>原插件不可用，请重新选择验收规则。</p>
  <div id="model-setting"><div id="link-model"></div></div>
  <div id="engine-choice"></div>
  <div class="mode">
    <div class="switch" role="group" aria-label="运行方式">${btn("mode", "直接生成", "", "", "direct")}${btn("mode", "迭代复核", "", "", "review")}</div>
    <div class="graph" id="process"></div>
    <p id="process-text"></p>
  </div>
  <div class="setting" id="round-control"><label class="setting-label" id="round-label" for="rounds">最大轮数</label>
   <div class="stepper" role="group" aria-labelledby="round-label">
    <button id="less" aria-label="减少轮数" type="button" data-act="less">${icon("minus", 15)}</button>
    <input id="rounds" type="text" inputmode="numeric" aria-describedby="budget" autocomplete="off" spellcheck="false">
    <button id="more" aria-label="增加轮数" type="button" data-act="more">${icon("plus", 15)}</button>
   </div>
  </div>
  <div class="setting" id="stop-rule"><label for="strategy" class="setting-label">停止条件</label>
   <select id="strategy">${opt("adaptive", "自主迭代", draft.strategy)}${opt("first", "达标即停", draft.strategy)}${opt("optimize", "持续寻优", draft.strategy)}</select>
  </div>
  <div id="adaptive-box" hidden>
    <div class="setting"><label for="patience" class="setting-label">连续无改进上限</label><div class="round-value"><input id="patience" type="text" inputmode="numeric" autocomplete="off" aria-describedby="process-text"><span>轮</span></div></div>
    <div id="delta-row" hidden><div class="setting"><label for="min_delta" id="delta-label" class="setting-label"></label><input id="min_delta" type="text" inputmode="decimal" autocomplete="off" placeholder="0" aria-describedby="delta-help"></div>
    <p class="hint" id="delta-help">按指标原单位累计，留空时任何提升都算进步。</p></div>
  </div>
  <div id="goal-box" hidden>
   <div class="row between"><label for="goal" id="goal-label"></label><button type="button" class="btn bare small" id="clear-goal" data-act="clear-goal">清除目标</button></div>
   <input id="goal" class="field" type="text" inputmode="decimal" maxlength="48" placeholder="输入目标值" aria-describedby="goal-info" autocomplete="off">
   <p class="hint" id="goal-info"></p>
  </div>
  <div class="setting"><label for="format" class="setting-label">输出格式</label>
   <select id="format">${Object.entries(formats)
     .map(([v, t]) => opt(v, t, draft.format))
     .join("")}</select>
  </div>
  <div class="launch">
   <div class="row between"><span id="budget"></span><button class="btn bare small" type="button" data-act="preview">${icon("view")}<span id="preview-label">预览请求</span></button></div>
   <button class="btn primary run" id="execute-task" data-act="run" type="button">${icon("play", 15)}运行任务<kbd>Ctrl ↵</kbd></button>
  </div>
 </aside>
 </div>`
  $("rounds").value = draft.rounds
  $("patience").value = draft.patience
  $("min_delta").value = draft.min_delta || ""
  $("output_schema").value = schemaText
  $("goal").value = goalText
  $("unordered_arrays").value = draft.unordered_arrays.map((x) => x || "$").join("\n")
  $("instructions").value = draft.instructions
  $("criteria").value = draft.criteria.join("\n")
  for (const key of ["required", "forbidden", "json_keys"]) $(key).value = draft[key].join("\n")
  $("min_length").value = draft.min_length || ""
  $("max_length").value = draft.max_length === 120000 ? "" : draft.max_length
  showFiles()
  updateMode()
  updateLength()
  setDirty(dirty)
}
export function editorInput(e) {
  const el = e.target
  if (!onEditor() || !el.closest(".desk")) return
  if (["title", "instructions"].includes(el.id)) draft[el.id] = el.value
  else if (["rounds", "patience", "min_delta"].includes(el.id)) {
    draft[el.id] = el.id === "min_delta" ? readDelta(el.value) : readCount(el.value)
    updateCount()
  } else if (["criteria", "required", "forbidden", "json_keys"].includes(el.id)) {
    draft[el.id] = lines(el.value)
    if (el.id === "criteria") listRules(draft)
  } else if (["min_length", "max_length"].includes(el.id))
    draft[el.id] = el.value ? Number(el.value) : el.id === "min_length" ? 0 : 120000
  else if (el.id === "unordered_arrays")
    draft.unordered_arrays = el.value
      .split(/\r?\n/)
      .filter((x) => x.trim().length)
      .map((x) => (x.trim() === "$" ? "" : x))
  else if (el.id === "goal") {
    const ext = metricOf(draft, engineKey ? extensionFor(engineKey).ext : null)
    if (!ext?.metric || !matchesGoal(draft, ext)) return
    goalText = el.value
    draft.goal = goalText.trim()
      ? { name: ext.metric, direction: ext.direction, value: validGoal() ? Number(goalText) : null }
      : null
    updateGoal(ext)
  } else if (el.id === "confirm_unverified") draft.confirm_unverified = el.checked
  else if (el.id === "extension") {
    engineKey = el.value
    updateMode()
    return
  } else if (el.id === "strategy") {
    if (el.value !== "adaptive" && (draft.min_delta || !isCount(draft.patience))) {
      el.value = draft.strategy
      toast("请先清空最小改进值并检查连续无改进上限。", true)
      return
    }
    if (el.value === "first" && goalText.trim()) {
      el.value = draft.strategy
      toast("请先清除目标值，再切换停止条件。", true)
      return
    }
    draft.strategy = el.value
    updateMode()
  } else if (el.id === "output_schema") schemaText = el.value
  else if (el.id === "format") {
    if (
      el.value !== "json" &&
      (schemaText.trim() ||
        draft.json_keys.length ||
        draft.data_rules.length ||
        draft.unordered_arrays.length)
    ) {
      el.value = draft.format
      $("match").open = true
      toast("请先移除 JSON 字段、数组规则、结构约束和复算规则，再切换输出格式。", true)
      return
    }
    $("schema-field").hidden = el.value !== "json"
    if (el.value !== "json") draft.output_schema = {}
    draft.format = el.value
    $("keys-field").hidden = el.value !== "json"
    $("order-field").hidden = el.value !== "json"
    draft.json_keys = el.value === "json" ? lines($("json_keys").value) : []
  } else return
  updateLength()
  setDirty()
}
export function leaveFocus() {
  if (!$("writing")?.classList.contains("focus")) return false
  focusEditor()
  return true
}
function focusEditor() {
  const on = $("writing").classList.toggle("focus")
  document.body.classList.toggle("focus-mode", on)
  $("expand-button").innerHTML = on
    ? ib("expand", "收起编辑器", "collapse")
    : ib("expand", "展开编辑器", "expand")
  document
    .querySelectorAll("#mast,.editor-bar,.paper > :not(.writing),.inspector")
    .forEach((el) => (el.inert = on))
  $("instructions").focus()
}
export function addMaterial(items) {
  const list = [...draft.files, ...items]
  if (list.length > 12) throw Error("一个任务最多添加 12 份材料。")
  if (new Set(list.map((f) => f.name.normalize().toLowerCase())).size !== list.length)
    throw Error("文件名重复，请先重命名。")
  if (list.reduce((n, f) => n + letters(f.text), letters(draft.instructions)) > 90000)
    throw Error("任务说明和材料合计最多 90,000 个字符。")
  draft.files = list
  showFiles()
  setDirty()
}
export async function attach(files) {
  if (!files.length) return
  const before = draft
  if (files.length + draft.files.length > 12 || files.some((f) => f.size > 1500000))
    throw Error("最多 12 份材料，单个文件不能超过 1.5 MB。")
  const added = []
  for (const f of files) {
    if (!/\.(md|txt|json|csv|tsv)$/i.test(f.name) || letters(f.name) > 100 || f.name.startsWith("."))
      throw Error("请添加 MD、TXT、JSON、CSV 或 TSV 文本材料，文件名最长 100 字。")
    let text
    try {
      text = new TextDecoder("utf-8", { fatal: true }).decode(await f.arrayBuffer())
    } catch {
      throw Error("请将材料另存为 UTF-8 文本。")
    }
    if (!text.trim() || text.includes("\0")) throw Error("材料不能为空或包含二进制数据。")
    added.push({ name: f.name.normalize(), text })
  }
  if (before !== draft) throw Error("任务已切换，请重新添加材料。")
  addMaterial(added)
}
export async function importFile(file) {
  if (!file) return
  if (file.size > 1500000) throw Error("任务包不能超过 1.5 MB。")
  const task = await api("import?filename=" + encodeURIComponent(file.name), "POST", file)
  // Plain text has no saved budget. Load it into a new editor draft while
  // preserving the historical import_task defaults for existing SDK clients.
  if (/\.(txt|md)$/i.test(file.name)) {
    const defaults = empty()
    task.rounds = defaults.rounds
    task.strategy = defaults.strategy
  }
  replace(task)
}
async function save(copy = false) {
  validate(draft)
  const prev = copy ? null : source
  const capture = serial,
    active = draft
  const doc = await api(
    "library/tasks" + (prev ? "/" + prev.id + "?revision=" + prev.revision : ""),
    prev ? "PUT" : "POST",
    draft
  )
  if (active === draft) {
    source = doc
    if (capture === serial) {
      draft.title = doc.data.title
      if ($("title")) $("title").value = draft.title
      setDirty(false)
    }
    if (onEditor() && !document.querySelector('[data-act="save-copy"]'))
      $("save-state").insertAdjacentHTML("afterend", ib("save-copy", "另存为副本", "copy"))
  }
  toast(copy ? "已另存为副本" : "已保存到任务库")
}
function exportDialog() {
  validate(draft)
  modal(
    "导出任务包",
    `<p>下载 <strong>${esc(nameFor(draft))}.zip</strong>，包含任务说明、验收标准和运行设置。模型地址、密钥、插件与运行记录不会随包导出。</p>${draft.files.length ? `<label class="check-line"><input type="checkbox" id="include">同时导出 ${draft.files.length} 份材料（包括已引用的经验）</label>` : ""}${draft.data_rules.length ? '<p class="hint">复算规则包含材料名、列名和筛选值。不带材料时，接收方需补齐同名文件后才能运行。</p>' : ""}<p class="hint">分享前请检查说明和材料中的私人信息。</p>`,
    btn("close", "取消") + btn("download-package", "下载 ZIP", "import", "primary")
  )
}
async function downloadPackage() {
  const zip = await api("export?materials=" + !!$("include")?.checked, "POST", draft, {}, true)
  download(zip, nameFor(draft) + ".zip")
  close()
}
let sending = null
export async function confirmRun({ onlyPreview = false, run = null } = {}) {
  const epoch = state.routeEpoch,
    token = modalToken(),
    saved = serial,
    sourceKey = engineKey
  const stillCurrent = () => {
    if (epoch !== state.routeEpoch || token !== modalToken()) return false
    if (!run && (saved !== serial || sourceKey !== engineKey)) {
      toast("内容刚刚变化，请核对后再预览或运行。", true)
      return false
    }
    return true
  }
  // A second tab may have finished configuring the workspace since this view loaded.
  let settings
  if (!run && !onlyPreview && needsConnection() && !invalidField(draft)) {
    settings = await api("settings")
    if (!stillCurrent()) return
    if (!settings.ready) return showConfig(settings)
    state.settings = settings
    window.dispatchEvent(new Event("connection-change"))
  }
  validate(run?.task || draft)
  const task = structuredClone(run?.task || draft)
  const invalid = task.data_rules?.find((r) => ruleIssue(task, r))
  if (invalid) throw Error(ruleIssue(task, invalid) + " · " + invalid.source)
  const key = run ? (run.engine || "api") + ":" + (run.extension?.id || "") : engineKey
  const { engine, ext } = extensionFor(key)
  const local = engine === "local"
  const resume = Boolean(run)
  if (task.execution && engine !== "api") throw Error("高级任务需要模型 API。")
  if (task.execution?.kind === "ml" && ext) throw Error("机器学习任务使用内置评分，请取消其他插件。")
  if (!onlyPreview && !matchesGoal(task, metricOf(task, ext)))
    throw Error("目标值需要匹配的指标插件，请重新选择验收插件或清除目标。")
  if (!onlyPreview && task.min_delta && !metricOf(task, ext)?.metric)
    throw Error("请为最小改进值选择带指标的插件，或清空该值。")
  const extInfo =
    (task.mode === "review" && task.strategy === "adaptive"
      ? `<p class="hint">自主迭代 · 最多 ${task.rounds} 轮。${esc(policySummary(task, metricOf(task, ext)?.metric))}${engine === "manual" ? "最多 " + limit(task) + " 次交接。" : ""}</p>`
      : "") +
    (task.goal
      ? `<p class="hint">通过验收且 ${esc(goalLabel(task.goal))}${esc(task.goal.value)} 时，提前结束寻优。</p>`
      : "") +
    (task.unordered_arrays?.length
      ? `<p class="hint">比较版本时忽略 ${task.unordered_arrays.length} 处数组的排列顺序，原始内容仍会保留。</p>`
      : "") +
    (task.confirm_unverified || (engine === "api" && task.mode === "direct" && task.criteria?.length)
      ? '<p class="hint">没有程序依据的验收标准需要你在运行页逐条确认。</p>'
      : "") +
    (task.data_rules?.length
      ? `<p class="hint">将按原始材料复算 ${task.data_rules.length} 条标准。${engine === "api" && task.mode !== "direct" ? "复算依据与结果会随复核和修订请求发送。" : ""}</p>`
      : "") +
    (ext
      ? `<div class="target">${toolInfo(ext)}<p>本机插件可读取本次任务和结果。${engine === "api" ? "规则、复算依据和分数可能随候选发送给服务商。" : ""}${task.format === "json" ? "验收失败时可按插件建议尝试一次字段修复，再独立复查。" : ""}</p></div>`
      : "")
  if (local) {
    if (task.data_rules?.length) await api("preview", "POST", task)
    if (!stillCurrent()) return
    const times = task.mode === "direct" ? 1 : task.rounds
    sending = onlyPreview ? null : { task, id: run?.id, engine, ext }
    modal(
      onlyPreview ? "预览输入" : resume ? "从断点继续" : "确认本机运行",
      `<h3>${esc(nameFor(task))}</h3>${extInfo}
     <p>${resume ? "保留已完成的阶段。" : ""}最多 ${times} 轮，${times > 1 && task.strategy === "first" ? "达标即停，" : ""}模型请求为 0 次。未由程序核验的标准将标记为待检查。</p>
     <details class="request" ${onlyPreview ? "open" : ""}><summary>${icon("right", 15)}查看任务与材料</summary><pre>${esc(JSON.stringify(task, null, 2))}</pre></details>`,
      btn("close", onlyPreview ? "返回编辑器" : "取消") +
        (onlyPreview ? "" : btn("send", resume ? "确认继续" : "开始求解", "play", "primary")),
      true
    )
    return
  }
  if (engine === "manual") {
    const p = await api("preview", "POST", task)
    if (!stillCurrent()) return
    sending = onlyPreview ? null : { task, id: run?.id, engine, ext }
    modal(
      onlyPreview ? "预览请求" : resume ? "从断点继续" : "逐步交接",
      `<h3>${esc(nameFor(task))}</h3><p>${task.mode === "direct" ? "提交成品后在本机检查。未核实的文字标准需人工确认。" : "工作台依次准备规划、生成和复核请求。复制给你选用的工具，再贴回答复。每次提交后都会保存进度。"}工作台不会向模型发出请求。</p>
      <p class="hint">请求包含任务说明和材料。向外部工具转交前，请确认内容可以分享。</p>${extInfo}
      <details class="request" ${onlyPreview ? "open" : ""}><summary>${icon("right", 15)}${resume ? "原任务首条请求" : "查看首条请求"}</summary><pre>${esc(p.system)}\n\n${esc(p.content)}</pre></details>`,
      btn("close", onlyPreview ? "返回编辑器" : "取消") +
        (onlyPreview ? "" : btn("send", resume ? "确认继续" : "开始交接", "arrow", "primary")),
      true
    )
    return
  }
  const [p, s] = await Promise.all([
    run && task.execution ? api("runs/" + run.id + "/preview") : api("preview", "POST", task),
    settings || api("settings"),
  ])
  if (!stillCurrent()) return
  state.settings = s
  if (!run && !onlyPreview && !s.ready) return showConfig(s)
  window.dispatchEvent(new Event("connection-change"))
  const roles = { write: s.model, plan: s.planner_model || s.model, review: s.reviewer_model || s.model }
  const matches =
    !run ||
    (Object.entries(run.models).every(([key, value]) => roles[key] === value) &&
      s.endpoint === run.endpoint &&
      s.model === run.model &&
      s.protocol === run.protocol)
  const ok = s.ready && matches
  const revision = run?.revisions?.at(-1)
  const cap = revision
    ? Math.min(
        p.max_calls,
        1 + (1 + perRound(task.execution)) * revision.round + Number(!!task.execution?.skill)
      )
    : p.max_calls
  const remaining = resume
    ? (p.remaining_calls ??
      Math.max(
        0,
        cap -
          Number(!!run.has_pending_output || !!run.has_pending_response) -
          Number(!!run.plan) -
          run.versions.reduce((n, v) => n + 1 + Number(!!v.review), 0)
      ))
    : p.max_calls
  const cost = resume
    ? `继续后最多新增 ${remaining} 次请求。已保存的答复会复用，未收到答复的请求可能重复计费。${revision ? "本轮会继续使用你明确填写的修改要求。" : ""}`
    : `最多发起 ${p.max_calls} 次请求。${task.execution?.kind === "ml" ? "将发送任务说明、字段、划分信息和后续执行反馈，训练表不会作为附件发送" : "任务说明和材料会发送给服务商"}${task.mode === "review" ? "，后续还会发送计划、候选结果和复核意见" : ""}，可能产生费用。`
  sending =
    !onlyPreview && ok ? { task, id: run?.id, settings: s, engine, ext, approval: p.scope?.digest } : null
  const preview = `<div class="meta"><strong>${esc(nameFor(task))}</strong><span>${task.files.length} 份材料 · ${formats[task.format]}</span></div>
 ${
   !onlyPreview
     ? `<div class="target"><b>${esc(s.ready ? s.model : "尚未配置模型")}</b>
 ${s.ready && task.mode !== "direct" && (s.planner_model || s.reviewer_model) ? `<div class="role-labels">规划　${esc(roles.plan)}<br>生成　${esc(roles.write)}<br>复核　${esc(roles.review)}</div>` : ""}
 <code>${esc(s.ready ? s.endpoint : "请先填写自己的模型地址、模型 ID 和密钥。")}</code></div>
 ${matches ? "" : `<p class="warning">请先恢复原配置再继续运行。原接口为 ${esc(run.endpoint)}，生成模型为 ${esc(run.model)}。${run.models.plan ? `规划模型为 ${esc(run.models.plan)}，复核模型为 ${esc(run.models.review)}。` : ""}</p>`}
 <p class="hint">${cost}</p>`
     : `<p class="hint">这是本机生成的首条请求预览。${task.mode === "review" ? "后续请求还会带上计划、候选结果和复核意见。" : ""}当前没有向模型发送任何内容。</p>`
 }
 ${permission(task, p)}
 ${extInfo}
 <details class="request" ${onlyPreview ? "open" : ""}><summary>${icon("right", 15)}${resume ? "原任务首条请求" : "查看首条请求"} · ${p.first === "plan" ? "规划" : "生成"}</summary><pre>${esc(p.system)}\n\n${esc(p.content)}</pre></details>`
  modal(
    onlyPreview ? "预览请求" : resume ? "从断点继续" : "确认运行",
    preview,
    onlyPreview
      ? btn("close", "返回编辑器")
      : btn("close", "取消") +
          (ok
            ? btn("send", resume ? "确认继续" : "确认发送", "play", "primary")
            : btn("config", "配置 API", "plug", "primary")),
    true
  )
}
export function runHeaders(engine, ext, s) {
  return {
    "X-Engine": engine,
    "X-Extension": ext?.id || "",
    ...(engine !== "api"
      ? {}
      : {
          "X-Model": s.model,
          "X-Endpoint": s.endpoint,
          "X-Plan-Model": s.planner_model || "",
          "X-Review-Model": s.reviewer_model || "",
        }),
  }
}
async function send() {
  if (!sending) return
  const token = modalToken(),
    epoch = state.routeEpoch
  const payload = sending
  const { task, id, settings: s, engine, ext } = payload
  if (engine === "api" && !s?.ready) throw Error("请先配置模型 API。")
  const headers = runHeaders(engine, ext, s)
  if (payload.approval) headers["X-Execution-Approval"] = payload.approval
  if (!id) {
    payload.requestId ||= Array.from(crypto.getRandomValues(new Uint8Array(16)), (x) =>
      x.toString(16).padStart(2, "0")
    ).join("")
    headers["Idempotency-Key"] = payload.requestId
  }
  sending = null
  try {
    const r = await api(id ? "runs/" + id + "/resume" : "runs", "POST", id ? null : task, headers)
    if (epoch !== state.routeEpoch || !isCurrentModal(token)) {
      toast("已提交，可在运行记录中查看进度。")
      return
    }
    close()
    if (location.hash === "#runs/" + r.id) window.dispatchEvent(new Event("hashchange"))
    else location.hash = "runs/" + r.id
  } catch (e) {
    if (epoch !== state.routeEpoch || !isCurrentModal(token)) {
      toast("未能确认提交状态，请先查看运行记录。", true)
      return
    }
    sending = payload
    throw e
  }
}
async function evaluate() {
  validate(draft)
  const { ext } = extensionFor(engineKey)
  if (!matchesGoal(draft, metricOf(draft, ext))) throw Error("请为目标选择匹配的指标插件，或清除目标。")
  const token = modalToken(),
    epoch = state.routeEpoch,
    snapshot = serial,
    beforeKey = engineKey
  await api("preview", "POST", draft)
  if (token !== modalToken() || epoch !== state.routeEpoch || snapshot !== serial || beforeKey !== engineKey)
    return
  modal(
    "检查已有结果",
    `<p class="hint trial-hint">粘贴已有结果，或打开本机文本文件。模型请求为 0 次。检查与修正预览都不会改写文件或新增运行记录。${ext ? "将调用已启用的插件「" + esc(ext.title) + "」，不自动修复。" : ""}</p>
 <div class="field-head"><label for="candidate">待验收结果</label>${btn("candidate-file", "打开文件", "folder", "bare small")}</div>
 <input id="result-file" type="file" accept=".md,.txt,.json,.csv,.tsv" hidden>
 <textarea id="candidate" rows="7" placeholder="粘贴要检查的文本…"></textarea>
 <div id="evaluation" role="status"></div>`,
    btn("close", "返回") + btn("check-output", "开始检查", "list", "primary"),
    true
  )
  const area = $("candidate")
  area.addEventListener("input", () => {
    $("evaluation").replaceChildren()
  })
  $("result-file").addEventListener("change", async (e) => {
    const f = e.target.files[0]
    e.target.value = ""
    if (!f) return
    if (f.size > 1500000) {
      toast("文件不得超过 1.5 MB。", true)
      return
    }
    try {
      area.value = new TextDecoder("utf-8", { fatal: true }).decode(await f.arrayBuffer())
      if (area.isConnected) area.dispatchEvent(new Event("input"))
    } catch {
      if (area.isConnected) toast("请选择 UTF-8 文本文件。", true)
    }
  })
  area.focus()
}
async function checkOutput() {
  const area = $("candidate"),
    output = area.value
  const { ext } = extensionFor(engineKey)
  const result = await api("evaluate", "POST", { task: draft, output }, { "X-Extension": ext?.id || "" })
  if (!area.isConnected || output !== area.value) return
  showTrial(area, output, result, ext)
}

function showTrial(area, output, result, ext, undo = null) {
  const panel = $("evaluation")
  const count = result.checks.filter((c) => c.ok).length
  const unknown = result.unchecked || []
  const missing = unknown.length
    ? `<section class="trial-missing"><strong>待人工检查 · ${unknown.length} 条</strong><ul>${unknown.map((c) => `<li>${esc(c)}</li>`).join("")}</ul></section>`
    : ""
  const changed = result.checks.filter((c) => c.source === "material" && !c.ok)
  const fix = changed.length && changed.every((c) => c.replaceable)
  const intro = fix
    ? `<div class="trial-action"><button type="button" id="preview-correction" class="btn small blue">预览字段修正</button>
  <span>${ext ? "将再次运行本机插件验收。" : ""}只对照材料修正已有字段，其他内容原样保留。</span></div>`
    : changed.length
      ? '<p class="hint">请先修正 JSON 格式、缺失字段或非单值字段，再检查。</p>'
      : ""
  const actions = undo
    ? `<div class="trial-action"><span>已更新当前内容，未写入文件。</span><button type="button" id="download-trial" class="btn small blue">下载修正版</button><button type="button" id="undo-correction" class="btn small">撤销修正</button></div>`
    : ""
  panel.innerHTML = `<h3>${result.passed ? "本机规则已通过" : "有未满足的规则"} · ${count} / ${result.checks.length}</h3>${actions}${materialEvidence(result.checks)}${intro}
    <div id="correction-preview"></div>
    <ul>${result.checks.map((c) => `<li class="check-item ${c.ok ? "good" : "bad"}">${icon(c.ok ? "check" : "close", 16)}<span>${esc(c.name)}${c.detail && c.source !== "material" ? `<br>${esc(c.detail)}` : ""}</span><span class="sr-only">${c.ok ? "通过" : "未通过"}</span></li>`).join("")}</ul>${result.metric ? `<h3>${esc(metricName(result.metric))}　${esc(result.metric.value)}</h3>` : ""}${result.evidence ? `<pre>${esc(result.evidence)}</pre>` : ""}${missing}`
  const scrollTo = (node) => {
    const box = panel.closest(".dialog-main")
    box.scrollTop += node.getBoundingClientRect().top - box.getBoundingClientRect().top - 18
  }
  scrollTo(panel)
  if (undo) {
    $("undo-correction").onclick = () => {
      area.value = undo.output
      showTrial(area, undo.output, undo.result, ext)
    }
    $("download-trial").onclick = () =>
      download(new Blob([area.value], { type: "application/json" }), nameFor(draft) + "-修正版.json")
  }
  if (!fix) return
  const preview = $("preview-correction")
  preview.onclick = async () => {
    preview.disabled = true
    try {
      const data = await api(
        "data/correction",
        "POST",
        { task: draft, output },
        { "X-Extension": ext?.id || "" }
      )
      if (!preview.isConnected || area.value !== output) return
      const block = $("correction-preview")
      preview.closest(".trial-action").remove()
      block.innerHTML = `<h3>修正预览 · ${data.paths.length} 个字段</h3>
        <p class="hint">${data.report.passed ? "本机规则已通过。" : "仍有其他规则未通过。"}${data.report.unchecked.length ? "还有 " + data.report.unchecked.length + " 条需人工检查。" : ""}确认后只替换上方文本。</p>
        <pre tabindex="0">${esc(data.output)}</pre>
        <div class="row wrap"><button type="button" id="apply-correction" class="btn small primary">应用修正</button><button type="button" id="cancel-correction" class="btn small">保留原文</button></div><h3 class="original-checks">原文检查明细</h3>`
      scrollTo(block)
      $("cancel-correction").onclick = () => showTrial(area, output, result, ext)
      $("apply-correction").onclick = () => {
        if (!block.isConnected || area.value !== output) return
        area.value = data.output
        showTrial(area, data.output, data.report, ext, { output, result })
      }
    } catch (err) {
      if (preview.isConnected) {
        preview.disabled = false
        toast(err.message, true)
      }
    }
  }
}
function commitRule(rule, index, rename = false) {
  const previous = draft.data_rules[index]
  if (rename && previous)
    draft.criteria = draft.criteria.map((c) => (c === previous.criterion ? rule.criterion : c))
  if (!draft.criteria.includes(rule.criterion)) draft.criteria.push(rule.criterion)
  $("criteria").value = draft.criteria.join("\n")
  if (previous) draft.data_rules[index] = rule
  else draft.data_rules.push(rule)
  if (draft.format !== "json") {
    $("format").value = "json"
    editorInput({ target: $("format") })
  }
  listRules(draft)
  setDirty()
  toast("已绑定复算规则，生成后会自动核对。")
}
function applyCapabilities(execution) {
  const next = { ...draft, execution }
  if (!matchesGoal(next, metricOf(next, engineKey ? extensionFor(engineKey).ext : null))) {
    throw Error("当前目标与新方式不兼容。请先清除原目标。")
  }
  if (draft.min_delta && !metricOf(next, engineKey ? extensionFor(engineKey).ext : null)?.metric)
    throw Error("请先清除最小改进值。")
  if (execution?.kind === "ml") {
    draft.format = "json"
    engineKey = "api:"
  }
  draft.execution = execution
  setDirty()
  showEditor()
}
export const editorActions = {
  execution: () => setup(draft, applyCapabilities),
  "apply-execution": applyExecution,
  "check-runtime": testRuntime,
  "new-rule": () => editRule(draft, -1, commitRule, attach),
  "edit-rule": (id) => editRule(draft, Number(id), commitRule, attach),
  "remove-rule": (id) => {
    draft.data_rules.splice(Number(id), 1)
    listRules(draft)
    setDirty()
    toast("已移除复算规则，保留文字标准。")
  },
  "show-roles": showRoles,
  evaluate,
  "candidate-file": () => $("result-file").click(),
  "check-output": checkOutput,
  new: () => replace(),
  replace: () => {
    const fn = pending
    pending = null
    fn?.()
  },
  import: () => $("package-file").click(),
  save: () => save(),
  "save-copy": () => save(true),
  export: exportDialog,
  "download-package": downloadPackage,
  attach: () => $("sources").click(),
  "read-file": (id) => {
    const f = draft.files[id]
    modal(f.name, `<pre>${esc(f.text)}</pre>`, btn("close", "关闭"), true)
  },
  "remove-file": (id) => {
    draft.files.splice(Number(id), 1)
    showFiles()
    setDirty()
  },
  "clear-goal": () => {
    draft.goal = null
    goalText = ""
    $("goal").value = ""
    updateMode()
    setDirty()
    if (!$("goal-box").hidden) $("goal").focus()
    else $("strategy").focus()
  },
  mode: (id) => {
    if (id === "direct" && (draft.min_delta || invalidField(draft))) {
      toast("请先清空最小改进值并检查迭代设置。", true)
      return
    }
    if (id === "direct" && goalText.trim()) {
      toast("请先清除目标值，再切换运行方式。", true)
      return
    }
    if (id !== draft.mode) {
      draft.mode = id
      updateMode()
      setDirty()
    }
  },
  less: () => {
    draft.rounds = isCount(draft.rounds) ? Math.max(1, draft.rounds - 1) : 1
    $("rounds").value = draft.rounds
    updateCount()
    setDirty()
  },
  more: () => {
    draft.rounds = isCount(draft.rounds) ? Math.min(maxRounds, draft.rounds + 1) : 1
    $("rounds").value = draft.rounds
    updateCount()
    setDirty()
  },
  expand: focusEditor,
  preview: () => confirmRun({ onlyPreview: true }),
  run: () => confirmRun(),
  send,
}
