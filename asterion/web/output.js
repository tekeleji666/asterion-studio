import { esc } from "./ui.js"

export const jsonTokens = (text) => text.match(/"(?:[^"\\]|\\.)*"|[{}\[\],:]|[^\s{}\[\],:"]+/g)

// Only re-indent server-validated JSON. Keep original numeric and string lexemes.
export function canFormat(task, v) {
  return task.format === "json" && v?.checks[1]?.ok && v.output.length > 68 && v.output.length < 40000
}
export function formatted(task, v, raw = false) {
  if (raw || !canFormat(task, v)) return esc(v.output)
  const tokens = jsonTokens(v.output)
  if (!tokens?.length || tokens.length > 7000) return esc(v.output)
  const lines = []
  let depth = 0
  const indent = () => "\n" + "  ".repeat(depth)
  for (let i = 0; i < tokens.length; i++) {
    const t = tokens[i],
      next = tokens[i + 1]
    if (t === "{" || t === "[") {
      if (next === "}" || next === "]") {
        lines.push(t, next)
        i++
        continue
      }
      // Keep short flat arrays on one line.
      if (t === "[") {
        let j = i + 1,
          width = 2
        while (j < tokens.length && !["[", "{", "]"].includes(tokens[j]) && width < 58) {
          width += tokens[j++].length + 1
        }
        if (tokens[j] === "]" && width < 58) {
          lines.push(
            "[",
            tokens
              .slice(i + 1, j)
              .map((x) => (x === "," ? ", " : esc(x)))
              .join(""),
            "]"
          )
          i = j
          continue
        }
      }
      if (++depth > 30) return esc(v.output)
      lines.push(t, indent())
    } else if (t === "}" || t === "]") {
      if (--depth < 0) return esc(v.output)
      lines.push(indent(), t)
    } else if (t === ",") lines.push(t, indent())
    else if (t === ":") lines.push(": ")
    else
      lines.push(
        `<span class="${next === ":" ? "key" : t[0] === '"' ? "value" : "literal"}">${esc(t)}</span>`
      )
  }
  return `<code class="json-view">${lines.join("")}</code>`
}
