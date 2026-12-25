import katex from 'katex'
import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  MARKDOWN_MAX_CHARS,
  clearMarkdownRenderCache,
  renderMarkdown
} from './markdown'

describe('Pro markdown 链接安全', () => {
  it('拒绝协议相对外链，不生成 href', () => {
    const html = renderMarkdown('[点我](//evil.com/path)')
    expect(html).not.toContain('href=')
    expect(html).not.toContain('evil.com')
    expect(html).toContain('点我')
  })

  it('允许站内单斜杠路径', () => {
    const html = renderMarkdown('[站内](/activities/1)')
    expect(html).toContain('href="/activities/1"')
  })

  it('允许 https 与 mailto', () => {
    expect(renderMarkdown('[官网](https://zvms.example)')).toContain(
      'href="https://zvms.example"'
    )
    expect(renderMarkdown('[邮件](mailto:a@example.com)')).toContain(
      'href="mailto:a@example.com"'
    )
  })

  it('拒绝 javascript: 与相对裸串', () => {
    expect(renderMarkdown('[x](javascript:alert(1))')).not.toContain('href=')
    expect(renderMarkdown('[x](relative/path)')).not.toContain('href=')
  })

  it('原始 HTML 始终被转义', () => {
    expect(renderMarkdown('<img src=x onerror=alert(1)>')).not.toContain('<img')
  })

  it('链接查询串只转义一次，URL 中的下划线与星号不被强调破坏', () => {
    const html = renderMarkdown('[查询](https://zvms.example/a_b_c?x=1&y=2)')
    expect(html).toContain('href="https://zvms.example/a_b_c?x=1&amp;y=2"')
    expect(html).not.toContain('&amp;amp;')
    expect(html).not.toContain('<em>')
    expect(html).not.toContain('<strong>')
    const star = renderMarkdown('[星号](https://zvms.example/a*b*c)')
    expect(star).toContain('href="https://zvms.example/a*b*c"')
    expect(star).not.toContain('<em>')
  })

  it('支持中文与带括号的 URL', () => {
    expect(renderMarkdown('[文档](https://zvms.example/中文_(测试)?a=1&b=2)')).toContain(
      'href="https://zvms.example/中文_(测试)?a=1&amp;b=2"'
    )
    expect(renderMarkdown('[邮件](mailto:test+中文@example.com?subject=hi&body=1)')).toContain(
      'href="mailto:test+中文@example.com?subject=hi&amp;body=1"'
    )
  })

  it('拒绝危险协议与属性逃逸', () => {
    const inputs = [
      '[x](javascript:alert(1))',
      '[x](data:text/html,<script>alert(1)</script>)',
      '[x](vbscript:msgbox(1))',
      '[x](https://a.example/" onclick="alert(1))',
      '[<img src=x onerror=alert(1)>](https://a.example)'
    ]
    for (const input of inputs) {
      const html = renderMarkdown(input)
      expect(html).not.toMatch(/href="\s*(javascript|data|vbscript):/i)
      expect(html).not.toContain('" onclick="')
      const doc = new DOMParser().parseFromString(html, 'text/html')
      for (const element of Array.from(doc.body.querySelectorAll('*'))) {
        expect(element.getAttribute('onclick')).toBeNull()
      }
      expect(html).not.toContain('<img')
    }
  })
})

describe('Pro markdown 截断与缓存', () => {
  afterEach(() => {
    clearMarkdownRenderCache()
  })

  it('超过最大长度时截断并提示', () => {
    const source = `开头\n${'长'.repeat(MARKDOWN_MAX_CHARS + 100)}\n结尾标记`
    const html = renderMarkdown(source)
    expect(html).toContain('内容过长已截断')
    expect(html).not.toContain('结尾标记')
    expect(renderMarkdown('短文本')).not.toContain('内容过长已截断')
  })

  it('相同内容命中缓存，只解析一次', () => {
    clearMarkdownRenderCache()
    const spy = vi.spyOn(katex, 'renderToString')
    const source = '缓存测试 $a_1+b_2$'
    const first = renderMarkdown(source)
    const second = renderMarkdown(source)
    expect(second).toBe(first)
    expect(spy).toHaveBeenCalledTimes(1)
    spy.mockRestore()
  })
})

describe('Pro markdown LaTeX 公式', () => {
  it('渲染行内 $...$ 与块级 $$...$$', () => {
    const inlineHtml = renderMarkdown('质能方程 $E=mc^2$')
    expect(inlineHtml).toContain('class="katex"')
    expect(inlineHtml).not.toContain('$E=mc^2$')

    const blockHtml = renderMarkdown('$$\n\\frac{a}{b}\n$$')
    expect(blockHtml).toContain('markdown-math-block')
    expect(blockHtml).toContain('katex-display')
  })

  it('兼容 \\(...\\) 与 \\[...\\] 定界符', () => {
    expect(renderMarkdown('斜边 \\(c=\\sqrt{a^2+b^2}\\)')).toContain('class="katex"')
    expect(renderMarkdown('\\[\n\\sum_{i=1}^n i\n\\]')).toContain('katex-display')
  })

  it('代码里的公式不解析，公式内容不会变成原始标签', () => {
    expect(renderMarkdown('`$x^2$`')).not.toContain('katex')
    expect(renderMarkdown('```\n$$x^2$$\n```')).not.toContain('katex')
    expect(renderMarkdown('$<img src=x onerror=alert(1)>$')).not.toContain('<img')
  })
})

describe('Pro markdown 直接视频引用', () => {
  it('白名单宣传片渲染为 video', () => {
    const html = renderMarkdown('![ZVP5 宣传片](/media/zvp5-intro.mp4)')

    expect(html).toContain('<video')
    expect(html).toContain('class="markdown-video"')
    expect(html).toContain('controls')
    expect(html).toContain('playsinline')
    expect(html).toContain('preload="metadata"')
    expect(html).toContain('src="/media/zvp5-intro.mp4"')
    expect(html).toContain('poster="/media/zvp5-intro-poster.jpg"')
    expect(html).toContain('aria-label="ZVP5 宣传片"')
  })

  it('接受纯文件名、media/、大小写与 ./', () => {
    const targets = [
      'zvp5-intro.mp4',
      'media/zvp5-intro.mp4',
      './zvp5-intro.mp4',
      './media/zvp5-intro.mp4',
      '/MEDIA/ZVP5-INTRO.MP4'
    ]
    for (const target of targets) {
      const html = renderMarkdown(`![宣传片](${target})`)
      expect(html).toContain('<video')
      expect(html).toContain('src="/media/zvp5-intro.mp4"')
    }
  })

  it('拒绝外部视频、路径穿越与其它文件名', () => {
    const targets = [
      'https://evil.com/zvp5-intro.mp4',
      '//evil.com/zvp5-intro.mp4',
      '../media/zvp5-intro.mp4',
      './/media/zvp5-intro.mp4',
      '/media/other.mp4',
      'zvp5-intro.mp4?x=1'
    ]
    for (const target of targets) {
      const html = renderMarkdown(`![x](${target})`)
      expect(html).not.toContain('<video')
    }
  })

  it('alt 被安全转义且不产生额外标签', () => {
    const html = renderMarkdown('![<script>alert(1)</script>](zvp5-intro.mp4)')

    expect(html).toContain('<video')
    expect(html).not.toContain('<script')
    expect(html).toContain('&lt;script&gt;')
  })
})
