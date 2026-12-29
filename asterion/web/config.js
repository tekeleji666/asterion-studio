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
  state,
  protocols,
} from "./ui.js"
import { syncModel } from "./editor.js"

const presets = {
  openai: ["https://api.openai.com/v1", "responses", "OpenAI"],
  deepseek: ["https://api.deepseek.com", "chat", "DeepSeek"],
  anthropic: ["https://api.anthropic.com/v1", "messages", "Anthropic"],
}
const paths = { chat: "/chat/completions", responses: "/responses", messages: "/messages" }
function endpoint() {
  const suffix = paths[$("protocol").value]
  const base = $("address").value.trim().replace(/\/+$/, "")
  return base ? (base.endsWith(suffix) ? base : base + suffix) : ""
}
export function configInput() {
  if (!$("address")) return
  const old = $("secret").dataset.endpoint
  if (old && old !== endpoint() && $("secret").value) $("secret").value = ""
  $("secret").dataset.endpoint = endpoint()
  $("target").textContent = endpoint() || "填写 HTTPS 基础地址后显示请求路径"
  const same = state.settings.ready && state.settings.endpoint === endpoint()
  $("secret").placeholder = same ? "留空沿用当前密钥" : "输入 API Key"
  $("test-status").textContent = ""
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
  const s = await api("settings")
  state.settings = s
  modal(
    "模型 API",
    `
 <div class="config-grid">
  <div class="span-full quick"><span>快速填写</span>${Object.entries(presets)
    .map(([id, [, , label]]) => btn("preset", label, "", "small", id))
    .join("")}</div>
  <label>接口协议<select id="protocol">${Object.entries(protocols)
    .map(([id, title]) => opt(id, title, s.protocol))
    .join("")}</select></label>
  <label>超时（秒）<input type="number" id="timeout" min="10" max="600" value="${s.timeout}"></label>
  <label class="span-full">基础地址<input id="address" type="url" autocomplete="off" spellcheck="false" maxlength="400" placeholder="https://" value="${esc(s.base_url)}"></label>
  <small class="span-full mono" id="target"></small>
  <label class="span-full">模型 ID<input id="model" spellcheck="false" maxlength="160" autocomplete="off" value="${esc(s.model)}" placeholder="填写服务商提供的模型名称或部署 ID"></label>
  <details class="span-full roles" ${s.planner_model || s.reviewer_model ? "open" : ""}>
   <summary>${icon("right", 15)}为规划和复核单独指定模型</summary>
   <p class="hint">选填。共用上方地址、协议和密钥，留空时沿用生成模型。</p>
   <label>规划模型 ID<input id="planner" maxlength="160" autocomplete="off" spellcheck="false" value="${esc(s.planner_model)}" placeholder="沿用生成模型"></label>
   <label>复核模型 ID<input id="reviewer" maxlength="160" autocomplete="off" spellcheck="false" value="${esc(s.reviewer_model)}" placeholder="沿用生成模型"></label>
  </details>
  <div class="span-full">
   <label for="secret">API Key</label><div class="secret-line"><input id="secret" type="password" spellcheck="false" autocomplete="new-password" maxlength="2048">${ib("toggle-key", "显示密钥", "view")}</div>
   <p class="hint">${s.key_source === "env" ? "当前密钥来自环境变量。" : ""}密钥仅保存在本机服务内存中。重启服务后需要重新提供。</p>
  </div>
 </div>
 <div class="test-row">${btn("test", "测试连接", "plug", "small")}<span id="test-status" role="status"></span></div>
 <p class="hint">保存配置不会发起请求。测试只向生成模型发送一条固定短消息，可能计费。</p>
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
  if (!data.base_url.startsWith("https://")) throw Error("请输入以 https:// 开头的服务商基础地址。")
  if (!Number.isInteger(data.timeout) || data.timeout < 10 || data.timeout > 600)
    throw Error("超时需要设置为 10 至 600 秒的整数。")
  if (!data.model) throw Error("请填写服务商提供的模型 ID。")
  if (!state.settings.ready && !data.key) throw Error("请填写你的 API Key。")
  return data
}
function refresh() {
  syncModel()
  window.dispatchEvent(new Event("connection-change"))
}
async function save() {
  state.settings = await api("settings", "PUT", inputs())
  close()
  refresh()
  toast("配置已保存，尚未发送任务")
}
async function test() {
  const input = inputs()
  const status = $("test-status")
  const target = endpoint()
  const getCurrent = () =>
    status.isConnected &&
    target === endpoint() &&
    $("model").value.trim() === input.model &&
    $("secret").value.trim() === input.key
  status.textContent = "正在测试…"
  try {
    const result = await api("settings/test", "POST", input)
    if (getCurrent()) status.textContent = `请求成功 · ${result.ms} ms`
  } catch (error) {
    if (getCurrent()) {
      status.textContent = ""
      throw error
    }
  }
}
function disconnect() {
  modal(
    "清除模型配置？",
    "<p>清除本机服务中的密钥和已保存的模型设置。已启动的任务仍会使用原配置，请在运行记录中手动停止。环境变量不会被修改。</p>",
    btn("config", "返回") + btn("clear-settings", "清除配置", "", "danger")
  )
}
async function clearSettings() {
  state.settings = await api("settings", "DELETE")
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
 <section><h3>01　写下任务</h3>
 <p>在工作台填写任务说明，或导入 UTF-8 编码的 Markdown、TXT、JSON 或 ZIP。材料可从电脑拖入编辑区。任务库只保存你主动保存的内容。</p></section>
 <section><h3>02　选择检查方式</h3><p>直接生成只请求一次。迭代复核先规划，再生成和逐条复核。自主迭代会检查是否达标及有无进步，达标即停优先交付，持续寻优可固定轮数。规划与复核可单独指定模型，复核意见仍需人工判断。</p>
 <p>本机可检查必含和禁用文本、字符数、JSON 语法与字段。选「检查已有结果」可试验收，无需密钥。直接生成后，程序未核实的文字标准需要你确认。迭代复核时，可以勾选「未由程序核实的条款须人工确认」，保留复核者的修改建议，由你最终裁定。</p></section>
 <section><h3>03　选择执行方式</h3><p>暂时没有密钥时，选「逐步交接」。工作台会为每一步整理请求。复制或下载后交给自己的工具，也可以自己作答。把答复贴回并提交，工作台会检查格式、保存进度并推进。等待期间可关闭页面，再从运行记录继续。支持 MCP 的可信客户端也可用「交给 MCP」接手本次任务。</p><p>选择接口协议，填写服务商 HTTPS 基础地址、模型 ID 和 API Key。预览、保存与打包可离线使用。测试或确认运行时才向所选服务商发出请求。</p>
 <p>结果和输入保存在本机。你可以在运行记录中切换版本、下载结果或将复核意见整理进经验库。只有你手动引用的经验才会成为材料。</p></section>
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
 <p>插件由服务启动者启用。可让模型生成、插件复算，也可让插件独立求解。同名验收标准以程序复算为准，模型原判断仍可查看。使用本机求解时，程序没有覆盖的验收标准需人工确认。</p>
 <p>在经验库导入 SKILL.md、普通 Markdown 或 TXT，检查名称和正文后再保存。经验检索只在本机进行。</p>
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
