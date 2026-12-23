import { describe, expect, it } from 'vitest'
import { renderMarkdown } from './markdown'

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
