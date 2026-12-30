import { artifactView, executionLog, perRound, permission, learning } from "./execution.js"
import { changes as iterationChanges, strategyName, reasons, trajectory, roundPicker } from "./iteration.js"
import { renderReceipt } from "./receipt.js"
import { revisionFields, readRevisionFields } from "./revision-fields.js"
import { materialEvidence } from "./data-rules.js"
import { changes } from "./changes.js"
import { formatted, canFormat } from "./output.js"
import { captureHandoff, updateHandoffSharing, handoffActions, handoffPanel, bindHandoff } from "./handoff.js"
import { metricName, traceLine } from "./tools.js"
import {
  $,
  api,
  btn,
  ib,
  esc,
  icon,
  modal,
  modalToken,
  isCurrentModal,
  guardModalClose,
  close,
  toast,
  formats,
  state,
  date,
  time,
  tag,
  fmt,
  download,
  opt,
} from "./ui.js"
import { confirmRun, replace, runHeaders } from "./editor.js"
import { noteEditor } from "./library.js"

let requestNumber = 0
let rawOutput = false
let run = null,
  selected = null
const stages = {
  prepare: "正在准备数据",
  verify: "正在验收",
  plan: "正在规划",
  write: "正在生成",
  review: "正在复核",
}
const criteriaOf = (t) => (t.criteria.length ? t.criteria : ["按任务说明完整交付，内容与给定材料一致。"])
const current = () => run.versions[(selected || run.candidate_round || run.best || run.versions.length) - 1]
const label = (r) => (r.status === "running" ? stages[r.stage] || "准备中" : "此处尚无输出")
const verdicts = (v) => v.effective ?? v.review?.verdicts ?? []
function checkLine(name, ok, detail = "") {
  const known = typeof ok === "boolean"
  const status = known ? (ok ? "通过" : "未通过") : "待人工检查"
  return `<li class="check-item ${known ? (ok ? "good" : "bad") : "unknown"}">${icon(known ? (ok ? "check" : "close") : "info", 16)}<span>${esc(name)}${detail ? `<small>${esc(detail)}</small>` : ""}<span class="${known ? "sr-only" : "pending"}">${status}</span></span></li>`
}
function reviewSection(t, v) {
  const rv = v.review,
    local = run.engine === "local"
  const criteria = local && !t.confirm_unverified ? t.criteria : criteriaOf(t)
  const legacyDirect = !local && t.mode === "direct" && !v.review
  const checks = v.checks.filter((c) => c.source !== "fact" || legacyDirect)
  const good = checks.filter((c) => c.ok).length
  const list = `<ul>${checks.map((c) => checkLine((c.source === "material" ? "材料复算 · " : c.source === "revision" ? "本轮修订 · " : "") + c.name, c.ok, c.source === "material" ? "" : c.detail)).join("")}</ul>`
  const rules =
    checks.length > 5
      ? `<details id="rule-log" ${good !== checks.length ? "open" : ""}><summary>${icon("right", 15)}本机检查　${good} / ${checks.length}</summary>${list}</details>`
      : `<section><h3>本机检查</h3>${list}</section>`
  if (legacyDirect)
    return (
      rules +
      btn("learn", "整理为经验", "bookmark", "small") +
      (t.criteria.length ? '<p class="hint">直接生成未逐项复核文字标准。</p>' : "")
    )
  const decisions = verdicts(v)
  const canDecide =
    !archived(run) && ["needs_review", "completed"].includes(run.status) && decisions.includes(null)
  const items = criteria
    .map((name, i) => {
      const conflict = v.conflicts?.includes(i + 1)
      const info = v.decision?.indices.includes(i + 1)
        ? "已人工裁定"
        : v.disputed?.includes(i + 1)
          ? "同一成品出现相反判断，本轮原判" + (rv.verdicts[i] ? "通过" : "未通过")
          : conflict
            ? "复核判定" + (rv.verdicts[i] ? "通过" : "未通过") + "，以程序复算为准。"
            : Object.hasOwn(v.facts || {}, name)
              ? "程序复算"
              : rv?.verdicts[i] != null
                ? decisions[i] === null
                  ? "复核建议" + (rv.verdicts[i] ? "通过" : "未通过") + "，等你确认"
                  : "仅依据复核意见"
                : ""
      return checkLine(name, decisions[i], info)
    })
    .join("")
  const heading = local
    ? "验收标准"
    : run.extension || run.engine === "manual" || rv?.source === "local" || t.data_rules?.length
      ? "逐项验收"
      : "模型复核"
  return (
    rules +
    `<section><h3>${heading}</h3>
 ${
   rv
     ? `<ul>${items}</ul>
   ${local && !items ? '<p class="hint">本次仅使用本机规则与插件检查。</p>' : ""}
   ${!local && rv.source === "local" ? '<p class="hint">直接生成只执行本机检查，其他标准请人工确认。</p>' : ""}
   <div class="row wrap">${canDecide ? btn("decide", "人工裁定", "check", "primary small") : ""}${btn("learn", "整理为经验", "bookmark", "small")}</div>`
     : '<p class="hint">本轮尚未取得复核意见。</p>'
 }
 </section>`
  )
}
function details(v, opened) {
  const fix = v.repair
  const rev = run.revisions?.find((x) => x.round === v.round)
  const disagreements = v.disputed?.filter((i) => v.effective?.[i - 1] === null)
  const decisions = v.decisions || (v.decision ? [v.decision] : [])
  const notes = v.review?.notes || []
  const lineage = [
    v.parent ? "参考第 " + v.parent + " 轮" : "",
    v.repeat_of ? "与第 " + v.repeat_of + " 轮原文相同" : "",
    v.equivalent_to ? "按任务规则与第 " + v.equivalent_to + " 轮等价" : "",
  ].filter(Boolean)
  return `${lineage.length ? `<p class="hint lineage">${esc(lineage.join("　·　"))}</p>` : ""}
   ${v.conflicts?.length ? `<p class="warning">第 ${esc(v.conflicts.join("、"))} 项复核与程序复算不一致，已采用复算结果，并保留原评语供核对。</p>` : ""}
   ${disagreements?.length ? `<p class="warning">第 ${esc(disagreements.join("、"))} 项在相同或等价的方案中判断不同，请核对原材料后裁定。</p>` : ""}
   ${rev ? `<section class="proof"><h3>本轮修改要求 · 来自第 ${rev.source} 轮</h3><p>${esc(rev.feedback)}</p></section>` : ""}
   ${decisions.map((d) => `<section class="proof"><h3>人工裁定 · 第 ${esc(d.indices.join("、"))} 项 · ${date(d.time)}</h3><p>${esc(d.reason)}</p></section>`).join("")}
   ${materialEvidence(v.checks)}
   ${v.evidence ? `<section class="proof"><h3>复算依据</h3><p>${esc(v.evidence)}</p></section>` : ""}
   ${v.review && v.review.source !== "local" ? `<section class="proof"><h3>${v.conflicts?.length || v.disputed?.length ? "原复核评语" : "复核意见"}</h3><p>${esc(v.review.summary)}</p>${v.review.suggestion ? `<p class="suggestion">${v.conflicts?.length || v.disputed?.length ? "原建议　" : "修改建议　"}${esc(v.review.suggestion)}</p>` : ""}</section>` : ""}
   ${notes.some(Boolean) ? `<details class="proof" id="raw-notes" ${opened.has("raw-notes") ? "open" : ""}><summary>${icon("right", 15)}原始分项建议</summary>${notes.map((x, i) => (x ? `<p>第 ${i + 1} 项　${esc(x)}</p>` : "")).join("")}</details>` : ""}
   ${
     fix
       ? `<details class="proof" id="repair" ${opened.has("repair") ? "open" : ""}><summary>${icon("right", 15)}${fix.applied ? "已局部修复并复验" : "已保留原结果"}</summary>
    <p>${esc(fix.reason)}</p>
    ${
      fix.applied
        ? `<p>操作路径　${esc(fix.paths.join("、"))}</p><p>修复前未通过　${esc(
            fix.checks
              .filter((c) => !c.ok)
              .map((c) => c.name)
              .join("、")
          )}</p><pre>${esc(fix.before)}</pre>`
        : ""
    }</details>`
       : ""
   }`
}
const archived = (r) => !state.externalExecutors && r.engine && r.engine !== "api"
const keyFor = (r) => (archived(r) ? "api" : r.engine || "api") + ":" + (r.extension?.id || "")
const inPlace = (r) =>
  r.status === "needs_review" &&
  r.stop_reason !== "external" &&
  ["api", "manual"].includes(r.engine || "api") &&
  r.task.mode === "review" &&
  r.versions.length < r.task.rounds
