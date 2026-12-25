// A small Markdown renderer for notification bodies and agent replies.
// Raw HTML is escaped before any formatting is applied, link targets are
// restricted to http(s), mailto and same-origin paths, and LaTeX math is
// rendered through KaTeX with trust disabled.

import katex from 'katex'

export const MARKDOWN_MAX_CHARS = 20_000
export const MARKDOWN_TRUNCATED_NOTICE =
  '<span class="markdown-truncated">内容过长已截断</span>'

const RENDER_CACHE_LIMIT = 64
const renderCache = new Map<string, string>()

export function clearMarkdownRenderCache(): void {
  renderCache.clear()
}

function escapeHtml(value: string): string {
  return value
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;')
}

function safeUrl(value: string): string {
  const url = value.trim()
  if (!url) return ''
  if (/[\u0000-\u001F\u007F]/.test(url)) return ''
  if (/^(https?:|mailto:)/i.test(url)) return url
  // 站内路径只接受单个斜杠；`//evil.com` 是协议相对外链，不能当站内放行。
  if (url.startsWith('/') && !url.startsWith('//')) return url
  return ''
}

const DIRECT_VIDEO_TARGET_RE =
  /^(?:zvp5-intro\.mp4|\.\/zvp5-intro\.mp4|\/media\/zvp5-intro\.mp4|media\/zvp5-intro\.mp4|\.\/media\/zvp5-intro\.mp4)$/i

interface MathEntry {
  key: string
  html: string
}

interface MathCollector {
  entries: MathEntry[]
}

function createMathCollector(): MathCollector {
  return { entries: [] }
}

function isEscaped(text: string, index: number): boolean {
  let count = 0
  for (let i = index - 1; i >= 0 && text[i] === '\\'; i -= 1) {
    count += 1
  }
  return count % 2 === 1
}

function isWhitespace(ch: string | undefined): boolean {
  return ch === ' ' || ch === '\t' || ch === '\n' || ch === '\r'
}

function findClosingDollar(text: string, from: number, double: boolean): number {
  if (double) {
    let index = text.indexOf('$$', from)
    while (index >= 0) {
      if (!isEscaped(text, index)) return index
      index = text.indexOf('$$', index + 1)
    }
    return -1
  }
  for (let i = from; i < text.length; i += 1) {
    const ch = text[i]
    if (ch === '\n') return -1
    if (ch !== '$' || isEscaped(text, i)) continue
    const prev = text[i - 1]
    if (prev !== undefined && isWhitespace(prev)) continue
    const next = text[i + 1]
    if (next !== undefined && /\d/.test(next)) continue
    return i
  }
  return -1
}

function findClosingBackslash(text: string, from: number, close: '\\]' | '\\)'): number {
  let index = text.indexOf(close, from)
  while (index >= 0) {
    if (!isEscaped(text, index)) return index
    index = text.indexOf(close, index + 1)
  }
  return -1
}

