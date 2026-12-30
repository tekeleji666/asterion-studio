import { $, api, btn, close, esc, icon, modal, opt } from "./ui.js"

const names = { plain: "文本生成", tools: "工具协作", python: "Python 流水线", ml: "机器学习" }
const descriptions = {
  plain: "模型按要求生成成品，工作台负责验收。此方式不开放文件操作、程序执行和外部工具。",
  tools: "模型根据任务调用工具，在本轮工作目录读写文件、委派子任务并汇总结果。模型接口需要支持函数调用。",
  python: "模型按顺序编写并执行每个阶段的 Python 脚本。只修复失败阶段，下一轮可以继承或局部修改历史代码。",
  ml: "工作台划分训练集与验证集。模型编写特征、训练与集成代码，工作台用保留的验证标签独立计算指标。",
}
export const perRound = (e) => {
  if (!e) return 1
  const stages = e.kind === "ml" ? 3 : e.kind === "python" ? e.stages?.length || 1 : 0
  return (stages * (1 + (e.repairs ?? 2)) || 1) + (e.extra_requests ?? 6)
}
export const budget = (t) => {
  const n = perRound(t.execution)
  return (t.mode === "direct" ? n : 1 + (1 + n) * t.rounds) + Number(!!t.execution?.skill)
}
export const metricOf = (t, ext) => {
  const e = t.execution
  if (e?.kind !== "ml") return ext
  return { metric: e.metric, direction: ["mae", "rmse"].includes(e.metric) ? "min" : "max" }
}

export function selector(t) {
  const e = t.execution
  return `<button type="button" class="kind-selector" data-act="execution" id="execution-kind">
   <span>执行方式</span><strong>${esc(names[e?.kind || "plain"])} ${icon("right", 15)}</strong>
  </button>`
}
const boxes = (key, label, on = false) =>
  `<label class="permission"><input id="x-${key}" type="checkbox" ${on ? "checked" : ""}><span>${esc(label)}</span></label>`
const amount = (key, label, value, low, high) =>
  `<label>${label}<input type="number" id="x-${key}" value="${esc(value)}" min="${low}" max="${high}" step="1" required></label>`
function value(key) {
  return $("x-" + key).value.trim()
}
function number(key) {
  const el = $("x-" + key)
  if (!el.checkValidity()) {
    el.focus()
    throw Error("请输入 " + el.min + " 到 " + el.max + " 之间的整数。")
  }
  return Number(el.value)
}

