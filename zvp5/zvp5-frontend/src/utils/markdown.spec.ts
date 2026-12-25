import { describe, expect, it } from 'vitest'
import { renderMarkdown, renderMarkdownInline } from './markdown'

/**
 * Markdown 渲染工具。
 *
 * 守住两件事：表格能整张渲染出来（对齐用 align，不放开 style），
 * 以及净化白名单没有被放松（脚本、事件属性、javascript: 链接都进不来）。
 */

describe('markdown 渲染', () => {
  it('表格整张留下来', () => {
    const html = renderMarkdown('| 项目 | 数量 |\n| --- | --- |\n| 活动 | 3 |')

    expect(html).toContain('<table>')
    expect(html).toContain('<thead>')
    expect(html).toContain('<tbody>')
    expect(html).toContain('<th>项目</th>')
    expect(html).toContain('<td>3</td>')
  })

  it('表格对齐用 align 属性，不放开 style', () => {
    const html = renderMarkdown('| 左 | 中 | 右 |\n| :--- | :---: | ---: |\n| a | b | c |')

    expect(html).toContain('align="left"')
    expect(html).toContain('align="center"')
    expect(html).toContain('align="right"')
    expect(html).not.toContain('style=')
  })

  it('原始 HTML 不进 DOM：脚本、事件属性、标签都没了', () => {
    const html = renderMarkdown(
      '<script>alert(1)</script>\n\n<img src="x" onerror="alert(1)">\n\n<iframe src="//evil"></iframe>'
    )

    expect(html).not.toContain('<script')
    expect(html).not.toContain('<img')
    expect(html).not.toContain('<iframe')
  })

  it('javascript: 链接不会被渲染成可点链接', () => {
    const html = renderMarkdown('[点我](javascript:alert(1))')

    expect(html).not.toContain('href="javascript:')
  })

  it('链接、行内代码与代码块都在', () => {
    const html = renderMarkdown('见 [文档](https://example.com/a) 与 `code`\n\n```js\nconst a = 1\n```')

    expect(html).toContain('<a href="https://example.com/a">文档</a>')
    expect(html).toContain('<code>code</code>')
    // 代码块保留换行。
    expect(html).toContain('<pre><code>const a = 1\n</code></pre>')
    // 语言标记是 class：白名单里没有它，净化时被剥掉。
    expect(html).not.toContain('language-js')
  })

  it('行内渲染只出行内标签', () => {
    const html = renderMarkdownInline('**粗体**')

    expect(html).toContain('<strong>粗体</strong>')
    expect(html).not.toContain('<p>')
  })

  it('渲染行内与块级 LaTeX 公式', () => {
    const inlineHtml = renderMarkdown('质能方程 $E=mc^2$')
    expect(inlineHtml).toContain('class="katex"')
    expect(inlineHtml).not.toContain('$E=mc^2$')

    const blockHtml = renderMarkdown('$$\n\\frac{a}{b}\n$$')
    expect(blockHtml).toContain('katex-display')
    expect(blockHtml).toContain('markdown-math-block')

    const backslashInline = renderMarkdown('斜边 \\(c=\\sqrt{a^2+b^2}\\)')
    expect(backslashInline).toContain('class="katex"')

    const backslashBlock = renderMarkdown('\\[\n\\sum_{i=1}^n i\n\\]')
    expect(backslashBlock).toContain('katex-display')
  })

  it('代码里的公式不解析，公式内容不会被当成 HTML 注入', () => {
    expect(renderMarkdown('`$x^2$`')).not.toContain('katex')
    expect(renderMarkdown('```\n$$x^2$$\n```')).not.toContain('katex')
    expect(renderMarkdown('$<img src=x onerror=alert(1)>$')).not.toContain('<img')
  })

  it('空输入返回空串', () => {
    expect(renderMarkdown('')).toBe('')
    expect(renderMarkdown('   ')).toBe('')
    expect(renderMarkdown(null)).toBe('')
    expect(renderMarkdownInline(undefined)).toBe('')
  })
})

describe('LaTeX 安全回归', () => {
  const dangerous = [
    '\\href{javascript:alert(1)}{x}',
    '\\htmlStyle{color:red}{x}',
    '\\htmlClass{evil}{x}',
    '\\htmlId{evil}{x}',
    '\\htmlData{evil=x}{y}',
    '\\url{javascript:alert(1)}',
    '\\includegraphics{https://evil.example/x.png}',
    '\\def\\foo{<img src=x onerror=alert(1)>}\\foo'
  ]

  it('trust=false 下危险命令不产生可执行/外链/样式注入输出', () => {
    for (const tex of dangerous) {
      const html = renderMarkdown(`$${tex}$`)

      expect(html).not.toContain('<img')
      expect(html).not.toContain('<script')
      const doc = new DOMParser().parseFromString(html, 'text/html')
      expect(doc.querySelector('a')).toBeNull()
      expect(doc.querySelector('img')).toBeNull()
      expect(doc.querySelector('script')).toBeNull()
      expect(doc.querySelector('[onerror], [onload], [onclick]')).toBeNull()
      expect(doc.querySelector('.evil')).toBeNull()
      expect(doc.querySelector('[style*="color:red"]')).toBeNull()
    }
  })

  it('公式与原始 HTML 混排：KaTeX 占位注入后不会带出未净化 HTML', () => {
    const html = renderMarkdown(
      '公式 $E=mc^2$ 和 <img src=x onerror=alert(1)> <script>alert(2)</script>'
    )

    expect(html).toContain('katex')
    expect(html).not.toContain('<img')
    expect(html).not.toContain('<script')
    const doc = new DOMParser().parseFromString(html, 'text/html')
    expect(doc.querySelector('img')).toBeNull()
    expect(doc.querySelector('script')).toBeNull()
    expect(doc.querySelector('[onerror]')).toBeNull()
  })

  it('公式内的 HTML 文本不会被当成标签或链接', () => {
    const html = renderMarkdown('$<a href="javascript:alert(1)">x</a>$')

    expect(html).not.toContain('<a ')
    expect(html).not.toContain('href="javascript:')
  })
})
