import { $, esc, icon } from "./ui.js"

const maxFields = 48
const maxSelected = 24
const charLimit = 120000
const forbidden = /[\p{Cc}\p{Cf}\p{Cs}\p{Zl}\p{Zp}]/u
const pointer = (key) => "/" + key.replaceAll("~", "~0").replaceAll("/", "~1")
function validPointer(path) {
  return /^\/(?:[^~/]|~[01])*$/u.test(path) && [...path].length <= 350 && !forbidden.test(path)
}
function fieldType(value) {
  if (typeof value === "string") return "字符串 · 当前 " + [...value].length + " 字"
  if (value === null) return "空值"
  if (Array.isArray(value)) return "数组"
  return { object: "对象", number: "数值", boolean: "布尔值" }[typeof value]
}
function fieldRow(key, value, path) {
  const name = esc(JSON.stringify(key))
  const id = esc(path)
  return `<div class="revision-field" data-revision-field="${id}">
    <div class="revision-field-name"><code>${name}</code><span>${fieldType(value)}</span></div>
    <label class="revision-keep"><input type="checkbox" data-revision-preserve="${id}" aria-label="${name} 保持原值">保持原值</label>
    ${
      typeof value === "string"
        ? `<label class="revision-limit">最多字数<input type="text" inputmode="numeric" pattern="[0-9]+" placeholder="不限" data-revision-max-chars="${id}" aria-label="${name} 最多字数"></label>`
        : '<span class="revision-limit-unavailable">仅字符串可限制字数</span>'
    }
  </div>`
}

export function revisionFields(task, version) {
  if (task?.format !== "json" || typeof version?.output !== "string") return ""
  if (version.checks?.some((check) => check.name === "JSON 格式" && !check.ok)) return ""
  let fields
  try {
    fields = JSON.parse(version.output)
  } catch {
    return ""
  }
  if (!fields || typeof fields !== "object" || Array.isArray(fields)) return ""
  const rows = []
  let invalid = 0
  let omitted = 0
  for (const [key, value] of Object.entries(fields)) {
    const path = pointer(key)
    if (!validPointer(path)) invalid++
    else if (rows.length < maxFields) rows.push(fieldRow(key, value, path))
    else omitted++
  }
  const more = omitted ? `仅显示前 ${maxFields} 个可选字段，另有 ${omitted} 个未列出。` : ""
  const skipped = invalid ? `有 ${invalid} 个字段因名称含不可用字符或路径过长而跳过。` : ""
  return `<details id="revision-fields" class="revision-fields">
    <summary>${icon("right", 15)}<span>字段约束（可选）</span><small>${rows.length} 个可选字段</small></summary>
    <div class="revision-fields-body">
      <p class="revision-fields-note">保持原值、限制字数各最多 ${maxSelected} 项，同一字段只选一种。</p>
      ${more || skipped ? `<p class="revision-fields-note">${more}${skipped}</p>` : ""}
      ${rows.length ? `<div class="revision-fields-list" role="group" aria-label="顶层字段">${rows.join("")}</div>` : '<p class="revision-fields-note">当前 JSON 对象没有可选字段。</p>'}
    </div>
  </details>`
}

function invalidField(root, control, message) {
  root.open = true
  control?.focus()
  throw Error(message)
}

export function readRevisionFields() {
  const root = $("revision-fields")
  const preserve = []
  const max_chars = {}
  const selected = new Set()
  if (!root) return { preserve, max_chars }
  for (const row of root.querySelectorAll("[data-revision-field]")) {
    const path = row.dataset.revisionField
    const keep = row.querySelector("[data-revision-preserve]")
    const limit = row.querySelector("[data-revision-max-chars]")
    const value = limit?.value ?? ""
    if (!keep?.checked && !value) continue
    const control = keep?.checked ? keep : limit
    if (!validPointer(path) || selected.has(path))
      invalidField(root, control, "字段路径无效或重复，请重新打开修订窗口。")
    selected.add(path)
    if (keep?.checked) {
      if (value) invalidField(root, limit, "同一字段不能同时保持原值和限制字数，请取消其中一项。")
      preserve.push(path)
      if (preserve.length > maxSelected) invalidField(root, keep, `保持原值最多选择 ${maxSelected} 个字段。`)
    } else {
      const count = Number(value)
      if (!/^[0-9]+$/.test(value) || !Number.isInteger(count) || count < 1 || count > charLimit)
        invalidField(root, limit, `最多字数须填写 1–${charLimit} 之间的正整数，留空表示不限。`)
      max_chars[path] = count
      if (Object.keys(max_chars).length > maxSelected)
        invalidField(root, limit, `最多字数限制最多可用于 ${maxSelected} 个字段。`)
    }
  }
  return { preserve, max_chars }
}
