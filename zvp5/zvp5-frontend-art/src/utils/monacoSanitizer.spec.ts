import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import DOMPurify from 'dompurify'
import { describe, expect, it, vi } from 'vitest'
// @ts-expect-error Monaco does not publish declarations for this internal browser module.
import { sanitizeHtml, safeSetInnerHtml } from 'monaco-editor/base/browser/domSanitize.js'

describe('Monaco 实际 HTML 净化器（不 mock）', () => {
  it('使用外部已修复的 DOMPurify，避免重新引入包内嵌的旧源码', () => {
    const require = createRequire(import.meta.url)
    const source = readFileSync(
      require.resolve('monaco-editor/base/browser/domSanitize.js'),
      'utf8'
    )

    expect(source).toContain("from 'dompurify'")
    expect(source).not.toContain("from './dompurify/dompurify.js'")
  })

  it('保留正常富文本，同时移除脚本、事件属性和危险链接', () => {
    const node = document.createElement('div')
    node.innerHTML = String(
      sanitizeHtml(
        '<p><strong>说明</strong><a href="https://example.com/">文档</a></p>' +
          '<img src="https://example.com/image.png" onerror="alert(1)">' +
          '<a href="javascript:alert(1)">危险链接</a><script>alert(1)</script>'
      )
    )

    expect(node.querySelector('strong')?.textContent).toBe('说明')
    expect(node.querySelector('a')?.getAttribute('href')).toBe('https://example.com/')
    expect(node.querySelector('script')).toBeNull()
    expect(node.querySelector('[onerror]')).toBeNull()
    expect(node.querySelector('a[href^="javascript:"]')).toBeNull()
  })

  it('编辑器 DOM 写入路径也使用同样的净化规则', () => {
    const node = document.createElement('div')
    safeSetInnerHtml(node, '<code>safe</code><img src="x" onerror="alert(1)">')

    expect(node.querySelector('code')?.textContent).toBe('safe')
    expect(node.querySelector('[onerror]')).toBeNull()
  })

  it('Monaco 的临时 hook 不会读取或清除应用的 hook', () => {
    const hook = vi.fn()
    DOMPurify.addHook('afterSanitizeAttributes', hook)
    try {
      sanitizeHtml('<p>editor</p>')
      expect(hook).not.toHaveBeenCalled()

      DOMPurify.sanitize('<p>application</p>')
      expect(hook).toHaveBeenCalled()
    } finally {
      DOMPurify.removeHook('afterSanitizeAttributes')
    }
  })
})

describe('SAFE_FOR_TEMPLATES 二次解析回归', () => {
  it.each([
    '<form><div>{</form><form>{constructor.constructor("alert(1)")()}</form>}',
    '<b><i>}<x></x>}{</i>{constructor.constructor("alert(1)")()}</b>}',
    '<p>{{constructor.constructor("alert(1)")()}}</p>'
  ])('净化后重新解析不会恢复模板表达式：%s', (payload) => {
    const node = document.createElement('div')
    node.innerHTML = DOMPurify.sanitize(payload, { SAFE_FOR_TEMPLATES: true })
    const walker = document.createTreeWalker(node, NodeFilter.SHOW_TEXT)
    while (walker.nextNode()) {
      expect(walker.currentNode.textContent).not.toMatch(/{{|}}/)
    }
  })
})
