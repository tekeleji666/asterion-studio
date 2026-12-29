import { $, api, esc, icon, btn, close, fail, clearError, state, toast, modalToken } from "./ui.js"
import {
  showEditor,
  editorInput,
  editorActions,
  importFile,
  attach,
  leaveFocus,
  protectDraft,
  syncModel,
} from "./editor.js"
import { configActions, configInput } from "./config.js"
import { showLibrary, libraryInput, libraryActions, importNote, protectNoteDraft } from "./library.js"
import { showRun, running, resultActions } from "./result.js"
import { protectHandoffDraft, handoffRecovery } from "./handoff.js"

const links = { editor: "工作台", tasks: "任务库", runs: "运行记录", notes: "经验库" }
function header() {
  $("mast").innerHTML = `<div class="bar">
 <a href="#editor" class="brand" aria-label="星枢 Asterion Studio"><img width="33" height="33" alt="" src="/assets/mark.svg"><span>Asterion</span><span class="edition">Studio</span></a>
 <nav aria-label="主导航">${Object.entries(links)
   .map(([key, name]) => `<a href="#${key}" ${state.page === key ? 'aria-current="page"' : ""}>${name}</a>`)
   .join("")}</nav>
 <div class="utilities">${btn("guide", "使用指南", "book", "bare")}<button type="button" class="btn api" data-act="config">${icon("plug", 16)}API 配置<span class="signal ${state.settings.ready ? "on" : ""}" aria-label="${state.settings.ready ? "已配置" : "未配置"}"></span></button></div>
 </div>`
}
let refresh = 0
async function settings() {
  const current = ++refresh
  const previous = state.settings
  const config = await api("settings")
  if (current !== refresh || previous !== state.settings) return
  state.settings = config
  header()
  syncModel()
}
let timer,
  rendered = -1,
  polling = -1,
  failures = 0