let editor = null
export function setup(task, apply) {
  const e = task.execution || {},
    sources = task.files.filter((f) => /\.(csv|tsv)$/i.test(f.name))
  let kind = e.kind || "plain"
  const opts = Object.entries(names)
    .map(
      ([id, label]) =>
        `<button type="button" data-kind="${id}" aria-pressed="${id === kind}">${label}</button>`
    )
    .join("")
  modal(
    "执行方式",
    `<div class="execution-form" id="execution-form">
  <div class="kind-options" role="group" aria-label="选择执行方式">${opts}</div>
  <p id="kind-description"></p>
  <div id="x-options">
    <label id="stage-names">执行阶段 <span class="soft">按顺序填写，用逗号分隔</span>
     <input id="x-stages" spellcheck="false" placeholder="输入阶段名" value="${esc(e.kind === "python" ? e.stages?.join(", ") || "main" : "prepare, process, deliver")}">
     <span class="smallprint">阶段名用小写英文字母开头。阶段间可通过文本文件传递结果，最后一段的标准输出为成品。</span>
    </label>
    <label id="required-files">交付文件 <span class="soft">选填，用逗号分隔</span>
        <input id="x-deliverables" spellcheck="false" placeholder="输入要验收的文件名" value="${esc(e.deliverables?.join(", ") || "")}">
        <span class="smallprint">逐个核对工作目录中的非空文本文件，最多 12 个。最终答复单独验收。</span>
    </label>
    <section id="ml-fields">
     <div class="exec-grid">
     <label>训练表格<select id="x-dataset">${sources.length ? sources.map((f) => opt(f.name, f.name, e.dataset)).join("") : opt("", "请先添加 CSV 或 TSV", "")}</select></label>
     <label>目标列<select id="x-target"></select></label>
     <label>验证指标<select id="x-metric">${Object.entries({
       accuracy: "准确率",
       auc: "ROC AUC",
       rmse: "RMSE",
       mae: "MAE",
     })
       .map(([id, label]) => opt(id, label, e.metric))
       .join("")}</select></label>
     </div>
     <p class="smallprint" id="data-status"></p>
     <p class="smallprint">二分类按目标值的文本顺序取第二类为正类，回归使用数值目标。保留约 20% 的行验证，结果以 JSON 交付。训练表以外的附件不进入此流程。</p>
    </section>
    <div class="exec-grid" id="engine-fields">
    ${amount("repairs", "每阶段修复次数", e.repairs ?? 2, 0, 6)}
    ${amount("seconds", "运行超时（秒）", e.seconds ?? 15, 1, 60)}
    ${amount("extra", "每轮额外请求上限", e.extra_requests ?? 6, 0, 100)}
    </div>
    <p class="smallprint" id="tool-hint"></p>
    <div class="exec-flags">
     ${boxes("python", "允许在隔离环境运行 Python", e.python)}
     ${boxes("shell", "允许隔离 Shell 命令", e.shell)}
    </div>
    <div id="sandbox-check" class="sandbox-check">${btn("check-runtime", "检查隔离环境", "retry", "small")}<span id="runtime-status" role="status">需要 Linux 或 WSL2。使用 Python 标准库，无网络。</span></div>
    <details class="exec-section" ${e.recall || e.skill ? "open" : ""}><summary>${icon("right", 14)}子任务与经验库</summary>
      <div class="exec-grid pair">
       ${amount("children", "每轮子任务上限", e.children ?? 2, 0, 12)}
       ${amount("memory", "工具对话保留字符数", e.memory_chars ?? 12000, 2000, 60000)}
      </div>
      <p class="smallprint">每个子任务另用 1 次同一生成模型的请求，只收到分配的目标和背景。工具对话超限时压缩早期记录。</p>
      ${boxes("recall", "自动检索并发送相关经验，确认前可查看内容", e.recall)}
      <label>自动提炼技能 <span class="soft">选填</span>
        <input id="x-skill" value="${esc(e.skill || "")}" maxlength="80" placeholder="留空关闭，输入技能名后启用">
        <span class="smallprint">验收通过后额外请求 1 次。自动生成的同名技能保留版本，手动编辑的经验不会被覆盖。</span>
      </label>
    </details>
    <details class="exec-section" ${e.mcp?.length ? "open" : ""}><summary>${icon("right", 14)}MCP 外部工具</summary>
     <div id="x-mcp">正在读取工作区配置…</div>
     <p class="smallprint">只选择你信任的服务。外部工具在代码隔离环境之外运行，会收到工具参数，返回内容可能发送给模型。</p>
    </details>
    <p class="exec-budget" id="x-budget"></p>
  </div>
 </div>`,
    btn("close", "取消") + btn("apply-execution", "应用设置", "check", "primary"),
    true
  )
  const root = $("execution-form")
  editor = { root, apply, read: readForm }
  const alive = () => root.isConnected
  let active = 0
  const extraByKind = { tools: "6", python: "0", ml: "0" }
  if (e.kind) extraByKind[e.kind] = String(e.extra_requests ?? 6)
  const targets = new Map(e.dataset ? [[e.dataset, e.target]] : [])
  $("x-target").addEventListener("change", () => targets.set(value("dataset"), value("target")))
  async function columns() {
    const seq = ++active
    const file = sources.find((file) => file.name === value("dataset"))
    $("x-target").innerHTML = ""
    $("data-status").textContent = ""
    if (!file) return
    try {
      const result = await api("data/columns", "POST", file)
      if (!alive() || active !== seq) return
      $("x-target").innerHTML =
        opt("", "请指定目标列", targets.get(file.name) || "") +
        result.columns.map((c) => opt(c, c, targets.get(file.name))).join("")
    } catch (err) {
      if (alive() && active === seq) $("data-status").textContent = err.message
    }
  }
  const selected = () => Array.from(root.querySelectorAll("#x-mcp input:checked"), (node) => node.value)
  let listed = false
  api("execution/tools")
    .then(({ tools }) => {
      if (!alive()) return
      const aliases = new Set(tools.map((t) => t.alias))
      const missing = (e.mcp || []).filter((alias) => !aliases.has(alias))
      $("x-mcp").innerHTML =
        tools
          .map(
            (t) =>
              `<label class="permission"><input type="checkbox" value="${esc(t.alias)}" ${e.mcp?.includes(t.alias) ? "checked" : ""}><span>${esc(t.alias)}　${esc(t.server)} / ${esc(t.name)} · ${esc(t.destination)}</span></label>`
          )
          .join("") +
        (tools.length ? "" : "<p>还没有注册工具。在工作区的 mcp-tools.json 添加可信服务和工具白名单。</p>") +
        (missing.length
          ? `<p class="red">以下工具未注册，保存时会取消选择：${esc(missing.join("、"))}</p>`
          : "")
      listed = true
    })
    .catch((err) => {
      if (alive()) $("x-mcp").textContent = err.message
    })
  function stages() {
    return value("stages")
      .split(/[\n,，]/)
      .map((v) => v.trim())
      .filter(Boolean)
  }
  function update() {
    const ml = kind === "ml",
      simple = kind === "tools"
    for (const button of root.querySelectorAll("[data-kind]"))
      button.setAttribute("aria-pressed", String(button.dataset.kind === kind))
    $("x-options").hidden = kind === "plain"
    $("kind-description").textContent = descriptions[kind]
    $("stage-names").hidden = kind !== "python"
    $("ml-fields").hidden = !ml
    $("required-files").hidden = ml
    $("x-python").closest("label").hidden = !simple
    $("x-repairs").closest("label").hidden = simple
    $("sandbox-check").hidden = simple && !$("x-shell").checked && !$("x-python").checked
    $("x-seconds").closest("label").hidden = $("sandbox-check").hidden
    $("x-extra").min = simple ? "1" : "0"
    $("tool-hint").textContent = simple
      ? "每次工具调用后的继续生成和每个子任务各占 1 次请求。委派子任务至少需要 2 次额外请求。"
      : "额外请求用于子任务和工具调用后的继续生成。设为 0 时仅执行流水线，模型无需支持函数调用。"
    const calc = {
      kind,
      stages: stages(),
      repairs: Number(value("repairs")),
      extra_requests: Number(value("extra")),
      skill: value("skill"),
    }
    const cost = budget({ ...task, execution: calc })
    $("x-budget").textContent =
      Number.isSafeInteger(cost) && cost > 0
        ? `当前任务最多 ${cost} 次模型请求，提前停止会减少用量。`
        : "请检查轮数和请求预算。"
  }
  function readForm() {
    if (kind === "plain") return null
    const tools = listed ? selected() : e.mcp || []
    if (kind === "ml" && (!value("target") || !value("dataset"))) throw Error("请先选择训练表格和目标列。")
    if (kind === "ml" && task.data_rules?.length) throw Error("请先移除与机器学习输出不兼容的材料复算规则。")
    const labels = kind === "python" ? stages() : []
    if (
      labels.length > 12 ||
      labels.some((v) => !/^[a-z][a-z0-9_]{0,31}$/.test(v)) ||
      new Set(labels).size !== labels.length
    )
      throw Error("请输入至多 12 个不同的阶段名，使用小写字母、数字和下划线。")
    const extra = number("extra")
    if (!extra && (tools.length || $("x-shell").checked)) throw Error("使用工具需要至少一次额外请求。")
    return {
      kind,
      stages: labels,
      deliverables:
        kind === "ml"
          ? []
          : value("deliverables")
              .split(/[,，]/)
              .map((s) => s.trim())
              .filter(Boolean),
      dataset: kind === "ml" ? value("dataset") : "",
      target: kind === "ml" ? value("target") : "",
      metric: value("metric"),
      extra_requests: extra,
      repairs: number("repairs"),
      seconds: number("seconds"),
      children: number("children"),
      python: kind === "tools" && $("x-python").checked,
      shell: $("x-shell").checked,
      mcp: tools,
      skill: value("skill"),
      memory_chars: number("memory"),
      recall: $("x-recall").checked,
    }
  }
  root.querySelector(".kind-options").addEventListener("click", (e) => {
    const next = e.target.closest("[data-kind]")?.dataset.kind
    if (!next || next === kind) return
    if (kind !== "plain") extraByKind[kind] = value("extra")
    kind = next
    if (kind !== "plain") $("x-extra").value = extraByKind[kind]
    update()
    if (kind === "ml") columns()
  })
  $("x-dataset").addEventListener("change", columns)
  root.addEventListener("input", update)
  update()
  if (kind === "ml") columns()
}
export function applyExecution() {
  if (!editor?.root.isConnected) return
  const value = editor.read()
  editor.apply(value)
  editor = null
  close()
}
export async function testRuntime() {
  const node = $("runtime-status")
  node.textContent = "正在启动独立检查…"
  try {
    const data = await api("execution/probe", "POST")
    if (node.isConnected) node.textContent = data.runtime + " 检查通过，未发送模型请求。"
  } catch (e) {
    if (node.isConnected) node.textContent = e.message
  }
}
export function permission(t, p) {
  const ex = t.execution
  if (!ex || !p.scope) return ""
  const s = p.scope,
    train = p.training
  const namesList = ["本轮文件读写"]
  if (ex.kind !== "tools" || ex.python) namesList.push("隔离 Python")
  if (ex.shell) namesList.push("隔离 Shell")
  if (ex.children && ex.extra_requests >= 2) namesList.push("每轮至多 " + ex.children + " 个子任务")
  return `<section class="execution-scope"><strong>${esc(names[ex.kind])} · 授权范围</strong>
 <p>${esc(namesList.join("、"))}。${ex.kind === "tools" ? "" : `每阶段最多修复 ${ex.repairs} 次。`}${ex.extra_requests ? `每轮工具及委派最多新增 ${ex.extra_requests} 次请求。` : ""}</p>
 ${train ? `<p>${esc(train.target)} · ${esc(train.metric)}　训练 ${train.training_rows} 行，验证 ${train.validation_rows} 行。验证标签保留在本机评分程序中。执行反馈可能包含部分数据。${ex.extra_requests ? "工具可以读取训练数据及无标签的验证特征，返回值可能发给模型。" : ""}</p>` : ""}
 ${s.external.map((tool) => `<p class="red">外部工具 ${esc(tool.alias)} · ${esc(tool.name)} → ${esc(tool.destination)}，不在代码隔离环境内。</p>`).join("")}
 ${ex.skill ? `<p>通过后额外调用 1 次生成模型，提炼「${esc(ex.skill)}」并写入经验库。</p>` : ""}
 ${[...s.notes, ...(s.prior ? [s.prior] : [])].map((n) => `<details><summary>${icon("right", 14)}将发送的经验 · ${esc(n.title)}</summary><pre>${esc(n.text)}</pre></details>`).join("")}
 <p class="hint">确认后可在本次运行中使用以上能力。工具参数和返回值可能发送给所选服务商。</p></section>`
}

