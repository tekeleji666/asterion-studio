import {
  $,
  api,
  btn,
  ib,
  esc,
  icon,
  heading,
  modal,
  close,
  toast,
  formats,
  download,
  state,
  date,
  tag,
  modalToken,
  isCurrentModal,
  guardModalClose,
} from "./ui.js"
import { addMaterial, detached, replace, memoryQuery } from "./editor.js"
import { hasHandoffDrafts, forgetHandoffDrafts } from "./handoff.js"

const pages = {
  tasks: {
    title: "任务库",
    noun: "任务",
    empty: "保存常用的说明、材料和验收标准，随时打开继续编辑。",
    cta: "新建任务",
    act: "new",
    glyph: "sheet",
  },
  runs: {
    title: "运行记录",
    noun: "运行记录",
    empty: "运行任务后，在这里查看各轮结果、检查记录和模型用量。",
    cta: "打开工作台",
    act: "editor",
    glyph: "timer",
  },
  notes: {
    title: "经验库",
    noun: "经验",
    empty: "记下可复用的要求或复核意见，在写任务时按需引用。",
    cta: "添加经验",
    act: "new-note",
    glyph: "bookmark",
  },
}
const mode = (t) => (t === "direct" ? "直接生成" : "迭代复核")
let noteSession = null
let listRead = 0
function itemRow(r, kind) {
  const isTask = kind === "tasks",
    isRun = kind === "runs"
  const act = isTask ? "open-task" : isRun ? "open-run" : "edit-note"
  const desc = isTask
    ? `${mode(r.mode)}　·　${formats[r.format]}　·　${r.files} 份材料`
    : isRun
      ? !state.externalExecutors && r.engine && r.engine !== "api"
        ? "历史记录　·　" + r.rounds + " 轮"
        : r.engine === "manual"
          ? "逐步交接　·　" + r.rounds + " 轮"
          : r.engine === "local"
            ? r.model + "　·　本机求解　·　" + r.rounds + " 轮"
            : r.model + "　·　" + r.requests + " 次请求"
      : r.excerpt
  return `<li class="item">
 <button class="item-link" type="button" data-act="${act}" data-id="${r.id}">
  <span class="item-ico">${icon(pages[kind].glyph, 20)}</span><span class="item-body"><strong class="truncate">${esc(r.title)}</strong><span class="truncate">${esc(desc)}</span></span>
 </button>
 <div class="item-controls">
 ${isRun ? tag(r.status) : ""}
 <time title="${esc(new Date(r.updated).toLocaleString())}">${date(r.updated)}</time>
 ${isTask ? ib("duplicate", "复制到工作台", "copy", r.id) : !isRun ? btn("reference", "引用", "", "bare small blue", r.id) : ""}
 ${r.status === "running" ? ib("open-run", "查看运行", "right", r.id) : ib("delete", "删除" + pages[kind].noun, "trash", r.id)}
 </div></li>`
}
export function filterList() {
  if (!$("results")) return
  const term = $("query").value.trim().toLowerCase()
  const show = state.data.filter((r) =>
    (r.title + " " + (r.excerpt || r.model || "")).toLowerCase().includes(term)
  )
  $("results").innerHTML = show.length
    ? show.map((r) => itemRow(r, state.page)).join("")
    : '<li class="wait">没有匹配的记录，请尝试其他关键词。</li>'
}
export async function showLibrary(kind, refresh = false, isCurrent = null) {
  const seq = state.routeEpoch
  const read = ++listRead
  const data = await api(kind === "runs" ? "runs" : "library/" + kind)
  if (
    read !== listRead ||
    state.page !== kind ||
    state.uid ||
    seq !== state.routeEpoch ||
    (isCurrent && !isCurrent())
  )
    return
  if (refresh && document.querySelector(".collection") && JSON.stringify(data) === JSON.stringify(state.data))
    return
  state.data = data
  if (refresh && $("results") && data.length) {
    const old = $("results").querySelector(":focus")
    filterList()
    if (old)
      $("results")
        .querySelector(`[data-act="${old.dataset.act}"][data-id="${old.dataset.id}"]`)
        ?.focus({ preventScroll: true })
    if (document.querySelector(".page-title small"))
      document.querySelector(".page-title small").textContent = data.length
    return
  }
  const page = pages[kind]
  const mainAction = btn(page.act, page.cta, kind === "runs" ? "arrow" : "plus", "primary")
  const actions =
    (kind === "tasks"
      ? btn("import", "导入任务", "import")
      : kind === "notes"
        ? btn("import-note", "导入经验", "import")
        : "") + (data.length ? mainAction : "")
  $("content").innerHTML = `<div class="collection">${heading(page.title, actions, data.length || "")}
 ${
   data.length
     ? `<div class="search"><label>${icon("search", 17)}<input id="query" placeholder="搜索${page.noun}" aria-label="搜索${page.noun}" autocomplete="off" type="search"></label><span>${kind === "runs" ? "按开始时间排序" : "按最近修改排序"}</span></div>
 <ul id="results" class="list"></ul>`
     : `<section class="empty"><span class="glyph">${icon(page.glyph, 34)}</span>
 <h2>还没有${page.noun}</h2><p>${page.empty}</p>${mainAction}</section>`
 }</div>`
  filterList()
}
function remove(id) {
  const kind = state.page,
    r = state.data.find((x) => x.id === id)
  if (!r) return
  modal(
    "删除" + pages[kind].noun + "？",
    `<p>将永久删除「${esc(r.title)}」。${kind === "runs" ? "本次的输入、各轮结果和事件也会一起移除。" : "已保存的其他记录会保留自己的内容。"}${kind === "runs" && hasHandoffDrafts(id) ? " 当前页面保留的未提交答复也会丢弃。" : ""}</p>`,
    btn("close", "取消") + btn("really-delete", "确认删除", "", "danger", id)
  )
}
async function reallyDelete(id) {
  const kind = state.page,
    r = state.data.find((x) => x.id === id)
  if (!r) return
  const path = kind === "runs" ? "runs/" + id : "library/" + kind + "/" + id + "?revision=" + r.revision
  const token = modalToken()
  const seq = state.routeEpoch
  await api(path, "DELETE")
  if (kind === "tasks") detached(id)
  if (kind === "runs") forgetHandoffDrafts(id)
  if (isCurrentModal(token)) close()
  if (seq === state.routeEpoch && state.page === kind) {
    toast("已删除" + pages[kind].noun)
    await showLibrary(kind)
  }
}
const noteFields = () => ({ title: $("note-title").value, text: $("note-text").value })
function noteChanged(session) {
  const { title, text } = noteFields()
  return title !== session.baseline.title || text !== session.baseline.text
}
export function protectNoteDraft(event) {
  if (
    !noteSession ||
    !isCurrentModal(noteSession.token) ||
    (!noteSession.saving && !noteChanged(noteSession))
  )
    return
  event.preventDefault()
  event.returnValue = ""
}
export function noteEditor(data = {}, doc = null) {
  modal(
    doc ? "编辑经验" : "添加经验",
    `
 <div class="stack"><label>名称<input id="note-title" value="${esc(data.title)}" maxlength="120" placeholder="给这条经验起个名字"></label>
 <label>内容<textarea id="note-text" rows="9" maxlength="12000" placeholder="写下下一次仍然有用的原则、限制或方法"></textarea></label></div>
 ${data.evidence ? `<button type="button" class="btn bare small blue" id="append-evidence">${icon("plus", 16)}附上人工裁定依据</button>` : ""}
 ${data.candidate ? `<button type="button" class="btn bare small blue" id="append-result">${icon("plus", 16)}附上本轮结果原文</button>` : ""}
 ${doc ? '<div id="skill-history"></div>' : ""}
 <p class="hint">手动引用会复制到任务材料。开启自动检索后，匹配的内容会在确认页列出。</p>`,
    (doc ? btn("download-skill", "导出 SKILL.md", "import", "bare small align-left") : "") +
      btn("close", "取消") +
      btn("save-note", "保存经验", "save", "primary")
  )
  $("note-text").value = data.text || ""
  const session = { doc, token: modalToken(), baseline: noteFields(), saving: false }
  noteSession = session
  if (doc)
    api("skills/" + doc.id + "/history")
      .then((rows) => {
        if (!isCurrentModal(session.token) || !rows.length) return
        $("skill-history").innerHTML =
          `<p class="hint">自动提炼历史 · 手动保存后会保留你的修改，后续提炼不会覆盖。</p>` +
          rows
            .map(
              (r) =>
                `<details><summary>${icon("right", 14)}第 ${r.revision} 版 · ${date(r.updated)}</summary><pre>${esc(r.doc.text)}</pre></details>`
            )
            .join("")
      })
      .catch(() => {
        if (isCurrentModal(session.token)) $("skill-history").textContent = "经验历史暂时无法读取。"
      })
  guardModalClose(session.token, () => {
    if (session.saving) {
      toast("正在保存经验，请稍候。", true)
      return false
    }
    return !noteChanged(session) || window.confirm("经验还有未保存的更改。确认关闭？")
  })
  for (const [id, value] of [
    ["append-result", data.candidate],
    ["append-evidence", data.evidence],
  ]) {
    if (!$(id)) continue
    $(id).onclick = () => {
      const area = $("note-text"),
        text = [area.value.trim(), value].filter(Boolean).join("\n\n")
      if ([...text].length > 12000) {
        toast("合计超过 12,000 字，请只粘贴需要保留的片段。", true)
        return
      }
      area.value = text
      $(id).remove()
      area.focus()
      area.setSelectionRange(text.length, text.length)
      area.scrollTop = area.scrollHeight
    }
  }
  if (!data.title) $("note-title").focus()
}
async function saveNote() {
  const session = noteSession
  if (!session || !isCurrentModal(session.token) || session.saving) return
  const captured = noteFields()
  const body = { title: captured.title.trim(), text: captured.text.trim() }
  if (!body.title || !body.text) throw Error("请填写经验名称和内容。")
  const doc = session.doc
  const suffix = doc ? "/" + doc.id + "?revision=" + doc.revision : ""
  session.saving = true
  let saved
  try {
    saved = await api("library/notes" + suffix, doc ? "PUT" : "POST", body)
  } finally {
    session.saving = false
  }
  if (isCurrentModal(session.token)) {
    session.doc = saved
    session.baseline = captured
    if (noteChanged(session)) {
      $("dialog-title").textContent = "编辑经验"
      toast("已保存提交时的内容。此后输入的更改尚未保存，请再次保存。", true)
    } else {
      close()
      toast("已保存到经验库")
    }
  }
  if (state.page === "notes") await showLibrary("notes")
}
const sameView = () => {
  const seq = state.routeEpoch
  const token = modalToken()
  return () => seq === state.routeEpoch && token === modalToken()
}
export async function importNote(file) {
  if (!file) return
  if (file.size > 1500000) throw Error("经验文件不能超过 1.5 MB。")
  const isCurrent = sameView()
  try {
    const note = await api("memory/import?filename=" + encodeURIComponent(file.name), "POST", file)
    if (isCurrent()) noteEditor(note)
  } catch (error) {
    if (isCurrent()) throw error
  }
}
let selectable = []
function filterNotes() {
  const text = $("note-query").value.trim().toLowerCase()
  const filtered = selectable.filter((r) => (r.title + " " + r.excerpt).toLowerCase().includes(text))
  $("choices").innerHTML =
    filtered
      .map(
        (r) => `<button class="note-choice" type="button" data-act="reference" data-id="${r.id}">
  <span class="item-body"><strong class="truncate">${esc(r.title)}</strong><span class="truncate">${esc(r.excerpt)}</span>${r.match ? `<span class="match-terms truncate">匹配词　${esc(r.match.terms.join(" · "))}</span>` : ""}</span>${icon("plus")}</button>`
      )
      .join("") || '<p class="wait">没有匹配的经验。</p>'
}
async function pickNote() {
  const isCurrent = sameView()
  const query = memoryQuery().trim()
  const [notes, hits] = await Promise.all([
    api("library/notes"),
    query ? api("memory/suggest", "POST", query) : [],
  ])
  if (state.page !== "editor" || !isCurrent()) return
  const found = new Map(hits.map((h) => [h.id, h]))
  selectable = notes
    .map((r) => ({ ...r, match: found.get(r.id) }))
    .sort((a, b) => (b.match?.score ?? -1) - (a.match?.score ?? -1))
  if (!selectable.length) {
    modal(
      "引用经验",
      "<p>经验库还是空的。可导入 Markdown、TXT 或技能 ZIP。压缩包只读取 SKILL.md 和 references 下的 Markdown、TXT，确认后保存。</p>",
      btn("close", "返回") +
        btn("import-note", "导入经验", "import") +
        btn("new-note", "添加经验", "plus", "primary")
    )
    return
  }
  modal(
    "引用经验",
    `${hits.length ? `<p class="hint">已根据当前任务在本机找到 ${hits.length} 条相关经验，优先显示匹配项。</p>` : ""}<input id="note-query" type="search" placeholder="搜索名称或摘要" aria-label="搜索经验"><div id="choices"></div><p class="hint">点击后才会加入材料。使用 API 运行时，材料会发给所选服务商。</p>`
  )
  filterNotes()
  $("note-query").focus()
}
async function reference(id) {
  const isCurrent = sameView()
  const { data } = await api("library/notes/" + id)
  if (!isCurrent()) return
  const clean = [...data.title.replace(/[<>:"/\\|?*\x00-\x1f\x7f\p{Cf}]/gu, "_")].slice(0, 78).join("")
  addMaterial([{ name: `经验-${clean}.md`, text: data.text }])
  close()
  if (state.page !== "editor") location.hash = "editor"
  toast("已添加到任务材料")
}
async function openTask(id, copy) {
  const isCurrent = sameView()
  const doc = await api("library/tasks/" + id)
  if (!isCurrent()) return
  if (copy) doc.data.title = [...doc.data.title].slice(0, 115).join("") + " 副本"
  replace(doc.data, copy ? null : doc)
}
export function libraryInput(e) {
  if (e.target.id === "query") filterList()
  if (e.target.id === "note-query") filterNotes()
}
export const libraryActions = {
  "download-skill": () => {
    const { title, text } = noteFields()
    if (!title.trim() || !text.trim()) throw Error("请输入完整名称和内容。")
    download(
      new Blob(["---\nname: " + title.trim() + "\n---\n\n" + text.trim() + "\n"], {
        type: "text/markdown;charset=utf-8",
      }),
      "SKILL.md"
    )
  },
  "open-task": (id) => openTask(id, false),
  duplicate: (id) => openTask(id, true),
  "open-run": (id) => {
    location.hash = "runs/" + id
  },
  editor: () => {
    location.hash = "editor"
  },
  "new-note": () => noteEditor(),
  "import-note": () => $("note-file").click(),
  "edit-note": async (id) => {
    const isCurrent = sameView()
    const d = await api("library/notes/" + id)
    if (isCurrent()) noteEditor(d.data, d)
  },
  "save-note": saveNote,
  "pick-note": pickNote,
  reference,
  delete: remove,
  "really-delete": reallyDelete,
}
