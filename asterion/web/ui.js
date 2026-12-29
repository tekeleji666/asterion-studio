// All user-controlled text, filenames and model output pass through esc or textContent.
export const $ = (id) => document.getElementById(id)
export const esc = (t) =>
  String(t ?? "").replace(
    /[&<>"']/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]
  )
const paths = {
  plus: "M12 4v16M4 12h16",
  minus: "M4 12h16",
  close: "M5 5l14 14M19 5 5 19",
  check: "M4 12l5 5 11-11",
  add: "M14 3H5v18h14V8l-5-5zm0 0v6h5M8 14h7m-3.5-3.5v7",
  sheet: "M14 2H5v20h14V7l-5-5ZM14 2v6h5M8 12h8m-8 4h5",
  stack: "M3 7l9-4 9 4-9 4zm0 5 9 4 9-4M3 17l9 4 9-4",
  edit: "M13 4H4v16h16v-9M9 15l4-1 9-9-3-3-9 9z",
  pencil: "M17 3l4 4-13 13-5 1 1-5zM14 6l4 4",
  link: "M8 14l8-8m-5 1 2-2a4.3 4.3 0 0 1 6 6l-3 3m-3 3-2 2a4.3 4.3 0 0 1-6-6l3-3",
  folder: "M2 19V5h7l2 2h10v12H2ZM2 10h19",
  gear: "M4 6h9m5 0h2M4 12h3m5 0h8M4 18h10m5 0h1M18 6a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0ZM12 12a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0ZM19 18a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0Z",
  book: "M12 6Q8 3 2 5v14q5-2 10 1 5-3 10-1V5q-6-2-10 1v14",
  bookmark: "M5 3h14v18l-7-4-7 4z",
  timer: "M3 12a9 9 0 1 1 2 6M2.5 5v7H8M12 7v5l4 2",
  plug: "M9 7l8 8m-5-5 6-6m-2 9 5-5M6 10l-2 2a5.7 5.7 0 0 0 8 8l2-2M3 22l2.5-2.5M5 9l10 10",
  key: "M14 13a6 6 0 1 0-3-3L2 19v3h4v-3h3v-2h1zm2-7h.1",
  import: "M12 3v12m-5-5 5 5 5-5M3 15v5h18v-5",
  export: "M12 15V3m-5 5 5-5 5 5M3 15v5h18v-5",
  box: "M3 7l9-4 9 4v10l-9 4-9-4zM3 7l9 4 9-4m-9 4v10M7.5 5l9 4",
  save: "M3 3h14l4 4v14H3zM7 3v6h9V3M7 21v-8h10v8",
  play: "M6 4l14 8-14 8Z",
  stop: "M5 5h14v14H5z",
  file: "M20 11 11 20a6 6 0 0 1-8-8l9-9a4.2 4.2 0 0 1 6 6l-9 9a2.1 2.1 0 0 1-3-3l8-8",
  arrow: "M4 12h16M13 5l7 7-7 7",
  back: "M20 12H4m7 7-7-7 7-7",
  down: "M6 9l6 6 6-6",
  right: "M9 6l6 6-6 6",
  enter: "M20 5v10H4m5-5-5 5 5 5",
  view: "M2 12Q12 -3 22 12 12 27 2 12ZM15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0Z",
  hidden: "M3 3l18 18M10 5q7-1 12 7l-3 4M6 7l-4 5q7 10 14 6",
  copy: "M8 8h13v13H8ZM3 15V3h12",
  trash: "M3 6h18M9 6V3h6v3M5 6l1 15h12l1-15M10 10v7m4-7v7",
  search: "M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0zm-2 5 6 6",
  list: "M3 6l1.5 1.5L7 5m3 1h11m-18 6 1.5 1.5L7 11m3 1h11M3 18l1.5 1.5L7 17m3 1h11",
  expand: "M3 9V3h6m6 0h6v6m0 6v6h-6m-6 0H3v-6",
  collapse: "M9 3v6H3m18 0h-6V3m0 18v-6h6M3 15h6v6",
  retry: "M20 8a9 9 0 1 0 .5 7M21 3v6h-6",
  info: "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0ZM12 16v-5m0-3v-.2",
  braces: "M8 3H6v7l-3 2 3 2v7h2M16 3h2v7l3 2-3 2v7h-2",
  filter: "M4 5h16l-6 8v6l-4 2v-8z",
  warn: "M12 3 2 21h20ZM12 10v4m0 3v.1",
  slash: "m15 3-6 18",
  smallplus: "M12 7v10M7 12h10",
}
export const icon = (id, size = 17) =>
  `<svg viewBox="0 0 24 24" aria-hidden="true" width="${size}" height="${size}" fill="${["play", "stop"].includes(id) ? "currentColor" : "none"}" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round" stroke-linecap="round"><path d="${paths[id] || paths.info}"/></svg>`
export const btn = (act, label, i = "", cls = "", v = "") =>
  `<button type="button" data-act="${act}" data-id="${esc(v)}" class="btn ${cls}">${i ? icon(i) : ""}${esc(label)}</button>`
export const ib = (act, label, i, v = "", cls = "") =>
  `<button type="button" data-act="${act}" data-id="${esc(v)}" title="${esc(label)}" aria-label="${esc(label)}" class="icon ${cls}">${icon(i)}</button>`
export const opt = (key, label, chosen) =>
  `<option value="${esc(key)}" ${String(key) === String(chosen) ? "selected" : ""}>${esc(label)}</option>`
export const formats = { markdown: "Markdown", text: "纯文本", json: "JSON" }
export const protocols = { chat: "Chat Completions", responses: "Responses", messages: "Anthropic Messages" }
export const states = {
  running: "运行中",
  waiting: "等待答复",
  cancelled: "已停止",
  interrupted: "已中断",
  completed: "已完成",
  failed: "运行失败",
  needs_review: "待检查",
}
export const fmt = (n) => new Intl.NumberFormat("zh-CN").format(n)
export const date = (n) =>
  new Intl.DateTimeFormat("zh-CN", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).format(n)
export const time = (n) =>
  new Intl.DateTimeFormat("zh-CN", {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  }).format(n)
export const tag = (status) => `<span class="status ${esc(status)}">${esc(states[status] || status)}</span>`
export async function api(path, method = "GET", body = null, headers = {}, binary = false) {
  const opts = { method, headers: { "X-Asterion": "1", ...headers }, cache: "no-store", redirect: "error" }
  if (body !== null) {
    if (body instanceof File) opts.body = body
    else {
      opts.headers["Content-Type"] = "application/json"
      opts.body = JSON.stringify(body)
    }
  }
  let response
  try {
    response = await fetch("/api/" + path, opts)
  } catch {
    throw Error("无法连接工作区。请检查本机服务是否已启动。")
  }
  if (!response.ok) {
    const error = await response.json().catch(() => ({}))
    throw Error(typeof error.detail === "string" ? error.detail : "操作未完成，请刷新后重试。")
  }
  return binary ? await response.blob() : await response.json()
}
export function download(blob, name) {
  const a = document.createElement("a")
  const safe = name.replace(/[<>:"/\\|?*\x00-\x1f]/g, "_").replace(/^[. ]+/, "")
  a.download = safe
  a.href = URL.createObjectURL(blob)
  a.click()
  setTimeout(() => URL.revokeObjectURL(a.href), 5000)
}
export const state = { settings: {}, page: "editor", data: [], busy: false, routeEpoch: 0 }
let modalId = 0
let closeGuard
export const modalToken = () => modalId
export const isCurrentModal = (token) => modalId === token && $("sheet").open
export function guardModalClose(token, guard) {
  if (isCurrentModal(token)) closeGuard = guard
}
export function modal(title, html, actions = "", wide = false) {
  clearToast()
  modalId++
  closeGuard = null
  const box = $("sheet")
  box.className = wide ? "wide" : ""
  box.innerHTML = `<div class="dialog-top"><h2 id="dialog-title">${esc(title)}</h2>${ib("close", "关闭", "close")}</div><div class="dialog-main">${html}</div><div id="message" role="alert" hidden></div>${actions ? `<div class="dialog-actions">${actions}</div>` : ""}`
  if (!box.open) box.showModal()
  else box.querySelector(".dialog-main").scrollTop = 0
}
export function close() {
  if ($("sheet").open && closeGuard && !closeGuard()) return false
  modalId++
  closeGuard = null
  $("sheet").close()
  $("sheet").replaceChildren()
  return true
}
let timer
export function clearToast() {
  clearTimeout(timer)
  $("notice").className = ""
}
export function toast(s, error = false) {
  clearTimeout(timer)
  if (error && $("sheet").open) {
    $("message").hidden = false
    $("message").textContent = s
    return
  }
  const el = $("notice")
  el.textContent = s
  el.className = error ? "alert show" : "show"
  timer = setTimeout(() => {
    el.className = ""
  }, 3600)
}
export function fail(err) {
  toast(err.message || String(err), true)
}
export function clearError() {
  if ($("message")) $("message").hidden = true
}
export function heading(title, action, count = "") {
  return `<div class="page-title"><h1>${esc(title)}${count !== "" ? `<small>${count}</small>` : ""}</h1><div class="row wrap">${action}</div></div>`
}
