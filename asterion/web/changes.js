import { diffChars, diffLines } from "./jsdiff.js"
import { esc, icon } from "./ui.js"
import { jsonTokens } from "./output.js"

// Use the stored text, never JSON.parse(), innerText, or the highlighted presentation.
export function compareText(before, after) {
  if (before === after) return { same: true }
  const size = before.length + after.length
  if (size <= 32000) {
    const chunks = diffChars(before, after, { maxEditLength: 260, timeout: 35 })
    if (chunks) return { chunks, unit: "字符" }
  }
  if (size <= 80000 && (before.includes("\n") || after.includes("\n"))) {
    const chunks = diffLines(before, after, { maxEditLength: 120, timeout: 30 })
    if (chunks) return { chunks, unit: "行" }
  }
  return { same: false }
}

function renderPart(part, i, parts) {
  const value = part.value
  if (part.added || part.removed) {
    const tag = part.added ? "ins" : "del"
    const text = /^\s+$/u.test(value)
      ? value.replaceAll("\r", "␍").replaceAll("\n", "↵\n").replaceAll("\t", "⇥").replaceAll(" ", "·")
      : value
    return `<${tag}>${esc(text)}</${tag}>`
  }
  if (value.length < 320) return esc(value)
  const chars = Array.from(value)
  if (chars.length < 320) return esc(value)
  const start = i === 0 ? 0 : 100
  const end = i === parts.length - 1 ? 0 : 100
  return (
    esc(chars.slice(0, start).join("")) +
    `<span class="omitted">… 省略 ${chars.length - start - end} 个未改动字符 …</span>` +
    esc(chars.slice(chars.length - end).join(""))
  )
}

// Both sides have passed the server's strict JSON parser. Keep scalar lexemes
// exactly as written, including large integers. Decode keys only, for JSON Pointer.
function indexFields(text) {
  if (text.length > 40000) return null
  const tokens = jsonTokens(text)
  if (!tokens || tokens.length > 7000) return null
  const fields = new Map()
  let cursor = 0,
    budget = 160000
  function visit(path, depth) {
    budget -= path.length
    if (depth > 30 || budget < 0 || cursor >= tokens.length) return false
    const token = tokens[cursor++]
    const object = token === "{"
    if (!object && token !== "[") {
      fields.set(path, token)
      return true
    }
    fields.set(path, object ? "对象" : "数组")
    const end = object ? "}" : "]"
    let i = 0
    while (tokens[cursor] !== end) {
      if (i > 0 && tokens[cursor++] !== ",") return false
      let key = i
      if (object) {
        key = JSON.parse(tokens[cursor++]).replaceAll("~", "~0").replaceAll("/", "~1")
        if (tokens[cursor++] !== ":") return false
      }
      if (!visit(path + "/" + key, depth + 1)) return false
      i++
    }
    cursor++
    return true
  }
  return visit("", 0) && cursor === tokens.length ? fields : null
}

export function fieldChanges(a, b) {
  if (!a.checks?.[1]?.ok || !b.checks?.[1]?.ok) return ""
  const before = indexFields(a.output),
    after = indexFields(b.output)
  if (!before || !after) return ""
  const changed = [...new Set([...before.keys(), ...after.keys()])].filter(
    (k) => before.get(k) !== after.get(k)
  )
  if (!changed.length)
    return '<p class="diff-note"><strong>原文有差异，字段值相同。</strong>请核对缩进、键名写法或字段顺序。</p>'
  const cell = (val) => (val === undefined ? '<span class="hint">无此项</span>' : `<code>${esc(val)}</code>`)
  const rows = changed
    .slice(0, 24)
    .map(
      (key) =>
        `<tr><th scope="row"><code>${esc(key ? JSON.stringify(key).slice(1, -1) : "根节点")}</code></th><td>${cell(before.get(key))}</td><td>${cell(after.get(key))}</td></tr>`
    )
    .join("")
  return `<section class="field-diff"><h3>JSON 字段变化 · ${changed.length} 处</h3>
  <p class="hint">按路径比较原值，数组下标从 0 开始。${changed.length > 24 ? "仅列出前 24 处，完整结果见下方。" : ""}</p>
  <table class="matrix"><thead><tr><th>路径</th><th>第 ${a.round} 轮</th><th>第 ${b.round} 轮</th></tr></thead>
  <tbody>${rows}</tbody></table></section>`
}

export function changes(a, b, format = "text") {
  const result = compareText(a.output, b.output)
  const l = a.review?.verdicts ?? []
  const r = b.review?.verdicts ?? []
  const flipped = l.flatMap((x, i) =>
    typeof x === "boolean" && typeof r[i] === "boolean" && x !== r[i] ? [i + 1] : []
  )
  const verdict = flipped.length ? `第 ${flipped.join("、")} 项原始复核结论不同。` : ""
  if (result.same) return `<p class="diff-note"><strong>两轮成品逐字相同。</strong>${verdict}</p>`
  const fields = format === "json" ? fieldChanges(a, b) : ""
  if (!result.chunks)
    return (
      fields +
      `<p class="diff-note"><strong>两轮成品不同。</strong>${verdict}超出快速对比范围，请查看下方两个版本。</p>`
    )
  const { chunks, unit } = result
  const count = (prop) => chunks.reduce((n, p) => n + (p[prop] ? p.count : 0), 0)
  const length = a.output.length + b.output.length
  return (
    fields +
    `<details class="text-diff" ${!fields && length <= 3600 ? "open" : ""}>
    <summary>${icon("right", 15)}<span>原文改动</span><span class="removed">删除 ${count("removed")} ${unit}</span><span class="added">新增 ${count("added")} ${unit}</span></summary>
    <pre tabindex="0" aria-label="原文增删对比">${chunks.map(renderPart).join("")}</pre>
    ${chunks.some((p) => (p.added || p.removed) && /^\s+$/u.test(p.value)) ? '<p class="hint">空白改动中 · 代表空格，↵ 代表换行，␍ 代表回车，⇥ 代表制表符。</p>' : ""}
    ${verdict ? `<p class="hint">${verdict}</p>` : ""}
  </details>`
  )
}