async function render() {
  const seq = ++state.routeEpoch
  const isCurrent = () => seq === state.routeEpoch
  clearTimeout(timer)
  failures = 0
  if ($("sheet").open) close()
  leaveFocus()
  const parts = location.hash.slice(1).split("/")
  state.page = Object.hasOwn(links, parts[0]) ? parts[0] : "editor"
  state.uid = state.page === "runs" && /^[a-f0-9]{32}$/.test(parts[1]) ? parts[1] : ""
  state.data = []
  document.title = links[state.page] + " · 星枢 Asterion Studio"
  header()
  $("content").innerHTML = '<p class="wait" role="status">正在读取工作区…</p>'
  window.scrollTo(0, 0)
  try {
    if (!state.extensions) {
      const capabilities = await api("extensions")
      if (!isCurrent()) return
      state.extensions = capabilities.extensions
      state.externalExecutors = capabilities.external_executors === true
    }
    if (state.page === "editor") showEditor()
    else if (state.uid) await showRun(state.uid, false, isCurrent)
    else await showLibrary(state.page, false, isCurrent)
  } catch (e) {
    if (isCurrent())
      $("content").innerHTML =
        `<div class="empty"><p>${esc(e.message)}</p>${btn("refresh", "重新加载", "retry")}</div>${state.uid ? handoffRecovery(state.uid) : ""}`
  } finally {
    if (isCurrent()) {
      rendered = seq
      poll()
    }
  }
}
function poll() {
  clearTimeout(timer)
  const seq = state.routeEpoch
  if (state.page !== "runs" || rendered !== seq || polling === seq) return
  const isCurrent = () => state.routeEpoch === seq
  const active = state.uid
    ? running()
    : state.data.some((x) => x.status === "running" || (state.externalExecutors && x.status === "waiting"))
  const delay = failures ? Math.min(1500 * 2 ** failures, 12000) : active ? 1150 : 4000
  timer = setTimeout(async () => {
    if (!isCurrent()) return
    if (document.hidden) return poll()
    polling = seq
    try {
      if (state.uid) await showRun(state.uid, true, isCurrent)
      else await showLibrary("runs", true, isCurrent)
      if (isCurrent()) failures = 0
    } catch {
      if (isCurrent()) {
        if (!failures) toast("自动刷新暂时失败，稍后将自动重试。")
        failures++
      }
    } finally {
      if (polling === seq) polling = -1
      if (isCurrent()) poll()
    }
  }, delay)
}
const actions = {
  close,
  refresh: render,
  ...editorActions,
  ...configActions,
  ...libraryActions,
  ...resultActions,
}
const locks = new Set()
async function invoke(act, id, el) {
  if (locks.has(act) || el?.disabled || !Object.hasOwn(actions, act)) return
  clearError()
  const seq = state.routeEpoch
  const dialog = modalToken()
  locks.add(act)
  try {
    const work = actions[act](id)
    if (work?.then) {
      if (el) {
        el.disabled = true
        el.setAttribute("aria-busy", "true")
      }
      await work
    }
  } catch (e) {
    if (seq === state.routeEpoch && dialog === modalToken()) fail(e)
  } finally {
    locks.delete(act)
    if (el?.hasAttribute("aria-busy")) {
      el.disabled = false
      el.removeAttribute("aria-busy")
    }
  }
}
document.addEventListener("click", (e) => {
  const b = e.target.closest("[data-act]")
  if (b) invoke(b.dataset.act, b.dataset.id, b)
  if (e.target.closest(".skip")) {
    e.preventDefault()
    $("content").focus()
  }
})
document.addEventListener("input", (e) => {
  editorInput(e)
  libraryInput(e)
  if (e.target.closest(".config-grid")) configInput()
})
$("sheet").addEventListener("cancel", (e) => {
  e.preventDefault()
  close()
})
document.addEventListener("keydown", (e) => {
  if ($("sheet").open || e.isComposing || state.page !== "editor") return
  if (e.key === "Escape") leaveFocus()
  if (!(e.metaKey || e.ctrlKey) || e.altKey) return
  const action = e.key.toLowerCase() === "s" ? "save" : e.key === "Enter" ? "run" : ""
  if (action) {
    e.preventDefault()
    if (!e.repeat) invoke(action)
  }
})
$("note-file").addEventListener("change", (e) => {
  importNote(e.target.files[0]).catch(fail)
  e.target.value = ""
})
$("package-file").addEventListener("change", (e) => {
  importFile(e.target.files[0]).catch(fail)
  e.target.value = ""
})
$("sources").addEventListener("change", (e) => {
  attach([...e.target.files]).catch(fail)
  e.target.value = ""
})
function dragging(e) {
  return state.page === "editor" && !$("sheet").open && e.dataTransfer.types.includes("Files")
}
window.addEventListener("dragover", (e) => {
  if (!e.dataTransfer.types.includes("Files")) return
  e.preventDefault()
  if (dragging(e)) {
    const zip = [...e.dataTransfer.items].some((x) => x.type.includes("zip"))
    $("drop").textContent = zip ? "松开以导入任务包" : "松开以添加材料"
    $("drop").hidden = false
  }
})
window.addEventListener("dragleave", (e) => {
  if (!e.relatedTarget) $("drop").hidden = true
})
window.addEventListener("drop", (e) => {
  if (!e.dataTransfer.types.includes("Files")) return
  e.preventDefault()
  $("drop").hidden = true
  if (!dragging(e)) return
  const files = [...e.dataTransfer.files]
  const task = files.length === 1 && /\.zip$/i.test(files[0].name)
  ;(task ? importFile(files[0]) : attach(files)).catch(fail)
})
window.addEventListener("hashchange", render)
window.addEventListener("connection-change", () => {
  header()
  syncModel()
})
window.addEventListener("watch-handoff", poll)
window.addEventListener("beforeunload", protectDraft)
window.addEventListener("beforeunload", protectHandoffDraft)
window.addEventListener("beforeunload", protectNoteDraft)
document.addEventListener("visibilitychange", () => {
  if (!document.hidden && !$("sheet").open) {
    settings().catch(fail)
    poll()
  }
})
render()
settings().catch(fail)