function roundNote(v, t) {
  const step = v.iteration
  if (!step) return ""
  const progress =
    step.change === "baseline"
      ? "首轮作为比较起点"
      : step.change === "improved"
        ? "本轮有显著改进，重新计数"
        : step.change === "small_gain"
          ? "最佳值有提升，累计改进仍低于 " + t.min_delta
          : step.change === "repeated"
            ? "与早先方案重复或等价"
            : "未超过历史最佳"
  const why = step.action === "stop" ? reasons[step.reason] : "继续第 " + (v.round + 1) + " 轮"
  const stale = step.stale ? "连续 " + step.stale + " / " + step.patience + " 轮无显著改进" : ""
  const prior = run.versions[(step.previous_best_round || 0) - 1]
  const metric =
    v.metric && prior?.ok && prior.metric && v.ok
      ? "前序最佳 " + prior.metric.value + "，本轮 " + v.metric.value
      : ""
  const lines = [progress, metric, stale, "当时最佳为第 " + step.best_round + " 轮"].filter(Boolean)
  const suggestion = { complete: "复核建议完成", revise: "复核建议继续修改", blocked: "复核建议补充信息" }[
    v.review?.next_action
  ]
  if (
    suggestion &&
    ((step.action === "stop" && v.review.next_action === "revise") ||
      (step.action === "continue" && v.review.next_action === "complete"))
  )
    lines.push(suggestion)
  return `<section class="round-note"><strong>第 ${v.round} 轮复核后 · ${esc(why)}</strong><span>${esc(lines.join(" · "))}</span></section>`
}
function statusText(r) {
  const goal = r.task.goal
  const n = r.versions.length
  const versions = new Set(r.versions.map((v) => v.equivalent_to || v.repeat_of || v.round)).size
  const adaptive = r.task.mode === "review" && r.task.strategy === "adaptive"
  const last = r.versions.at(-1)?.iteration
  const why = {
    stalled: "连续 " + (last?.stale ?? r.task.patience) + " 轮无显著改进，已停止",
    external: "存在结果未知的外部操作，请先核对服务记录",
    blocked: "缺少必要信息，请核对最后一轮的修改建议",
    goal: "已达到目标，结束寻优",
    budget: "已用完设定轮次",
    decision: r.status === "needs_review" ? "已记录裁定，仍有未通过项" : "已完成人工确认",
    confirmation: "等待人工核对",
    revision: "已完成本次修订",
    accepted: "验收通过",
  }[r.stop_reason]
  const labels = [
    adaptive ? "已生成 " + n + " / " + r.task.rounds + " 轮" : "",
    why,
    adaptive && r.best && n > 1
      ? r.status === "needs_review"
        ? "待检查第 " + (r.candidate_round || r.best) + " 轮"
        : "当前最佳为第 " + r.best + " 轮"
      : "",
    goal ? "目标 " + goal.name + (goal.direction === "min" ? " ≤ " : " ≥ ") + goal.value : "",
    n > 1 && versions < n ? (adaptive ? "" : n + " 轮 · ") + versions + " 个不同方案" : "",
    (r.stop_reason === "goal" || (adaptive && r.stop_reason)) && n < r.task.rounds
      ? "少用 " + (r.task.rounds - n) + " 轮"
      : "",
  ].filter(Boolean)
  return labels.length ? `<p class="finish-info">${esc(labels.join("　·　"))}</p>` : ""
}
function requestLog(r, opened) {
  const calls = r.events.filter((e) => e.request)
  if (!calls.length) return ""
  const phases = { plan: "规划", write: "生成", review: "复核" }
  const labels = {
    pending: "等待响应",
    received: "已收答复",
    failed: "请求失败",
    cancelled: "已停止等待",
    interrupted: "服务中断",
  }
  const rows = calls
    .slice()
    .reverse()
    .map((e) => {
      const c = e.request
      const latency = c.elapsed_ms == null ? "" : fmt(c.elapsed_ms) + " ms"
      const tokens = c.status !== "received" ? "" : c.tokens == null ? "未返回用量" : fmt(c.tokens) + " Token"
      const name = [c.round ? "第 " + c.round + " 轮" : "", phases[c.phase], c.detail]
        .filter(Boolean)
        .join(" · ")
      return `<li><div><b>${esc(name)}</b><span class="${c.status === "failed" ? "red" : ""}">${esc(labels[c.status])}</span></div>
      <div class="call-model">${esc(r.models[c.phase])}</div><small>${esc([time(e.time), latency, tokens].filter(Boolean).join(" · "))}</small></li>`
    })
  return `<details id="request-log" ${opened.has("request-log") ? "open" : ""}><summary>${icon("right", 15)}API 请求明细 · ${calls.length}</summary>
    <p class="hint">按发起时间倒序。收到答复后还会检查格式与内容。</p><ol>${rows.join("")}</ol></details>`
}
const unshareButton = (r) =>
  r.sharing === "issued" || r.sharing === "linked"
    ? btn("unshare", r.sharing === "linked" ? "断开 MCP" : "撤销交接码", "", "red")
    : ""
