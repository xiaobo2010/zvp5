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
