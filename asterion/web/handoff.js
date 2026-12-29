import {
  $,
  modal,
  close,
  api,
  btn,
  esc,
  download,
  icon,
  toast,
  fail,
  state,
  modalToken,
  isCurrentModal,
} from "./ui.js"

const drafts = new Map()
const titles = { plan: "规划", write: "生成", review: "复核" }
function instructions(step, t) {
  if (step.phase === "plan") return "请给出 1 至 6 个执行步骤，用包含 plan_steps 数组的 JSON 对象提交。"
  if (step.phase === "review")
    return `请按顺序提供 ${Math.max(1, t.criteria.length)} 个布尔值，提交含 verdicts、summary 和 suggestion 的 JSON 对象。`
  return "只提交完整成品。工作台会根据任务规则进行检查。"
}
function text(step) {
  return step.system + "\n\n" + step.content
}
export const hasHandoffDrafts = (uid) => [...drafts.values()].some((draft) => draft.uid === uid)
export function forgetHandoffDrafts(uid) {
  for (const [id, draft] of drafts) if (draft.uid === uid) drafts.delete(id)
}
export function protectHandoffDraft(event) {
  const area = $("reply")
  if (
    !(area && !area.readOnly && area.value.trim()) &&
    ![...drafts.values()].some((draft) => draft.value.trim())
  )
    return
  event.preventDefault()
  event.returnValue = ""
}
function oldDrafts(r, unavailable = false) {
  const active = r.status === "waiting" && r.handoff?.id
  return [...drafts.entries()]
    .filter(([id, draft]) => draft.uid === r.id && id !== active)
    .map(
      ([id, draft]) => `<section class="handoff" data-old-draft="${esc(id)}">
      <p class="warning">${draft.round ? "第 " + draft.round + " 轮 · " : ""}${titles[draft.phase]}${unavailable ? "步骤的状态暂不可读取" : "步骤已结束"}，本页仍保留尚未提交的答复。请下载备份或确认丢弃。</p>
      <div class="row wrap">${btn("download-draft", "下载未提交答复", "import", "small", id)}${btn("discard-draft", "丢弃草稿", "trash", "bare small", id)}</div>
      </section>`
    )
    .join("")
}
export const handoffRecovery = (uid) => oldDrafts({ id: uid }, true)
function shareControl(r) {
  return r.sharing === "linked"
    ? '<span class="pass">已连接 MCP</span>'
    : btn("share", r.sharing === "issued" ? "重新生成交接码" : "交给 MCP", "link", "bare small")
}
export function updateHandoffSharing(r) {
  const panel = $("reply")?.closest("[data-step]")
  if (panel?.dataset.run !== r.id || panel.dataset.step !== r.handoff?.id) return false
  panel.querySelector(".link-state").innerHTML =
    `<label for="reply">${titles[r.handoff.phase]}答复</label>${shareControl(r)}`
  return true
}
export function handoffPanel(r) {
  const step = r.handoff
  const saved = oldDrafts(r)
  if (!step || r.status !== "waiting") return saved
  return (
    saved +
    `<section class="handoff" data-step="${esc(step.id)}" data-run="${esc(r.id)}" data-phase="${esc(step.phase)}" data-round="${esc(step.round)}">
   <div class="row between wrap">
   <h2>${step.round ? "第 " + step.round + " 轮 · " : ""}${titles[step.phase]}</h2>
   <div class="row">${btn("export-step", "下载请求", "import", "bare small")}${btn("copy-step", "复制请求", "copy", "small")}</div>
   </div>
   <details id="request-step"><summary>${icon("right", 15)}查看本步请求与材料</summary>
    <pre tabindex="0" id="step-text">${esc(text(step))}</pre></details>
   <div class="row between wrap link-state"><label for="reply">${titles[step.phase]}答复</label>
   ${shareControl(r)}</div>
   <p class="hint" id="reply-hint">${esc(instructions(step, r.task))}</p>
   <textarea id="reply" aria-describedby="reply-hint" placeholder="在这里粘贴答复，或打开本机文件…" rows="5" spellcheck="false"></textarea>
   <div class="row between wrap">
   <input id="reply-file" hidden type="file" aria-label="打开答复文件" accept=".txt,.md,.json">
   ${btn("import-reply", "打开文件", "folder", "bare small")}${btn("reply", "提交答复", "arrow", "primary")}
   </div>
  </section>`
  )
}
function rememberDraft(area) {
  const { run, step, phase, round } = area.closest("[data-step]").dataset
  if (area.value.trim()) drafts.set(step, { uid: run, phase, round: Number(round), value: area.value })
  else drafts.delete(step)
}
export function captureHandoff() {
  const area = $("reply")
  const file = $("reply-file")
  if (!area || !file) return null
  if (!area.readOnly) rememberDraft(area)
  const { run, step } = area.closest("[data-step]").dataset
  return {
    area,
    file,
    run,
    step,
    focused: document.activeElement === area,
    selectionStart: area.selectionStart,
    selectionEnd: area.selectionEnd,
    selectionDirection: area.selectionDirection,
    scrollTop: area.scrollTop,
    opened: $("request-step").open,
  }
}
export function bindHandoff(r, previous = null) {
  if (!$("reply")) return
  const step = r.handoff
  if (previous?.run === r.id && previous.step === step.id) {
    $("reply").replaceWith(previous.area)
    $("reply-file").replaceWith(previous.file)
    $("request-step").open = previous.opened
    if (previous.focused) previous.area.focus({ preventScroll: true })
    previous.area.setSelectionRange(
      previous.selectionStart,
      previous.selectionEnd,
      previous.selectionDirection
    )
    previous.area.scrollTop = previous.scrollTop
    return
  }
  const area = $("reply")
  const file = $("reply-file")
  area.value = drafts.get(step.id)?.value || ""
  const remember = () => rememberDraft(area)
  let reads = 0
  area.addEventListener("input", remember)
  file.addEventListener("change", async (e) => {
    const f = e.target.files[0]
    e.target.value = ""
    if (!f || area.readOnly) return
    const read = ++reads
    try {
      if (f.size > 1500000) throw Error("答复文件不能超过 1.5 MB。")
      const value = new TextDecoder("utf-8", { fatal: true }).decode(await f.arrayBuffer())
      if (!area.isConnected || area.readOnly || read !== reads) return
      if (!value.trim() || value.includes("\0") || [...value].length > 120000)
        throw Error("请提供 1–120,000 字符的文本答复。")
      if (
        area.value.trim() &&
        area.value !== value &&
        !window.confirm("打开此文件将替换当前未提交答复。确认替换？")
      )
        return
      area.value = value
      remember()
      area.focus()
    } catch (e) {
      if (area.isConnected && read === reads)
        fail(e instanceof TypeError ? Error("请选择 UTF-8 文本文件。") : e)
    }
  })
}
export function handoffActions(current, refresh, render) {
  return {
    share: () => {
      const r = current()
      modal(
        "将本次运行交给 MCP",
        `<p>拿到交接码的客户端可以读取本次请求、附件和结果，并代为提交后续答复。${r.extension ? "提交答复时可能执行你选择的验收插件。" : ""}</p><p>交接码 10 分钟内可用一次。接手后授权持续 1 小时，可以随时断开。请仅交给你信任的客户端。</p><p class="hint">客户端需启用本机工具 <code>python -m asterion mcp</code>。生成交接码会使旧码失效。</p>`,
        btn("close", "取消") + btn("issue-share", "生成交接码", "link", "primary", r.id)
      )
    },
    "issue-share": async (id) => {
      if (state.uid !== id) return
      const token = modalToken()
      const seq = state.routeEpoch
      const step = current().handoff?.id
      const { code } = await api("runs/" + id + "/share", "POST")
      if (state.uid !== id || seq !== state.routeEpoch) return
      if (current().status !== "waiting" || current().handoff?.id !== step) {
        if (isCurrentModal(token)) {
          close()
          toast("当前步骤已改变，请从最新步骤重新生成交接码。", true)
        }
        return
      }
      current().sharing = "issued"
      render()
      window.dispatchEvent(new Event("watch-handoff"))
      if (!isCurrentModal(token)) return
      modal(
        "交接码已生成",
        `<p>将这段内容复制给已配置 Asterion 工具的客户端。只需使用一次。</p>
       <pre id="share-text">用 asterion_join_run 接手这次任务，交接码为 ${esc(code)}。按当前步骤处理，用 asterion_submit_reply 逐步提交答复。</pre><p class="hint">关闭后不会再显示这段交接码。10 分钟内未使用会自动失效。</p>`,
        btn("finish-share", "完成") + btn("copy-share", "复制内容", "copy", "primary")
      )
    },
    "finish-share": async () => {
      close()
      await refresh()
    },
    "copy-share": async () => {
      const token = modalToken()
      await navigator.clipboard.writeText($("share-text").textContent)
      if (!isCurrentModal(token)) return
      const b = document.querySelector('[data-act="copy-share"]')
      if (b) b.textContent = "已复制"
    },
    unshare: async () => {
      const uid = current().id
      const seq = state.routeEpoch
      await api("runs/" + uid + "/share", "DELETE")
      if (state.uid === uid && state.routeEpoch === seq) {
        await refresh()
        if (state.uid === uid && state.routeEpoch === seq) toast("已撤销本次运行的 MCP 授权")
      }
    },
    "copy-step": async () => {
      const step = current().handoff
      const seq = state.routeEpoch
      const active = () => state.routeEpoch === seq && current().handoff?.id === step.id
      try {
        await navigator.clipboard.writeText(text(step))
        if (active()) toast("已复制本步请求和材料")
      } catch {
        if (!active() || !$("request-step")) return
        $("request-step").open = true
        const range = document.createRange()
        range.selectNodeContents($("step-text"))
        window.getSelection().removeAllRanges()
        window.getSelection().addRange(range)
        toast("已选中请求，请使用 Ctrl / ⌘ + C 复制")
      }
    },
    "export-step": () => {
      const step = current().handoff
      download(
        new Blob([text(step)], { type: "text/plain;charset=utf-8" }),
        `${step.phase}-${step.round}.txt`
      )
    },
    "import-reply": () => {
      if (!$("reply")?.readOnly) $("reply-file")?.click()
    },
    "download-draft": (id) => {
      const draft = drafts.get(id)
      if (!draft || draft.uid !== state.uid) return
      download(
        new Blob([draft.value], { type: "text/plain;charset=utf-8" }),
        `${draft.phase}-${draft.round}-draft.txt`
      )
    },
    "discard-draft": (id) => {
      if (drafts.get(id)?.uid !== state.uid) return
      drafts.delete(id)
      for (const panel of document.querySelectorAll("[data-old-draft]")) {
        if (panel.dataset.oldDraft === id) panel.remove()
      }
    },
    reply: async () => {
      const { handoff: step, id } = current()
      const area = $("reply")
      const seq = state.routeEpoch
      if (area.readOnly) return
      const answer = area.value
      if (!answer.trim() || answer.includes("\0") || [...answer].length > 120000)
        throw Error("请先填写 1–120,000 字符的答复。")
      area.readOnly = true
      let submitted = false
      try {
        await api("runs/" + id + "/reply", "POST", { step_id: step.id, answer })
        submitted = true
        drafts.delete(step.id)
        area.value = ""
        area.placeholder = "答复已提交，正在获取最新步骤…"
        if (state.uid === id && state.routeEpoch === seq) await refresh()
      } finally {
        if (!submitted) area.readOnly = false
      }
    },
  }
}
