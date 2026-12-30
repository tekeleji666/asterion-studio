import { esc, opt } from "./ui.js"

// The server and the editor both keep 1 + 2 * rounds exactly representable.
export const maxRounds = (Number.MAX_SAFE_INTEGER - 1) / 2
export const isCount = (x) => Number.isSafeInteger(x) && x >= 1 && x <= maxRounds

export function readCount(raw) {
  const s = raw.trim()
  const n = Number(s)
  return /^\d+$/.test(s) && isCount(n) ? n : raw
}
export function validNumber(text) {
  const x = Number(text)
  return (
    /^[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?$/.test(text.trim()) &&
    Number.isFinite(x) &&
    (!Number.isInteger(x) || Number.isSafeInteger(x)) &&
    !(x === 0 && /[1-9]/.test(text.split(/[eE]/)[0]))
  )
}
export function readDelta(raw) {
  if (!raw.trim()) return 0
  const n = Number(raw)
  return validNumber(raw) && n >= 0 && n <= 1e100 ? n : raw
}
export function invalidField(t) {
  if (!isCount(t.rounds)) return ["rounds", "请输入正整数轮数，且请求次数需在安全整数范围内。"]
  if (t.patience !== undefined && !isCount(t.patience)) return ["patience", "无改进轮数需为正整数。"]
  if (t.min_delta !== undefined && typeof t.min_delta !== "number")
    return ["min_delta", "请输入非负的最小改进值，或留空。"]
}
export function policySummary(t, metric) {
  if (t.mode !== "review" || t.strategy !== "adaptive") return ""
  const invalid = invalidField(t)
  if (invalid) return invalid[1]
  if (t.rounds === 1) return "只评估第 1 轮，保留复核结论。"
  const first = metric || t.goal ? "先验收，再比较指标。" : "验收通过即结束。"
  const patience = t.patience ?? 3
  if (t.rounds <= patience) return first + "轮数上限会先于停滞条件生效。"
  const how = t.min_delta ? "累计改进不足 " + t.min_delta : "未超过历史最佳"
  return first + "连续 " + patience + " 轮" + how + "就停。"
}
export const strategyName = { adaptive: "自主迭代", optimize: "持续寻优", first: "达标即停" }
export const reasons = {
  goal: "通过验收并达到目标",
  accepted: "已通过验收",
  budget: "已用完设定轮次",
  stalled: "连续无显著改进",
  external: "外部操作待核对",
  blocked: "复核建议补充信息",
  confirmation: "等待人工确认",
  revision: "已完成本次修订",
  decision: "已人工裁定",
  direct: "单次执行完毕",
}
export const changes = {
  baseline: "建立基线",
  improved: "刷新基线",
  small_gain: "小幅改进",
  repeated: "重复或等价",
  no_gain: "未超越最佳",
}

// Plot only accepted measurements. Gaps in the candidate series remain gaps.
// Use actual versions, never allocate one node per requested round.
export function trajectory(run, current) {
  if (run.versions.length < 3 || !current?.iteration) return ""
  const measured = run.versions.filter((v) => v.ok && Number.isFinite(v.metric?.value))
  if (measured.length < 2) return ""
  const first = measured[0].metric
  const low = measured.reduce((n, v) => Math.min(n, v.metric.value), first.value)
  const high = measured.reduce((n, v) => Math.max(n, v.metric.value), first.value)
  const best = first.direction === "min" ? low : high
  const x = (v) => 8 + ((v.round - 1) / (run.versions.length - 1)) * 604
  const y = (n) => (high === low ? 35 : 62 - 54 * ((n - low) / (high - low)))
  let prior,
    line = "",
    history = "",
    incumbent = first.value,
    selected = ""
  for (const v of measured) {
    const value = v.metric.value
    const pos = x(v)
    const point = y(value)
    line += (prior?.round === v.round - 1 ? "L" : "M") + pos + " " + point
    incumbent = first.direction === "min" ? Math.min(incumbent, value) : Math.max(incumbent, value)
    history += prior ? "H" + pos + "V" + y(incumbent) : "M" + pos + " " + y(incumbent)
    if (v === current)
      selected = `<circle cx="${pos}" cy="${point}" r="5" fill="var(--blue)" stroke="white" stroke-width="2"/>`
    prior = v
  }
  const label = first.name + (first.direction === "min" ? " ↓" : " ↑")
  const progress = "首次通过 " + first.value + " → 最佳 " + best
  return `<div class="trajectory"><div><b>${esc(label)}</b><span>${esc(progress)}</span></div>
    <svg viewBox="0 0 620 70" role="img" aria-label="${esc(label + "。" + progress + "。蓝色为通过验收的候选值，绿色为截至该轮的最佳值。")}">
      <path d="M8 8H612M8 35H612M8 62H612" fill="none" stroke="var(--line)" stroke-dasharray="3 4"/>
      <path d="${line}" fill="none" stroke="#7999db" stroke-width="2" stroke-linejoin="round"/>
      <path d="${history}" fill="none" stroke="var(--green)" stroke-width="2" stroke-linejoin="round"/>
      ${selected}
    </svg><div class="trend-key"><span>第 1 轮</span><span><i></i>通过验收的候选　<i></i>截至当轮最佳</span><span>第 ${run.versions.length} 轮</span></div>
    </div>`
}

export function roundPicker(run, current) {
  if (!current || run.versions.length < 5) return ""
  return `<label class="round-picker">查看轮次<select id="round-picker">${run.versions.map((v) => opt(v.round, "第 " + v.round + " 轮" + (v.round === run.best && v.ok ? " · 推荐" : ""), current.round)).join("")}</select></label>`
}