export function artifactView(v, opened) {
  const a = v?.artifacts
  if (!a) return ""
  const labels = { generate: "新建", reuse: "沿用", edit: "局部修改" }
  const files = [
    ...Object.entries(a.sources).map(([k, val]) => ["source/" + k + ".py", val]),
    ...Object.entries(a.files).map(([k, val]) => ["work/" + k, val]),
  ]
  const train = a.training
  const count = files.length
  return `<div class="exec-artifacts">
 <div class="execution-summary"><b>执行产物 · ${count} 个文件</b>${btn("archive", "下载本轮 ZIP", "import", "small", v.round)}</div>
 ${a.stages.length ? `<div class="stage-row">${a.stages.map((s) => `<span>${icon("check", 14)}${esc(s.name)} · ${esc(labels[s.mode])}${s.repairs ? " · 修复 " + s.repairs + " 次" : ""} · ${s.ms} ms</span>`).join("")}</div>` : ""}
 ${a.unconfirmed?.length ? `<p class="red">外部工具结果未知，请核对服务记录后再新建任务。${esc(a.unconfirmed.join("、"))}</p>` : ""}
 ${train ? `<p>目标列 ${esc(train.target)}　训练 ${train.training_rows} 行　验证 ${train.validation_rows} 行　${esc(train.metric)} = ${esc(train.score)}<br>划分 ${esc(train.split_id)} · 迭代会复用该验证集。</p>` : ""}
 ${a.memory ? `<details><summary>传给后续轮次的工具摘要</summary><pre>${esc(a.memory)}</pre></details>` : ""}
 ${a.folds ? `<p class="hint">已压缩 ${a.folds} 组较早的工具对话。</p>` : ""}
 ${files
   .map(([name, text], i) => {
     const id = "artifact-" + v.round + "-" + i
     return `<details id="${id}" ${opened.has(id) ? "open" : ""}><summary>${icon("right", 14)}${esc(name)} · ${[...text].length} 字符</summary><pre>${esc(text.slice(0, 18000))}${text.length > 18000 ? "\n完整内容可在 ZIP 查看。" : ""}</pre></details>`
   })
   .join("")}
 <p class="hint">产物可能含输入数据和生成的代码。分享前请检查，代码请在隔离环境运行。</p></div>`
}
export function executionLog(r, opened) {
  const items = r.execution_log || []
  if (!items.length && !r.progress) return ""
  return `<details id="execution-log" ${opened.has("execution-log") ? "open" : ""}>
 <summary>${icon("right", 15)}工具与阶段 · ${items.length}</summary>
 ${r.progress ? `<p class="hint">第 ${r.progress.round} 轮 · 已完成 ${r.progress.completed.length} 个阶段 · ${r.progress.children} 个子任务</p>` : ""}
 <ol class="exec-log">${items
   .slice()
   .reverse()
   .map(
     (item) =>
       `<li><small>第 ${item.round} 轮 · ${item.ok ? "已完成" : "未通过"}${item.ms == null ? "" : " · " + item.ms + " ms"}</small><b class="${item.ok ? "" : "red"}">${esc(item.title)}</b>${item.detail ? `<pre>${esc(item.detail)}</pre>` : ""}</li>`
   )
   .join("")}</ol>
 </details>`
}
export function learning(r) {
  const s = r.learning
  if (!s) return ""
  return `<div class="execution-learning">${s.warning ? esc(s.warning) : `已将「${esc(s.title)}」更新至第 ${s.revision} 版。<a href="#notes">查看经验库</a>`}${r.skill_draft ? `<details><summary>提炼内容</summary><pre>${esc(r.skill_draft.text)}</pre></details>` : ""}</div>`
}