function renderKatex(tex: string, display: boolean, block: boolean): string {
  let rendered: string
  try {
    rendered = katex.renderToString(tex, {
      displayMode: display,
      throwOnError: false,
      strict: 'ignore',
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

function addMathPlaceholder(
  math: MathCollector,
  tex: string,
  display: boolean,
  block: boolean
): string {
  const index = math.entries.length
  const key = `\u0000MATH${index}\u0000`
  math.entries.push({ key, html: renderKatex(tex, display, block) })
  return key
}

function restoreMath(html: string, math: MathCollector): string {
  let out = html
  for (const entry of math.entries) {
    out = out.split(entry.key).join(entry.html)
  }
  return out
}

interface ParsedMath {
  content: string
  display: boolean
  end: number
}

function parseMathAt(text: string, pos: number): ParsedMath | null {
  const ch = text[pos]
  if (ch === '$') {
    const double = text[pos + 1] === '$'
    const openLen = double ? 2 : 1
    const start = pos + openLen
    if (!double) {
      const next = text[start]
      if (!next || isWhitespace(next) || next === '$') return null
    }
    const close = double ? '$$' : '$'
    const endIndex = findClosingDollar(text, start, double)
    if (endIndex < 0) return null
    const content = text.slice(start, endIndex).trim()
    if (!content) return null
    return { content, display: double, end: endIndex + close.length }
  }
  if (ch === '\\') {
    const marker = text[pos + 1]
    if (marker !== '(' && marker !== '[') return null
    const display = marker === '['
    const close = display ? '\\]' : '\\)'
    const start = pos + 2
    const endIndex = findClosingBackslash(text, start, close)
    if (endIndex < 0) return null
    const content = text.slice(start, endIndex).trim()
    if (!content) return null
    return { content, display, end: endIndex + 2 }
  }
  return null
}

function applyEmphasis(escaped: string): string {
  return escaped
    .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
    .replace(/__([^_]+)__/g, '<strong>$1</strong>')
    .replace(/~~([^~]+)~~/g, '<del>$1</del>')
    .replace(/(^|[^*])\*([^*\n]+)\*/g, '$1<em>$2</em>')
    .replace(/(^|[^_])_([^_\n]+)_/g, '$1<em>$2</em>')
}

function findLabelClose(text: string, open: number): number {
  for (let i = open + 1; i < text.length; i += 1) {
    if (text[i] === ']' && !isEscaped(text, i)) return i
  }
  return -1
}

function findLinkParenClose(text: string, open: number): number {
  let depth = 0
  for (let i = open; i < text.length; i += 1) {
    const ch = text[i]
    if (isEscaped(text, i)) continue
    if (ch === '(') {
      depth += 1
    } else if (ch === ')') {
      depth -= 1
      if (depth === 0) return i
    }
  }
  return -1
}

function renderLinkToken(rawLabel: string, rawUrl: string): string {
  const label = applyEmphasis(escapeHtml(rawLabel))
  const url = safeUrl(rawUrl)
  if (!url) return label
  return `<a href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer">${label}</a>`
}

function inline(value: string, math: MathCollector): string {
  const tokens: string[] = []
  const protect = (html: string): string => {
    const index = tokens.length
    tokens.push(html)
    return `\u0000TOKEN${index}\u0000`
  }
  let raw = ''
  let i = 0
  while (i < value.length) {
    const ch = value[i]
    if (ch === '`') {
      const close = value.indexOf('`', i + 1)
      if (close > i + 1) {
        raw += protect(`<code>${escapeHtml(value.slice(i + 1, close))}</code>`)
        i = close + 1
        continue
      }
    }
    if (ch === '$' || (ch === '\\' && (value[i + 1] === '(' || value[i + 1] === '['))) {
      const parsed = parseMathAt(value, i)
      if (parsed) {
        raw += protect(addMathPlaceholder(math, parsed.content, parsed.display, false))
        i = parsed.end
        continue
      }
    }
    if (ch === '!' && value[i + 1] === '[') {
      const labelClose = findLabelClose(value, i + 1)
      if (labelClose > 0 && value[labelClose + 1] === '(') {
        const parenClose = findLinkParenClose(value, labelClose + 1)
        if (parenClose > 0) {
          const alt = value.slice(i + 2, labelClose)
          const target = value.slice(labelClose + 2, parenClose).trim()
          if (DIRECT_VIDEO_TARGET_RE.test(target)) {
            raw += protect(
              `<video controls playsinline preload="metadata" src="/media/zvp5-intro.mp4" poster="/media/zvp5-intro-poster.jpg" aria-label="${escapeHtml(alt)}" class="markdown-video"></video>`
            )
            i = parenClose + 1
            continue
          }
        }
      }
    }
    if (ch === '[') {
      const labelClose = findLabelClose(value, i)
      if (labelClose > 0 && value[labelClose + 1] === '(') {
        const parenClose = findLinkParenClose(value, labelClose + 1)
        if (parenClose > 0) {
          const label = value.slice(i + 1, labelClose)
          const href = value.slice(labelClose + 2, parenClose)
          raw += protect(renderLinkToken(label, href))
          i = parenClose + 1
          continue
        }
      }
    }
    raw += ch
    i += 1
  }

  let text = applyEmphasis(escapeHtml(raw))
  text = text.replace(/\u0000TOKEN(\d+)\u0000/g, (_match, index: string) => {
    return tokens[Number(index)] ?? ''
  })
  return text
}

function consumeMathBlock(
  lines: string[],
  index: number
): { content: string; next: number } | null {
  const line = lines[index] ?? ''
  const trimmed = line.trimStart()
  if (line.length - trimmed.length >= 4) return null
  let close: '$$' | '\\]'
  if (trimmed.startsWith('$$')) {
    close = '$$'
  } else if (trimmed.startsWith('\\[')) {
    close = '\\]'
  } else {
    return null
  }
  const firstRest = trimmed.slice(2)
  const firstClose =
    close === '$$' ? findClosingDollar(firstRest, 0, true) : findClosingBackslash(firstRest, 0, '\\]')
  if (firstClose >= 0) {
    if (firstRest.slice(firstClose + close.length).trim() !== '') return null
    const content = firstRest.slice(0, firstClose).trim()
    if (!content) return null
    return { content, next: index + 1 }
  }
  const parts: string[] = []
  if (firstRest.trim()) parts.push(firstRest)
  for (let i = index + 1; i < lines.length; i += 1) {
    const raw = lines[i] ?? ''
    const closeIndex =
      close === '$$' ? findClosingDollar(raw, 0, true) : findClosingBackslash(raw, 0, '\\]')
    if (closeIndex >= 0) {
      if (raw.slice(closeIndex + close.length).trim() !== '') return null
      const before = raw.slice(0, closeIndex)
      if (before.trim()) parts.push(before)
      const content = parts.join('\n').trim()
      if (!content) return null
      return { content, next: i + 1 }
    }
    parts.push(raw)
  }
  return null
}

function isBlockStart(line: string): boolean {
  return (
    /^```/.test(line) ||
    /^#{1,6}\s+/.test(line) ||
    /^>\s?/.test(line) ||
    /^[-*+]\s+/.test(line) ||
    /^\d+\.\s+/.test(line) ||
    /^---+$/.test(line) ||
    /^\s{0,3}(?:\$\$|\\\[)/.test(line)
  )
}

function cutSource(source: string, maxChars: number): { text: string; cut: boolean } {
  if (maxChars <= 0 || source.length <= maxChars) {
    return { text: source, cut: false }
  }
  const head = source.slice(0, maxChars)
  const lastBreak = head.lastIndexOf('\n')
  return { text: lastBreak > 0 ? head.slice(0, lastBreak) : head, cut: true }
}

function renderMarkdownCore(source: string): string {
  const math = createMathCollector()
  const lines = source.replace(/\r\n?/g, '\n').split('\n')
  const output: string[] = []
  let index = 0

  while (index < lines.length) {
    const line = lines[index] ?? ''
    if (!line.trim()) {
      index += 1
      continue
    }

    const mathBlock = consumeMathBlock(lines, index)
    if (mathBlock) {
      output.push(addMathPlaceholder(math, mathBlock.content, true, true))
      index = mathBlock.next
      continue
    }

    const fence = /^```([\w-]*)\s*$/.exec(line)
    if (fence) {
      const language = fence[1] ?? ''
      const body: string[] = []
      index += 1
      while (index < lines.length && !/^```\s*$/.test(lines[index] ?? '')) {
        body.push(lines[index] ?? '')
        index += 1
      }
      index += 1
      output.push(
        `<pre><code${language ? ` class="language-${escapeHtml(language)}"` : ''}>${escapeHtml(body.join('\n'))}</code></pre>`
      )
      continue
    }

    const heading = /^(#{1,6})\s+(.+)$/.exec(line)
    if (heading) {
      const level = heading[1]?.length ?? 1
      output.push(`<h${level}>${inline(heading[2] ?? '', math)}</h${level}>`)
      index += 1
      continue
    }

    if (/^---+$/.test(line.trim())) {
      output.push('<hr />')
      index += 1
      continue
    }

    if (/^>\s?/.test(line)) {
      const quoted: string[] = []
      while (index < lines.length && /^>\s?/.test(lines[index] ?? '')) {
        quoted.push((lines[index] ?? '').replace(/^>\s?/, ''))
        index += 1
      }
      output.push(`<blockquote>${inline(quoted.join('\n'), math).replace(/\n/g, '<br />')}</blockquote>`)
      continue
    }

    const ordered = /^(\d+)\.\s+(.+)$/.exec(line)
    const unordered = /^[-*+]\s+(.+)$/.exec(line)
    if (ordered || unordered) {
      const tag = ordered ? 'ol' : 'ul'
      const items: string[] = []
      while (index < lines.length) {
        const current = lines[index] ?? ''
        const match = ordered ? /^\d+\.\s+(.+)$/.exec(current) : /^[-*+]\s+(.+)$/.exec(current)
        if (!match) break
        items.push(`<li>${inline(match[1] ?? '', math)}</li>`)
        index += 1
      }
      output.push(`<${tag}>${items.join('')}</${tag}>`)
      continue
    }

    const paragraph: string[] = [line]
    index += 1
    while (index < lines.length && (lines[index] ?? '').trim() && !isBlockStart(lines[index] ?? '')) {
      paragraph.push(lines[index] ?? '')
      index += 1
    }
    output.push(`<p>${inline(paragraph.join('\n'), math).replace(/\n/g, '<br />')}</p>`)
  }

  return restoreMath(output.join('\n'), math)
}

export function renderMarkdown(source: string): string {
  if (!source) return ''
  const cached = renderCache.get(source)
  if (cached !== undefined) {
    renderCache.delete(source)
    renderCache.set(source, cached)
    return cached
  }
  const { text, cut } = cutSource(source, MARKDOWN_MAX_CHARS)
  const rendered = renderMarkdownCore(text)
  const html = cut ? `${rendered}${MARKDOWN_TRUNCATED_NOTICE}` : rendered
  renderCache.set(source, html)
  if (renderCache.size > RENDER_CACHE_LIMIT) {
    const oldest = renderCache.keys().next().value
    if (oldest !== undefined) renderCache.delete(oldest)
  }
  return html
}
