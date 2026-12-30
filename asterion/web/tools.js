import { api, btn, esc, modal, opt, state } from "./ui.js"

const roles = { planner: "规划", executor: "执行", reviewer: "复核", verifier: "验收", memory: "记忆" }
const tools = {
  inspect: "检查计划",
  plan: "编写规划请求",
  decide: "判断是否继续迭代",
  choose_parent: "选择参考版本",
  prepare: "准备数据",
  generate: "编写生成请求",
  repair: "修复字段",
  solve: "运行求解器",
  run_python: "隔离执行 Python",
  files: "读写任务文件",
  shell: "隔离 Shell",
  delegate: "创建子任务",
  mcp: "外部工具",
  evolve: "提炼技能",
  review: "复核标准",
  select: "比较版本",
  compute: "按材料复算",
  verify: "检查规则",
  assess: "插件复算",
  retrieve: "检索经验",
  summarize: "合并历史反馈",
  checkpoint: "写入检查点",
}
export function traceLine(item) {
  return `<li><span class="${item.ok ? "" : "red"}">${esc(roles[item.role] || item.role)} · ${esc(tools[item.tool] || item.tool)}${item.ok ? "" : "（失败）"}</span><time>${esc(item.ms)} ms</time></li>`
}
export function metricName(metric) {
  return metric ? metric.name + (metric.direction === "min" ? " ↓" : " ↑") : ""
}
export function toolInfo(ext) {
  const parts = [state.externalExecutors && ext.local ? "可在本机求解" : "程序验收", ...ext.stages]
  if (ext.metric) parts.push(ext.metric + (ext.direction === "min" ? " 越小越好" : " 越大越好"))
  return `<strong>${esc(ext.title)}</strong> <code>${esc(ext.id)}</code><p class="hint">${esc(parts.join(" · "))}</p>`
}
export async function showRoles() {
  const data = await api("extensions")
  modal(
    "角色与工具",
    `<p class="hint">列出各角色的能力上限。只有在执行方式中启用并确认后才能调用对应工具。规划、生成与复核可以分别配置模型。经验检索、规则验收与记录保存均在工作区内完成。</p>
    <dl class="role-list">${Object.entries(data.roles)
      .map(
        ([id, spec]) =>
          `<dt>${esc(roles[id] || id)}</dt><dd>${esc(spec.instruction)}<p class="hint">${esc(spec.tools.map((t) => tools[t] || t).join("　"))}</p></dd>`
      )
      .join("")}</dl>
    <h3>已启用的插件 · ${data.extensions.length}</h3>
    ${data.extensions.map((x) => `<div class="target">${toolInfo(x)}</div>`).join("")}
    <p>用启动参数 <code>--plugin</code> 加载自己信任的 Python 模块。插件可访问本机资源，适合接入评分函数和数据处理步骤。任务包不能加载代码。</p>
    <pre>python -m asterion serve --plugin your_module</pre>`,
    btn("close", "关闭"),
    true
  )
}
export function extensionOptions(key) {
  if (!state.externalExecutors) {
    if (!state.extensions?.length && key === "api:") return ""
    const choices = (state.extensions || []).map((ext) =>
      opt("api:" + ext.id, ext.title + " (" + ext.id + ")", key)
    )
    return `<div class="setting"><label class="setting-label" for="extension">验收插件</label>
    <select id="extension">${!key ? '<option value="" disabled selected>重新选择验收规则</option>' : ""}${opt("api:", "仅内置规则", key)}${choices.join("")}</select></div>`
  }
  const choices = (state.extensions || []).flatMap((x) => [
    ...(x.local ? [opt("local:" + x.id, "本机求解 · " + x.title + " (" + x.id + ")", key)] : []),
    opt("api:" + x.id, "API + 验收 · " + x.title + " (" + x.id + ")", key),
    opt("manual:" + x.id, "逐步交接 + 验收 · " + x.title + " (" + x.id + ")", key),
  ])
  return `<div class="setting"><label class="setting-label" for="extension">执行方式</label>
    <select id="extension">${!key ? '<option value="" disabled selected>请选择执行方式</option>' : ""}${opt("api:", "模型 API", key)}${opt("manual:", "逐步交接", key)}${choices.join("")}</select></div>`
}
export function extensionFor(key) {
  if (!key) throw Error("原插件不可用，请重新选择验收插件。")
  const [engine, id] = key.split(":")
  if (!state.externalExecutors && engine !== "api")
    throw Error("当前工作台仅支持 API 任务。可复制任务后重新确认。")
  const ext = state.extensions?.find((item) => item.id === id)
  if ((id && !ext) || (engine === "local" && !ext?.local))
    throw Error("请重新启用原来的插件版本，再继续运行。")
  return { engine, ext }
}