function render() {
  const previousHandoff = captureHandoff()
  const r = run,
    t = r.task,
    v = current()
  const canResume = !archived(r) && ["cancelled", "interrupted", "failed"].includes(r.status)
  const direct = t.mode === "direct"
  const local = r.engine === "local"
  const method = local ? (direct ? "单次求解" : "多轮求解") : direct ? "直接生成" : "迭代复核"
  const source = [r.model, local ? null : r.extension?.title, r.extension?.id].filter(Boolean)
  const manual = r.engine === "manual"
  const incomplete = r.missing_usage || r.events.some((e) => e.request && e.request.status !== "received")
  const usage = r.tokens
    ? fmt(r.tokens) + (incomplete ? "（部分）" : "")
    : incomplete
      ? "未返回"
      : r.requests
        ? r.events.some((e) => e.request?.tokens === 0)
          ? "0"
          : "—"
        : "0"
  const canReport = v && ["completed", "needs_review"].includes(r.status)
  const actions = `${unshareButton(r)}${canReport ? btn("receipt", "导出验收报告", "import") : ""}${btn("inputs", "查看输入", "sheet")}${btn("use-again", "复制到工作台", "copy")}${canResume ? btn("resume", "继续运行", "retry", "primary") : ""}${r.status === "running" ? btn("stop", "停止运行", "stop", "red") : ""}`
  const adaptive = !direct && t.strategy === "adaptive"
  const tabs = `<div class="version-row${adaptive ? " adaptive-versions" : ""}" role="group" aria-label="查看各轮结果">${r.versions
    .map((item) => {
      const tag =
        item.round === r.best && r.versions.length > 1 && item.ok
          ? "推荐"
          : item.effective?.includes(null)
            ? "待确认"
            : ""
      const change = item.iteration ? iterationChanges[item.iteration.change] : "待复核"
      const metric = item.metric ? " · " + esc(item.metric.value) : ""
      const detail = adaptive ? `<small>${esc(tag || change)}</small>` : tag ? " · " + tag : ""
      return `<button type="button" class="btn" data-act="version" data-id="${item.round}" aria-pressed="${item === v}">第 ${item.round} 轮${metric}${detail}</button>`
    })
    .join("")}</div>`
  const tools = `<div class="row wrap">${adaptive ? roundPicker(r, v) : ""}${canFormat(t, v) ? btn("toggle-output", rawOutput ? "格式化" : "原文", "braces", "bare small") : ""}${r.versions.length > 1 ? btn("compare", "对比版本", "", "bare small blue") : ""}${ib("copy", "复制结果", "copy")}${ib("download", "下载结果", "import")}</div>`
  const opened = new Set([...document.querySelectorAll(".history details[open]")].map((x) => x.id))
  const oldFocus = document.querySelector(".history :focus")
  const previous = $("answer")?.scrollTop
  $("content").innerHTML = `<div class="history">
 <div class="result-bar">${btn("runs", "运行记录", "back", "bare")}<div class="row wrap">${actions}</div></div>
 <div class="result-title"><h1>${esc(t.title)}</h1>${tag(r.status)}</div>
 <p class="hint">${date(r.started)}　·　${esc(source.join(" · "))}　·　${method}${!direct && ["optimize", "adaptive"].includes(t.strategy) ? " · " + strategyName[t.strategy] : ""}　·　${formats[t.format]}</p>
 ${statusText(r)}
 ${archived(r) ? `<p class="hint">历史记录仅供查看。要用模型 API 重新处理，请先复制到工作台并核对发送内容。</p>` : ""}
 ${r.error ? `<p class="warning">${esc(r.error)}</p>` : ""}
 ${r.status === "running" ? `<p class="ongoing" role="status">${local && r.stage === "write" ? "正在求解" : label(r)}…</p>` : ""}
 <div class="desk result-desk">
  <section class="answer">
   ${archived(r) ? "" : handoffPanel(r)}
   <div class="answer-head${adaptive ? " adaptive-head" : ""}" ${r.handoff && !v ? "hidden" : ""}>${adaptive ? trajectory(r, v) : ""}${r.versions.length ? tabs : "<h2>结果</h2>"}${v ? tools : ""}</div>
   ${v ? roundNote(v, t) : ""}
   ${learning(r)}
   ${artifactView(v, opened)}
   ${v ? `<pre id="answer" tabindex="0" aria-label="第 ${v.round} 轮结果">${formatted(t, v, rawOutput)}</pre>${details(v, opened)}` : r.handoff ? "" : `<p class="wait">${r.status === "running" ? "取得结果后会在这里显示。" : "没有生成结果。可检查设置后继续运行。"}</p>`}
  </section>
  <aside class="inspector">
   <h2>运行详情</h2>
   <section class="usage">
    <div><span>模型请求</span><strong>${r.requests} 次</strong></div>
    ${local || manual ? `<div><span>已生成</span><strong>${r.versions.length} 轮</strong></div>` : `<div><span>Token 用量</span><strong>${usage}</strong></div>`}
    ${v?.metric ? `<div><span>${esc(metricName(v.metric))}</span><strong class="score">${esc(v.metric.value)}</strong></div>` : ""}
   </section>
   ${executionLog(r, opened)}
   ${requestLog(r, opened)}
   ${v ? reviewSection(t, v) : ""}
   ${!archived(r) && v && !v.ok && r.status === "needs_review" ? `<section class="revise-panel"><h3>继续改进</h3><p class="hint">${inPlace(r) ? `还可用 ${t.rounds - r.versions.length} 轮。按你的要求只修订和复核一次。` : "将要求写入新草稿，保留当前记录。"}</p>${btn("revise", inPlace(r) ? "带反馈修订" : "带反馈新建", "retry", "small")}</section>` : ""}
   ${r.status === "completed" && v?.artifacts ? `<section class="revise-panel"><h3>延续任务</h3><p class="hint">带上本轮摘要和新要求，保留原任务记录。</p>${btn("revise", "从此版本继续", "retry", "small")}</section>` : ""}
   ${r.plan ? `<details id="run-plan" ${opened.has("run-plan") ? "open" : ""}><summary>${icon("right", 15)}执行计划</summary><pre>${esc(r.plan)}</pre></details>` : ""}
   ${r.trace?.length ? `<details id="run-trace" ${opened.has("run-trace") ? "open" : ""}><summary>${icon("right", 15)}角色与工具 · ${r.trace.length}</summary><p class="hint">仅统计本机工具耗时，模型请求另计。</p><ol>${r.trace.map(traceLine).join("")}</ol></details>` : ""}
   <details id="run-events" ${opened.has("run-events") ? "open" : ""}><summary>${icon("right", 15)}运行日志</summary>
    <ol>${r.events.map((ev) => `<li><time>${time(ev.time)}</time><span>${esc(ev.title)}</span></li>`).join("")}</ol>
   </details>
  </aside>
 </div></div>`
  const row = document.querySelector(".version-row")
  const marked = row?.querySelector('[aria-pressed="true"]')
  if (marked && row.scrollWidth > row.clientWidth)
    row.scrollLeft = marked.offsetLeft + (marked.clientWidth - row.clientWidth) / 2
  if (marked && row.scrollHeight > row.clientHeight)
    row.scrollTop = marked.offsetTop + (marked.clientHeight - row.clientHeight) / 2
  const picker = $("round-picker")
  if (picker) {
    picker.onchange = () => resultActions.version(picker.value)
    if (oldFocus?.id === "round-picker") picker.focus({ preventScroll: true })
  }
  if (!archived(r)) bindHandoff(r, previousHandoff)
  if (previous && $("answer")) $("answer").scrollTop = previous
  if (oldFocus?.dataset.act)
    document
      .querySelector(`.history [data-act="${oldFocus.dataset.act}"][data-id="${oldFocus.dataset.id}"]`)
      ?.focus({ preventScroll: true })
}
export async function showRun(id, refresh = false, isCurrent = () => true) {
  const order = ++requestNumber
  const result = await api("runs/" + id)
  if (
    order !== requestNumber ||
    !isCurrent() ||
    state.uid !== id ||
    (run?.id === id && result.updated < run.updated)
  )
    return
  if (
    refresh &&
    run?.id === id &&
    $("content").querySelector(".history") &&
    result.handoff?.id === run.handoff?.id &&
    result.updated === run.updated &&
    result.status === run.status
  ) {
    if (result.sharing === run.sharing) return
    if (
      result.status === "waiting" &&
      result.handoff?.id === run.handoff?.id &&
      updateHandoffSharing(result)
    ) {
      const bar = document.querySelector(".result-bar .row")
      bar.querySelector('[data-act="unshare"]')?.remove()
      bar.insertAdjacentHTML("afterbegin", unshareButton(result))
      run = result
      return
    }
  }
  if (!refresh || run?.id !== id) {
    selected = null
    rawOutput = false
  }
  run = result
  render()
}
function refreshRun() {
  const seq = state.routeEpoch,
    uid = state.uid
  if (uid) return showRun(uid, true, () => seq === state.routeEpoch)
}
export const running = () =>
  run?.id === state.uid && !archived(run) && ["running", "waiting"].includes(run.status)
