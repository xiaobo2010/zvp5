import katex from 'katex'
import type { Env, MarkdownIt, StateBlock, StateInline } from 'markdown-it'

interface MathEntry {
  key: string
  html: string
}

type MathEnv = Env & {
  mathPlaceholders?: MathEntry[]
  mathNonce?: string
}

export function createMathEnv(): MathEnv {
  return {}
}

function isEscaped(src: string, index: number): boolean {
  let count = 0
  for (let i = index - 1; i >= 0 && src[i] === '\\'; i -= 1) {
    count += 1
  }
  return count % 2 === 1
}

function isWhitespace(ch: string | undefined): boolean {
  return ch === ' ' || ch === '\t' || ch === '\n' || ch === '\r'
}

function findClosingDollar(src: string, from: number, double: boolean): number {
  if (double) {
    let index = src.indexOf('$$', from)
    while (index >= 0) {
      if (!isEscaped(src, index)) return index
      index = src.indexOf('$$', index + 1)
    }
    return -1
  }
  for (let i = from; i < src.length; i += 1) {
    const ch = src[i]
    if (ch === '\n') return -1
    if (ch !== '$' || isEscaped(src, i)) continue
    const prev = src[i - 1]
    if (prev !== undefined && isWhitespace(prev)) continue
    const next = src[i + 1]
    if (next !== undefined && /\d/.test(next)) continue
    return i
  }
  return -1
}

function findClosingBackslash(src: string, from: number, close: '\\]' | '\\)'): number {
  let index = src.indexOf(close, from)
  while (index >= 0) {
    if (!isEscaped(src, index)) return index
    index = src.indexOf(close, index + 1)
  }
  return -1
}

function findBlockClose(src: string, close: '$$' | '\\]', from: number): number {
  return close === '$$'
    ? findClosingDollar(src, from, true)
    : findClosingBackslash(src, from, '\\]')
}

function renderKatex(tex: string, display: boolean, block: boolean): string {
  let rendered: string
  try {
    rendered = katex.renderToString(tex, {
      displayMode: display,
      throwOnError: false,
      strict: 'ignore',
      // trust:false 拒绝 \href / \htmlStyle / \htmlClass / \url / \includegraphics 等
      // 可注入 HTML/链接的命令；输出在 DOMPurify 之后回填，安全边界依赖此开关。
      trust: false
    })
  } catch {
    return ''
  }
  if (block) {
    return `<div class="markdown-math-block">${rendered}</div>`
  }
  return `<span class="markdown-math-inline">${rendered}</span>`
}

function addPlaceholder(env: Env | undefined, tex: string, display: boolean, block: boolean): string {
  const target = (env ?? {}) as MathEnv
  if (!target.mathPlaceholders) target.mathPlaceholders = []
  if (!target.mathNonce) target.mathNonce = Math.random().toString(36).slice(2, 10)
  const entries = target.mathPlaceholders
  const key = `ZVP5MATH${target.mathNonce}N${entries.length}X`
  entries.push({ key, html: renderKatex(tex, display, block) })
  return key
}

export function replaceMathPlaceholders(html: string, env: Env | undefined): string {
  const entries = (env as MathEnv | undefined)?.mathPlaceholders
  if (!entries?.length) return html
  let out = html
  for (const entry of entries) {
    out = out.split(entry.key).join(entry.html)
  }
  return out
}

function mathInline(state: StateInline, silent: boolean): boolean {
  const src = state.src
  const pos = state.pos
  const ch = src[pos]

  let display = false
  let start = pos
  let close = ''
  let openLen = 0

  if (ch === '$') {
    if (src[pos + 1] === '$') {
      display = true
      openLen = 2
      start = pos + 2
      close = '$$'
    } else {
      openLen = 1
      start = pos + 1
      close = '$'
      if (!src[start] || isWhitespace(src[start]) || src[start] === '$') return false
    }
  } else if (ch === '\\' && (src[pos + 1] === '(' || src[pos + 1] === '[')) {
    display = src[pos + 1] === '['
    openLen = 2
    start = pos + 2
    close = display ? '\\]' : '\\)'
  } else {
    return false
  }

  const end =
    close === '$' || close === '$$'
      ? findClosingDollar(src, start, close === '$$')
      : findClosingBackslash(src, start, close as '\\]' | '\\)')
  if (end < 0) return false
  const content = src.slice(start, end).trim()
  if (!content) return false

  if (!silent) {
    const token = state.push('math_inline', 'math', 0)
    token.content = content
    token.markup = src.slice(pos, pos + openLen)
  }
  state.pos = end + close.length
  return true
}

function mathBlock(state: StateBlock, startLine: number, endLine: number, silent: boolean): boolean {
  if (state.sCount[startLine]! - state.blkIndent >= 4) return false
  const start = state.bMarks[startLine]! + state.tShift[startLine]!
  const max = state.eMarks[startLine]!
  const firstLine = state.src.slice(start, max)

  let close: '$$' | '\\]'
  if (firstLine.startsWith('$$')) {
    close = '$$'
  } else if (firstLine.startsWith('\\[')) {
    close = '\\]'
  } else {
    return false
  }

  const firstRest = firstLine.slice(2)
  let content = ''
  let nextLine = startLine
  const sameLineClose = findBlockClose(firstRest, close, 0)

  if (sameLineClose >= 0) {
    if (firstRest.slice(sameLineClose + close.length).trim() !== '') return false
    content = firstRest.slice(0, sameLineClose)
    if (!content.trim()) return false
  } else {
    const parts: string[] = []
    if (firstRest.trim()) parts.push(firstRest)
    let found = false
    for (let line = startLine + 1; line < endLine; line += 1) {
      const lineStart = state.bMarks[line]! + state.tShift[line]!
      const lineEnd = state.eMarks[line]!
      const raw = state.src.slice(lineStart, lineEnd)
      const closeIndex = findBlockClose(raw, close, 0)
      if (closeIndex >= 0) {
        if (raw.slice(closeIndex + close.length).trim() !== '') return false
        const before = raw.slice(0, closeIndex)
        if (before.trim()) parts.push(before)
        found = true
        nextLine = line
        break
      }
      parts.push(raw)
    }
    if (!found) return false
    content = parts.join('\n')
    if (!content.trim()) return false
  }

  if (silent) return true
  const token = state.push('math_block', 'math', 0)
  token.block = true
  token.content = content.trim()
  token.markup = close === '$$' ? '$$' : '\\['
  state.line = nextLine + 1
  return true
}

export function markdownMathPlugin(md: MarkdownIt): void {
  md.block.ruler.before('fence', 'math_block', mathBlock, {
    alt: ['paragraph', 'reference', 'blockquote', 'list']
  })
  md.inline.ruler.before('escape', 'math_inline', mathInline)
  md.renderer.rules.math_inline = (tokens, idx, _options, env) => {
    const token = tokens[idx]
    const markup = token?.markup ?? ''
    const display = markup === '$$' || markup === '\\['
    return addPlaceholder(env, token?.content ?? '', display, false)
  }
  md.renderer.rules.math_block = (tokens, idx, _options, env) =>
    addPlaceholder(env, tokens[idx]?.content ?? '', true, true)
}
