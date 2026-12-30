import {
  $,
  api,
  btn,
  ib,
  esc,
  icon,
  opt,
  modal,
  close,
  toast,
  download,
  clearError,
  modalToken,
  isCurrentModal,
  state,
  protocols,
} from "./ui.js"

const presets = {
  openai: ["https://api.openai.com/v1", "responses", "OpenAI"],
  deepseek: ["https://api.deepseek.com", "chat", "DeepSeek"],
  anthropic: ["https://api.anthropic.com/v1", "messages", "Anthropic"],
}
const paths = { chat: "/chat/completions", responses: "/responses", messages: "/messages" }
const roleNames = { write: "生成", plan: "规划", review: "复核" }
let configRevision = 0

function endpoint() {
  const suffix = paths[$("protocol").value]
  const base = $("address").value.trim().replace(/\/+$/, "")
  if (!base || !base.startsWith("https://") || /[?#@\\\s]/.test(base)) return ""
  try {
    const url = new URL(base)
    if (url.username || url.password || url.protocol !== "https:") return ""
    const canonical = url.origin + url.pathname.replace(/\/+$/, "")
    return canonical.endsWith(suffix) ? canonical : canonical + suffix
  } catch {
    return ""
  }
}
export function configInput() {
  if (!$("address")) return
  configRevision++
  const key = $("secret")
  const old = key.dataset.endpoint
  const target = endpoint()
  if (old !== undefined && old !== target) key.value = ""
  key.dataset.endpoint = target
  $("target").textContent = target || "填写 HTTPS 基础地址后显示请求路径"
  const same = target && state.settings.ready && state.settings.endpoint === target
  key.placeholder = same ? "留空沿用当前密钥" : "输入 API Key"
  $("test-status").textContent = ""
  $("test-status").removeAttribute("data-state")
  clearError()
}
function preset(key) {
  const [url, protocol] = presets[key]
  if ($("address").value !== url) {
    $("secret").value = ""
    $("model").value = ""
    $("planner").value = $("reviewer").value = ""
  }
  $("address").value = url
  $("protocol").value = protocol
  configInput()
  $("model").focus()
}
async function config() {
  const route = state.routeEpoch,
    modalId = modalToken()
  const s = await api("settings")
  if (route !== state.routeEpoch || modalId !== modalToken()) return
  showConfig(s)
}
export function showConfig(s) {
  state.settings = s
  refresh()
  modal(
    "模型 API",
    `
 <div class="config-grid api-settings">
  <div class="span-full quick"><span>快速填写</span>${Object.entries(presets)
    .map(([id, [, , label]]) => btn("preset", label, "", "small", id))
    .join("")}</div>
  <label>接口协议<select id="protocol">${Object.entries(protocols)
    .map(([id, title]) => opt(id, title, s.protocol))
    .join("")}</select></label>
  <label>超时（秒）<input type="number" id="timeout" min="10" max="600" value="${s.timeout}"></label>
  <label class="span-full">基础地址<input id="address" type="url" autocomplete="off" spellcheck="false" maxlength="400" placeholder="https://" value="${esc(s.base_url)}"></label>
  <small class="span-full mono" id="target"></small>
  <label class="span-full">生成模型 ID<input id="model" spellcheck="false" maxlength="160" autocomplete="off" value="${esc(s.model)}" placeholder="填写服务商提供的模型名称或部署 ID"></label>
  <details class="span-full roles" ${s.planner_model || s.reviewer_model ? "open" : ""}>
   <summary>${icon("right", 15)}为规划和复核单独指定模型</summary>
   <p class="hint">选填。共用上方地址、协议和密钥，留空时沿用生成模型。</p>
   <div class="role-fields"><label>规划模型 ID<input id="planner" maxlength="160" autocomplete="off" spellcheck="false" value="${esc(s.planner_model)}" placeholder="沿用生成模型"></label>
   <label>复核模型 ID<input id="reviewer" maxlength="160" autocomplete="off" spellcheck="false" value="${esc(s.reviewer_model)}" placeholder="沿用生成模型"></label>
  </details>
  <div class="span-full">
   <label for="secret">API Key</label><div class="secret-line"><input id="secret" type="password" spellcheck="false" autocomplete="new-password" maxlength="2048">${ib("toggle-key", "显示密钥", "view")}</div>
   <p class="hint">${s.key_source === "env" ? "当前密钥由环境变量提供。网页输入的替换密钥仅本次服务有效。" : "密钥仅在服务内存中保留，重启后请重新填写。"}</p>
  </div>
  <section class="span-full probe" aria-label="连接测试">
    <div class="probe-actions">
      <label for="test-phase">测试角色</label>
      <select id="test-phase" aria-describedby="test-scope">${Object.entries(roleNames)
        .map(([id, title]) => opt(id, title + "模型", "write"))
        .join("")}</select>
      ${btn("test", "测试连接", "plug")}
    </div>
    <p id="test-scope" class="hint">保存配置不发请求。测试连接仅向所选模型发送 1 条短消息，可能计费。</p>
    <p id="test-status" role="status" aria-live="polite"></p>
  </section>
 </div>
 `,
    (s.endpoint ? btn("disconnect", "清除配置", "", "bare red align-left") : "") +
      btn("close", "取消") +
      btn("save-settings", "保存配置", "", "primary")
  )
  configInput()
}
function inputs() {
  const data = {
    protocol: $("protocol").value,
    timeout: Number($("timeout").value),
    base_url: $("address").value.trim(),
    model: $("model").value.trim(),
    planner_model: $("planner").value.trim(),
    reviewer_model: $("reviewer").value.trim(),
    key: $("secret").value.trim(),
  }
  if (!endpoint()) throw Error("请输入以 https:// 开头的服务商基础地址。")
  if (!Number.isInteger(data.timeout) || data.timeout < 10 || data.timeout > 600)
    throw Error("超时需要设置为 10 至 600 秒的整数。")
  if (!data.model) throw Error("请填写服务商提供的模型 ID。")
  if (!data.key && !(state.settings.ready && state.settings.endpoint === endpoint()))
    throw Error("请为当前服务地址填写 API Key。")
  return data
}
function refresh() {
  window.dispatchEvent(new Event("connection-change"))
}
async function save() {
  const revision = configRevision,
    route = state.routeEpoch,
    token = modalToken()
  const saved = await api("settings", "PUT", inputs())
  if (route !== state.routeEpoch || !isCurrentModal(token)) return
  state.settings = saved
  refresh()
  if (revision !== configRevision) throw Error("已保存上一次提交的配置。刚编辑的内容仍待保存。")
  close()
  toast("配置已保存，尚未发送任务")
}
async function test() {
  const input = inputs()
  const phase = $("test-phase").value
  const status = $("test-status")
  const revision = configRevision,
    route = state.routeEpoch,
    token = modalToken()
  const current = () =>
    revision === configRevision &&
    route === state.routeEpoch &&
    isCurrentModal(token) &&
    status.isConnected &&
    $("test-phase").value === phase
  status.dataset.state = "pending"
  status.textContent = `正在向${roleNames[phase]}模型发送请求…`
  try {
    const result = await api("settings/test?phase=" + encodeURIComponent(phase), "POST", input)
    if (!current()) return
    const model = { plan: input.planner_model, review: input.reviewer_model }[phase] || input.model
    if (!result.ok || result.phase !== phase || result.model !== model || !Number.isInteger(result.ms))
      throw Error("连接测试结果与当前配置不匹配，请刷新工作台。")
    status.dataset.state = "success"
    status.textContent = `请求成功 · ${roleNames[phase]}模型 ${model} · ${result.ms} ms`
  } catch (error) {
    if (!current()) return
    status.textContent = ""
    status.removeAttribute("data-state")
    throw error
  }
  status.scrollIntoView({ block: "nearest" })
}
function disconnect() {
  modal(
    "清除模型配置？",
    "<p>清除本机服务中的密钥和已保存的模型设置。已启动的任务仍会使用原配置，请在运行记录中手动停止。环境变量不会被修改。</p>",
    btn("config", "返回") + btn("clear-settings", "清除配置", "", "danger")
  )
}
async function clearSettings() {
  const route = state.routeEpoch,
    token = modalToken()
  const cleared = await api("settings", "DELETE")
  if (route !== state.routeEpoch || !isCurrentModal(token)) return
  state.settings = cleared
  close()
  refresh()
  toast("已清除模型配置")
}
function toggleKey() {
  const x = $("secret"),
    show = x.type === "password"
  x.type = show ? "text" : "password"
  $("sheet").querySelector('[data-act="toggle-key"]').outerHTML = ib(
    "toggle-key",
    show ? "隐藏密钥" : "显示密钥",
    show ? "hidden" : "view"
  )
}
function guide() {
  modal(
    "使用指南",
    `
 <div class="guide">
 <section><h3>01　接入模型 API</h3>
 <p>打开「API 配置」，选择协议并填写服务商的 HTTPS 基础地址、生成模型 ID 和 API Key。规划和复核可以指定其他模型，三者共用地址、协议和密钥。</p>
 <p>保存配置只更新工作台设置。若要验证连接，选择一个角色后点击「测试连接」。每次只向对应模型发送一条固定消息，可能产生费用。测试成功后请保存需要使用的设置。</p></section>
 <section><h3>02　提供任务和原始材料</h3>
 <p>写下任务说明和验收标准，或导入 UTF-8 编码的 Markdown、TXT、JSON 或 ZIP。可添加材料、引用经验，再设置输出格式和本机验收规则。点「预览请求」核对首条消息。</p></section>
 <section><h3>03　确认并运行</h3>
 <p>普通文本任务可以直接生成一次，也可以先规划，再逐轮生成和复核。打开「执行方式」选择工具协作、Python 流水线或机器学习。工作台会将代码生成、报错修复、工具、子任务和技能提炼纳入预算。核对模型、材料、接收地址与调用上限后确认发送。服务商可能按用量计费。</p>
 <p>运行记录会保留各轮成品和验收依据。可以对比版本、下载结果、导出报告或整理经验。需要人工确认时，在运行详情中核实相应条款。</p></section>
 <details><summary>${icon("right", 15)}如何运行代码、委派任务与训练模型</summary>
 <p>点「执行方式」。工具协作需要支持函数调用的模型，委派子任务至少需要两次额外请求。模型可读写本轮文件。外部工具只允许从工作区 mcp-tools.json 的白名单中选择。</p>
 <p>Python 流水线按阶段执行。机器学习请先添加一份训练表，选择目标列与指标。可在设置中检查隔离环境，执行需要普通用户的 Linux 或 WSL2，失败时不会在宿主机直接运行。</p>
 <p>在「工具与阶段」查看修复与委派记录。在选中版本下下载工作文件和源代码，分享前检查内容。</p></details>
 <details><summary>${icon("right", 15)}请求失败后如何继续</summary>
 <p>在运行详情查看停止原因。核对地址、模型权限、额度和密钥后，使用原来的接口和角色模型继续运行。已保存的有效答复会复用。重新请求可能产生费用。</p></details>
 <details><summary>${icon("right", 15)}如何核对成品中的数字和字段</summary>
 <p>点「从材料复算」，选择 CSV、TSV 或 JSON 材料，指定计算方式和成品字段。嵌套字段用 / 分隔，数组从 0 计数。检查筛选范围与预览值，再绑定一条可以单独判定的验收标准。应用后将使用 JSON 输出。</p>
 <p>在「检查已有结果」中可查看复算值与实际值。若单值字段有误，点「预览字段修正」查看复验后的结果。应用后可撤销或另行下载。原文件和运行记录保持不变。</p></details>
 <details><summary>${icon("right", 15)}复核意见不一致时怎么办</summary>
 <p>程序可独立核验的标准采用命名一致的复算结论。若成品相同或按 JSON 规则等价、复核者前后判断相反且没有程序依据，相关条款会标为待确认。打开「对比版本」可查看两轮原判。在「人工裁定」中逐条核对。带临时字段约束的版本单独裁定。</p></details>
 <details><summary>${icon("right", 15)}修改一轮并重新验收</summary>
 <p>在「待检查」记录中选择要改的版本。还有轮次时点「带反馈修订」，只追加一次生成和复核。明确写下修改要求，裁定理由会保留在本机。JSON 成品可以勾选需要保持的字段或限制文字长度。</p>
 <p>没有剩余轮次时可带着要求新建草稿。检查完成后，在运行详情中导出验收报告，自行决定是否附上检查明细与所选成品。</p></details>
 <details><summary>${icon("right", 15)}如何提前结束寻优</summary>
 <p>可直接输入最大轮数。自主迭代时，没有指标的任务通过验收就停。有实测指标时按历次最佳值判断，连续指定轮数未明显改进就停。最小改进值按指标原单位累计。若只缺人工确认或补充材料，先交给用户处理。持续寻优按设定轮数运行，两种方式都可设置通过验收后才生效的指标目标。</p>
 <p>JSON 默认按结构比较。可在本机验收规则中指定允许忽略顺序的数组，元素出现的次数仍会核对。</p></details>
 <details><summary>${icon("right", 15)}本机插件和经验</summary>
 <p>服务启动时可以启用可信的 Python 插件，对模型的成品进行检查、复算和评分。插件提供的独立事实优先于同一条款的模型复核意见，原始判断仍可查看。</p>
 <p>在经验库导入 Markdown、TXT 或技能 ZIP，检查名称和正文后再保存。ZIP 只读取一份 SKILL.md 和 references 下的 Markdown、TXT。检索只在本机进行，手动引用的经验及授权自动检索的内容会发送给模型。填写技能名后，已通过的结果可自动提炼经验。</p>
 ${btn("show-roles", "角色与工具", "info", "small")}</details>
 <details><summary>${icon("right", 15)}JSON 结构约束</summary>
 <p>输出格式选 JSON，展开本机验收规则。可填写 output_schema，使用 JSON Schema 2020-12 的以下子集，最多嵌套 10 层。对象和数组请明确指定 type，additionalProperties 只接受布尔值，枚举和常量限标量。</p>
 <pre>type, properties, required, additionalProperties\nitems, minItems, maxItems, enum, const\nminimum, maximum, exclusiveMinimum, exclusiveMaximum\nminLength, maxLength</pre></details>
 <details><summary>${icon("right", 15)}如何制作任务包</summary><p>从工作台导出 ZIP 即可。自行制作时，将 task.json 放在根目录，files/ 目录可放最多 12 个纯文本材料。说明与材料合计最多 90,000 个字符。</p>
 <pre>task.json\nfiles/</pre>
 <p>下载空白 JSON 后先填写 instructions，其余字段选填。也可用命令行查看结构或校验文件。</p>
 ${btn("template", "下载空白 JSON", "import", "small")}
 <pre>python -m asterion schema\npython -m asterion check task.json\npython -m asterion pack task.json task.zip</pre>
 </details>
 <details><summary>${icon("right", 15)}工作区和快捷键</summary>
 <p>默认数据目录为 ~/.asterion-studio，可通过 ASTERION_HOME 指定。数据库含任务和结果原文，请勿公开。工作台使用 Ctrl / ⌘ + S 保存，Ctrl / ⌘ + Enter 打开运行确认。</p></details>
 </div>`,
    btn("close", "关闭") + btn("config", "配置 API", "plug", "primary"),
    true
  )
}
function template() {
  const text = JSON.stringify(
    {
      version: 1,
      title: "",
      instructions: "",
      mode: "review",
      format: "markdown",
      rounds: 8,
      strategy: "adaptive",
      patience: 3,
      min_delta: 0,
      goal: null,
      unordered_arrays: [],
      confirm_unverified: false,
      output_schema: {},
      data_rules: [],
      criteria: [],
      required: [],
      forbidden: [],
      json_keys: [],
      min_length: 0,
      max_length: 120000,
    },
    null,
    2
  )
  download(new Blob([text + "\n"], { type: "application/json" }), "task.json")
}
export const configActions = {
  config,
  template,
  preset,
  test,
  "save-settings": save,
  "toggle-key": toggleKey,
  disconnect,
  "clear-settings": clearSettings,
  guide,
}