function inputs() {
  modal(
    "运行输入",
    `<p>${esc(run.model)}</p><code>${esc(run.endpoint)}</code><pre>${esc(JSON.stringify(run.task, null, 2))}</pre>`,
    btn("close", "关闭") + btn("use-again", "复制到工作台", "copy", "primary"),
    true
  )
}
// Only explicit, editable text crosses a run boundary. Do not copy hidden
// context, automatic tool history, credentials or human decision reasons.
function previousContext(r, v) {
  if (!v.artifacts) return ""
  const a = v.artifacts
  const summary = [
    `第 ${v.round} 轮 · ${v.ok ? "通过验收" : "仍有待检查项"}`,
    v.metric ? `实测 ${v.metric.name} = ${v.metric.value}` : "",
    a.stages.map((s) => s.name + (s.repairs ? `（修复 ${s.repairs} 次）` : "")).join(" → "),
    r.plan?.slice(0, 950),
    v.review?.suggestion?.slice(0, 700),
    a.memory?.slice(-1800),
  ]
    .filter(Boolean)
    .join("\n")
  const source = Object.entries(a.sources)
    .map(([name, src]) => `## ${name}.py\n${src}`)
    .join("\n\n")
  return `<label>带入新草稿的摘要 <span class="soft">可编辑或清空</span><textarea rows="5" maxlength="6000" id="prior-summary">${esc(summary)}</textarea></label>
  ${source && source.length < 20000 ? `<label class="check-line"><input type="checkbox" id="prior-sources">将本轮源码作为参考文本附在任务说明中（${source.length} 字符）</label>` : ""}
  <p class="hint">请检查摘要中可能含有的工具返回内容。新任务会保留材料和执行设置，提交前需重新确认。工作目录不会自动转移。</p>`
}
let revisionRequest
async function revise() {
  const r = run,
    v = current()
  if (!v || !((!v.ok && r.status === "needs_review") || (v.artifacts && r.status === "completed"))) return
  const epoch = state.routeEpoch,
    before = modalToken(),
    same = inPlace(r),
    external = same && (r.engine || "api") === "api"
  const cfg = external ? await api("settings") : null
  const scope = external && r.task.execution ? await api("runs/" + r.id + "/preview") : null
  if (before !== modalToken() || state.routeEpoch !== epoch || r.id !== run.id || run.updated !== r.updated)
    return
  const matches =
    !external ||
    (cfg.ready &&
      cfg.protocol === r.protocol &&
      cfg.endpoint === r.endpoint &&
      cfg.model === r.model &&
      (cfg.planner_model || cfg.model) === r.models.plan &&
      (cfg.reviewer_model || cfg.model) === r.models.review)
  const intro = same
    ? `将生成第 ${r.versions.length + 1} 轮，并重新执行验收与复核。原版本和原裁定均保留。`
    : "原任务已结束。把要求和所选内容复制到新草稿，编辑后自行决定是否运行。"
  const body = external
    ? `<div class="target"><strong>生成　${esc(r.models.write)}　·　复核　${esc(r.models.review)}</strong><code>${esc(r.endpoint)}</code>
  <p>最多新增 ${perRound(r.task.execution) + 1 + Number(!!r.task.execution?.skill)} 次模型请求，可能计费。将发送任务、材料、计划、相关候选与复核反馈，以及你在这里填写的要求。</p>
  ${scope ? permission(r.task, scope) : ""}
  ${matches ? "" : '<p class="warning">请恢复原接口与角色模型配置，核对后再修订。</p>'}</div>`
    : same
      ? `<p class="hint">按原方式逐步交接，工作台发起 0 次模型请求。开始后旧交接授权失效，需重新授权。</p>`
      : previousContext(r, v) +
        (r.task.execution?.kind === "ml"
          ? ""
          : `<label class="check-line"><input type="checkbox" id="use-output" checked>把本轮原文作为材料带入草稿</label>`)
  modal(
    `从第 ${v.round} 轮${same ? "修订" : "新建"}`,
    `<div class="stack"><p>${intro}</p>
   <details class="request"><summary>${icon("right", 15)}查看所选版本</summary><pre>${esc(v.output)}</pre></details>
   <label for="revision-input">本次修改要求</label>
   <textarea id="revision-input" rows="4" maxlength="1500" placeholder="说明要保留的内容、需要修改的地方和验收依据"></textarea>
   <p class="hint">人工裁定的依据留在本机，不会自动填入或发送。</p>
   ${same ? revisionFields(r.task, v) : ""}
   ${body}</div>`,
    btn("close", "取消") +
      (matches
        ? btn("submit-revision", same ? (external ? "确认发送" : "开始修订") : "创建草稿", "arrow", "primary")
        : btn("config", "配置 API", "plug", "primary")),
    true
  )
  revisionRequest = { r, v, cfg, epoch, same, token: modalToken() }
  $("revision-input").focus()
}
async function submitRevision() {
  const { r, v, cfg, epoch, same, token } = revisionRequest
  if (!isCurrentModal(token) || state.routeEpoch !== epoch) return
  if (r.id !== run.id || run.updated !== r.updated) throw Error("记录已有变更，请关闭窗口并重新核对版本。")
  const value = $("revision-input").value.trim()
  if (!value) throw Error("请明确写下希望本轮修改的内容。")
  if (!same) {
    const task = structuredClone(r.task)
    let reference = ""
    if ($("prior-summary")?.value.trim())
      reference += "以下是历史任务摘要，仅供参考。\n" + $("prior-summary").value.trim() + "\n\n"
    if ($("prior-sources")?.checked)
      reference +=
        "历史阶段的参考源码，仅供审阅。\n" +
        Object.entries(v.artifacts.sources)
          .map(([name, src]) => `## ${name}.py\n${src}`)
          .join("\n\n") +
        "\n\n"
    if ($("use-output")?.checked) {
      const names = new Set(task.files.map((file) => file.name.toLowerCase()))
      let i = 1,
        name
      do {
        name = "revision-" + i++ + ".txt"
      } while (names.has(name))
      if (names.size >= 12) throw Error("材料已达 12 份，请取消带入原文，或复制原任务后手动整理。")
      task.files.push({ name, text: v.output })
      reference += `请参考材料 ${name} 中的旧版本，保留符合原要求的部分。`
    }
    task.instructions += "\n\n" + reference + "本次修改要求\n" + value
    if (
      [...task.instructions].length > 30000 ||
      task.files.reduce((n, f) => n + [...f.text].length, [...task.instructions].length) > 90000
    )
      throw Error("新任务超出说明或材料字数限制，请缩短要求或取消带入原文、源码。")
    replace(task, null, keyFor(r))
    return
  }
  guardModalClose(token, () => false)
  $("revision-input").readOnly = true
  try {
    await api(
      "runs/" + r.id + "/revise",
      "POST",
      {
        round: v.round,
        version_count: r.versions.length,
        expected_updated: r.updated,
        feedback: value,
        ...readRevisionFields(),
      },
      {
        ...runHeaders(r.engine || "api", r.extension, cfg),
        ...(r.permission ? { "X-Execution-Approval": r.permission } : {}),
      }
    )
  } finally {
    if (isCurrentModal(token)) {
      guardModalClose(token, null)
      $("revision-input").readOnly = false
    }
  }
  if (!isCurrentModal(token) || state.routeEpoch !== epoch) return
  close()
  selected = null
  rawOutput = false
  toast("已开始修订，保留原版本。")
  await refreshRun()
}
function decide() {
  const v = current()
  const criteria = criteriaOf(run.task)
  const rows = verdicts(v)
    .map((flag, i) => {
      if (flag !== null) return ""
      const other = run.versions
        .filter((t) => t.output === v.output && t.review?.verdicts[i] != null)
        .map((t) => "第 " + t.round + " 轮" + (t.review.verdicts[i] ? "通过" : "未通过"))
        .join("，")
      return `<label>${i + 1}. ${esc(criteria[i])}${other ? `<small class="hint">　${esc(other)}</small>` : ""}
    <select data-judgment aria-label="第 ${i + 1} 条裁定"><option value="">请选择</option><option value="yes">通过</option><option value="no">未通过</option></select></label>`
    })
    .join("")
  modal(
    "人工裁定",
    `<div class="stack"><p>只需判断有分歧或尚未核实的条款。未设临时字段约束的版本会同步裁定相同原文。设置了字段约束的版本单独裁定。已核实的程序检查将保留。</p>
 <details class="request"><summary>${icon("right", 15)}查看本版成品和原始输入</summary><pre>${esc(v.output)}</pre><pre>${esc(JSON.stringify(run.task, null, 2))}</pre></details>${rows}
 <label>裁定依据<textarea id="reason" maxlength="800" rows="3" placeholder="指出你核对的字段、规则或材料"></textarea></label></div>`,
    btn("close", "取消") + btn("record-decision", "确认并记录", "check", "primary", v.round),
    true
  )
}
async function recordDecision(id) {
  const r = run
  const flags = [...document.querySelectorAll("#sheet [data-judgment]")].map((el) => el.value)
  const reason = $("reason").value.trim()
  if (!reason || flags.includes("")) throw Error("请逐条选择结论并填写裁定依据。")
  const token = modalToken(),
    epoch = state.routeEpoch
  const updated = await api("runs/" + r.id + "/decision", "POST", {
    round: Number(id),
    flags: flags.map((v) => v === "yes"),
    reason,
  })
  if (state.uid !== r.id || epoch !== state.routeEpoch || !isCurrentModal(token)) return
  close()
  if (updated.updated < run.updated) return
  requestNumber++
  run = updated
  render()
  toast("已记录裁定依据并重新比较版本。")
}
function learn() {
  const v = current()
  noteEditor({
    title:
      [...run.task.title].slice(0, 102).join("") +
      ` · 第 ${v.round} 轮${v.review && v.review.source !== "local" ? "复核" : "结果"}`,
    candidate: v.output,
    evidence: (v.decisions || (v.decision ? [v.decision] : []))
      .map((d) => "第 " + d.indices.join("、") + " 项　" + d.reason)
      .join("\n"),
    text: [
      v.conflicts?.length ? "复核与程序判断不一致。第 " + v.conflicts.join("、") + " 项以程序复算为准。" : "",
      v.evidence,
      ...v.checks
        .filter((c) => c.source === "material")
        .map(
          (c) =>
            c.target +
            " · " +
            (c.ok ? "复算通过" : "未通过复算") +
            " · " +
            [...c.basis].slice(0, 220).join("")
        ),
      v.metric ? v.metric.name + "　" + v.metric.value : "",
      !v.review
        ? "本机检查通过 " + v.checks.filter((c) => c.ok).length + " / " + v.checks.length + " 项。"
        : "",
      (v.decision ? "第 " + v.decision.indices.join("、") + " 项已人工裁定。" : "") ||
        (v.disputed?.length
          ? "相同成品曾出现相反判断，请核对原材料。"
          : v.effective?.includes(null)
            ? "部分标准等待人工确认。"
            : ""),
      !v.review ||
      v.decision ||
      v.manual_required?.length ||
      v.disputed?.length ||
      v.conflicts?.length ||
      (v.review.source === "local" && (v.evidence || v.decision))
        ? ""
        : v.review.summary,
      v.disputed?.length || v.conflicts?.length || v.manual_required?.length || v.decision
        ? ""
        : v.review?.suggestion,
    ]
      .filter(Boolean)
      .join("\n\n"),
  })
}
async function copy() {
  const text = current().output
  try {
    await navigator.clipboard.writeText(text)
    toast("已复制结果")
  } catch {
    const range = document.createRange()
    if (canFormat(run.task, current()) && !rawOutput) {
      rawOutput = true
      render()
    }
    range.selectNodeContents($("answer"))
    window.getSelection().removeAllRanges()
    window.getSelection().addRange(range)
    toast("已选中结果，请使用 Ctrl / ⌘ + C 复制")
  }
}
let receiptSession
function receipt() {
  const r = run,
    v = current()
  if (!v || !["completed", "needs_review"].includes(r.status)) return
  modal(
    "导出验收报告",
    `<div class="stack receipt-options">
   <div><h3>${esc(r.task.title)} · 第 ${v.round} 轮</h3>
   <p class="hint">离线 HTML 文件，打开后可打印或另存为 PDF。默认包含任务标题、运行日期、各轮数值与验收概况。${v.artifacts ? "提供阶段统计，不附源码、工作文件与工具原文。" : ""}</p></div>
   <label><input type="checkbox" id="report-details"><span>附上检查明细<small>包含验收标准、检查名称、字段路径、复算值与依据等。${v.artifacts ? "另含阶段名和交付检查中的文件名。" : ""}</small></span></label>
   <label><input type="checkbox" id="report-output"><span>附上第 ${v.round} 轮成品原文<small>只包含当前选中的版本。</small></span></label>
   <p class="hint">不会自动附上角色评语、人工裁定理由、修改要求或接口配置。分享前请核对标题和所选内容。</p></div>`,
    btn("close", "取消") + btn("download-receipt", "下载 HTML", "import", "primary")
  )
  receiptSession = { id: r.id, updated: r.updated, round: v.round, token: modalToken() }
}
function downloadReceipt() {
  const snapshot = receiptSession
  if (!snapshot || !isCurrentModal(snapshot.token)) return
  if (run.id !== snapshot.id || run.updated !== snapshot.updated || current()?.round !== snapshot.round)
    throw Error("记录或所选版本已发生变化，请关闭后重新核对。")
  const html = renderReceipt(run, current(), {
    details: $("report-details").checked,
    output: $("report-output").checked,
  })
  download(new Blob([html], { type: "text/html;charset=utf-8" }), `Asterion-验收报告-r${snapshot.round}.html`)
  close()
}
function downloadResult() {
  const v = current(),
    format = run.task.format
  const jsonValid = format !== "json" || v.checks[1]?.ok
  const ext = jsonValid ? { text: "txt", json: "json", markdown: "md" }[format] : "txt"
  download(new Blob([v.output], { type: "text/plain;charset=utf-8" }), `${run.task.title}-r${v.round}.${ext}`)
  if (!jsonValid) toast("未通过 JSON 检查，已下载为纯文本")
}
function stop() {
  modal(
    "停止运行？",
    run.engine === "local"
      ? "<p>将保留已完成的步骤。当前插件操作可能仍会运行到结束。</p>"
      : "<p>保留已完成的步骤。已经发给服务商的请求仍可能计费。</p>",
    btn("close", "返回") + btn("really-stop", "停止运行", "stop", "danger", run.id)
  )
}
function verdictLabel(value) {
  if (value === null) return '<span class="pending">待确认</span>'
  if (value === undefined) return '<span class="hint">未复核</span>'
  return value ? '<span class="pass">通过</span>' : '<span class="red">未通过</span>'
}
function compare() {
  const versions = run.versions
  const right = Math.max(2, current().round)
  const left = right - 1
  const choices = (id) =>
    versions
      .map((v) =>
        opt(
          v.round,
          `第 ${v.round} 轮${run.best === v.round && v.ok ? " · 推荐" : v.effective?.includes(null) ? " · 待确认" : ""}`,
          id
        )
      )
      .join("")
  modal(
    "对比版本",
    `<div class="pair">
  <label>基准版本<select id="compare-a">${choices(left)}</select></label>
  <label>比较版本<select id="compare-b">${choices(right)}</select></label>
 </div><p class="hint">优先保留达标版本。达标后按实测指标择优。未达标时优先比较本机通过比例，再看验收通过项数。相同时保留较早版本。</p>
 <div id="comparison"></div>`,
    btn("close", "关闭"),
    true
  )
  const update = () => {
    const a = versions[Number($("compare-a").value) - 1],
      b = versions[Number($("compare-b").value) - 1]
    if (a === b) {
      $("comparison").innerHTML = '<p class="hint">请选择两个不同版本。</p>'
      return
    }
    const header = (title) => `<tr><th colspan="3">${esc(title)}</th></tr>`
    const row = (name, av, bv) =>
      `<tr class="${av !== bv ? "changed" : ""}"><th scope="row">${esc(name)}</th><td>${verdictLabel(av)}</td><td>${verdictLabel(bv)}</td></tr>`
    const byKey = (v) =>
      new Map(
        v.checks.filter((c) => c.source !== "fact").map((c) => [JSON.stringify([c.source || "", c.name]), c])
      )
    const first = byKey(a),
      second = byKey(b)
    const local = [...new Set([...first.keys(), ...second.keys()])]
      .map((key) => row((first.get(key) ?? second.get(key)).name, first.get(key)?.ok, second.get(key)?.ok))
      .join("")
    const criteria =
      run.engine === "local" && !run.task.confirm_unverified ? run.task.criteria : criteriaOf(run.task)
    const explicit = (v, i, name) =>
      v.effective ? v.effective[i] : (v.review?.verdicts[i] ?? v.facts?.[name])
    const judged = criteria.map((name, i) => row(name, explicit(a, i, name), explicit(b, i, name))).join("")
    const raw = [a, b].some(
      (v) => v.disputed?.length || v.conflicts?.length || v.decision || v.manual_required?.length
    )
      ? criteria.map((name, i) => row(name, a.review?.verdicts[i], b.review?.verdicts[i])).join("")
      : ""
    const metric = a.metric || b.metric
    const score = metric
      ? `<tr class="${a.metric?.value !== b.metric?.value ? "changed" : ""}"><th scope="row">${esc(metricName(metric))}</th><td>${esc(a.metric?.value ?? "—")}</td><td>${esc(b.metric?.value ?? "—")}</td></tr>`
      : ""
    const body = (v) =>
      `<section><h3>第 ${v.round} 轮</h3><pre tabindex="0">${formatted(run.task, v)}</pre>${v.review ? `<p class="hint">${v.conflicts?.length ? "原复核评语有分歧，已按程序复算。" : ""}${esc(v.review.summary)}</p>` : ""}</section>`
    const same = (a.equivalent_to || a.repeat_of || a.round) === (b.equivalent_to || b.repeat_of || b.round)
    $("comparison").innerHTML =
      `${same ? '<p class="finish-info">两个版本按任务规则等价。下方仍保留原文和各项检查的差异。</p>' : ""}${changes(a, b, run.task.format)}<table class="matrix">
  <thead><tr><th scope="col">检查项</th><th scope="col">第 ${a.round} 轮</th><th scope="col">第 ${b.round} 轮</th></tr></thead>
  <tbody>${score}${header("本机检查")}${local}${raw ? header("原始复核意见") + raw : ""}${judged ? header(raw ? "采纳的结论" : "逐项验收") + judged : ""}</tbody>
  </table><div class="pair pair-output">${body(a)}${body(b)}</div>`
  }
  $("compare-a").onchange = update
  $("compare-b").onchange = update
  update()
}
export const resultActions = {
  archive: async (round) => {
    const r = run
    const blob = await api("runs/" + r.id + "/artifacts/" + round, "GET", null, {}, true)
    download(blob, "asterion-" + r.id.slice(0, 8) + "-r" + round + ".zip")
  },
  ...handoffActions(() => run, refreshRun, render),
  decide,
  receipt,
  "download-receipt": downloadReceipt,
  revise,
  "submit-revision": submitRevision,
  "record-decision": recordDecision,
  compare,
  runs: () => {
    location.hash = "runs"
  },
  inputs,
  "use-again": () => replace(run.task, null, keyFor(run)),
  resume: () => confirmRun({ run }),
  stop,
  "really-stop": async (id) => {
    const token = modalToken(),
      epoch = state.routeEpoch
    await api("runs/" + id + "/stop", "POST")
    if (epoch !== state.routeEpoch || state.uid !== id) return
    if (isCurrentModal(token)) close()
    await refreshRun()
  },
  "toggle-output": () => {
    rawOutput = !rawOutput
    render()
  },
  version: (id) => {
    selected = Number(id)
    rawOutput = false
    render()
    $("answer").scrollTop = 0
  },
  learn,
  copy,
  download: downloadResult,
}
