import { describe, expect, it, vi } from 'vitest'
import { baseCompile } from '@intlify/message-compiler'
import { createI18n } from 'vue-i18n'
import { readdirSync, readFileSync } from 'node:fs'
import { join, resolve } from 'node:path'
import * as ts from 'typescript'
import i18n, { ensureLocaleForPath } from '@/i18n'
import { zhCN } from './index'
import {
  LAZY_NAMESPACES,
  isCorePath,
  loadNamespace,
  namespacesForPath
} from './namespaces'

// 只读路由表，不真正导航；维护守卫的请求统一 mock 掉，避免测试触网。
vi.mock('@/api/system/maintenance.ts', () => ({
  getMaintenanceStatus: vi.fn()
}))
vi.mock('@/api', () => ({ default: {} }))

function leaves(value: unknown, out: Array<{ key: string; message: string }> = []) {
  if (typeof value === 'string') {
    return out
  }
  if (value && typeof value === 'object') {
    for (const [key, child] of Object.entries(value as Record<string, unknown>)) {
      if (typeof child === 'string') {
        out.push({ key, message: child })
      } else if (child && typeof child === 'object') {
        leaves(child, out)
      }
    }
  }
  return out
}

function messageKeys(value: unknown, prefix = '', out = new Set<string>()): Set<string> {
  if (typeof value === 'string') {
    out.add(prefix)
    return out
  }
  if (value && typeof value === 'object') {
    for (const [key, child] of Object.entries(value as Record<string, unknown>)) {
      messageKeys(child, prefix ? `${prefix}.${key}` : key, out)
    }
  }
  return out
}

function sourceFiles(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const path = join(dir, entry.name)
    if (entry.isDirectory()) {
      return entry.name === 'i18n' ? [] : sourceFiles(path)
    }
    if (!/\.(?:ts|vue)$/.test(entry.name) || /\.spec\.ts$/.test(entry.name)) {
      return []
    }
    return [path]
  })
}

function scriptSource(path: string, source: string): string {
  if (!path.endsWith('.vue')) {
    return source
  }
  const scripts = [...source.matchAll(/<script\b[^>]*>([\s\S]*?)<\/script>/gi)]
    .map((match) => match[1] ?? '')
    .join('\n')
  const templateStart = source.search(/<template\b/i)
  const templateEnd = source.lastIndexOf('</template>')
  if (templateStart < 0 || templateEnd < 0) {
    return scripts
  }
  const template = source.slice(templateStart, templateEnd)
  const expressions = [
    ...template.matchAll(/\{\{([\s\S]*?)\}\}/g),
    ...template.matchAll(
      /\s(?::|@|v-[\w-]+(?::[\w.-]+)?(?:\.\w+)*)=["']([\s\S]*?)["']/g
    )
  ]
    .map((match) => match[1] ?? '')
    .filter(Boolean)
  return `${scripts}\n${expressions.map((expression) => `${expression};`).join('\n')}`
}

function calleeName(node: ts.CallExpression): string {
  if (ts.isIdentifier(node.expression)) {
    return node.expression.text
  }
  if (ts.isPropertyAccessExpression(node.expression)) {
    return node.expression.name.text
  }
  return ''
}

interface StaticText {
  value: string
  exact: boolean
}

function staticText(node: ts.Node | undefined, constants: Map<string, string>): StaticText | null {
  if (!node) return null
  if (ts.isStringLiteralLike(node)) return { value: node.text, exact: true }
  if (ts.isTemplateExpression(node)) return { value: node.head.text, exact: false }
  if (ts.isIdentifier(node)) {
    const value = constants.get(node.text)
    return value === undefined ? null : { value, exact: true }
  }
  if (ts.isParenthesizedExpression(node) || ts.isAsExpression(node)) {
    return staticText(node.expression, constants)
  }
  if (ts.isBinaryExpression(node) && node.operatorToken.kind === ts.SyntaxKind.PlusToken) {
    const left = staticText(node.left, constants)
    if (!left) return null
    const right = staticText(node.right, constants)
    if (!left.exact || !right) {
      return { value: left.value, exact: false }
    }
    return {
      value: left.value + right.value,
      exact: right.exact
    }
  }
  return null
}

function messageReferences(source: string): {
  keys: string[]
  prefixes: string[]
} {
  const parsed = ts.createSourceFile('audit.ts', source, ts.ScriptTarget.Latest, true)
  const constants = new Map<string, string>()
  const keys = new Set<string>()
  const prefixes = new Set<string>()
  const roots = new Set(Object.keys(zhCN))
  const collectConstants = (node: ts.Node) => {
    if (
      ts.isVariableDeclaration(node) &&
      ts.isIdentifier(node.name) &&
      node.initializer &&
      ts.isStringLiteralLike(node.initializer)
    ) {
      constants.set(node.name.text, node.initializer.text)
    }
    ts.forEachChild(node, collectConstants)
  }
  collectConstants(parsed)
  const addReference = (node: ts.Node | undefined) => {
    const text = staticText(node, constants)
    if (!text) return
    const root = text.value.slice(0, text.value.indexOf('.'))
    if (!root || !roots.has(root)) return
    if (text.exact) {
      keys.add(text.value)
    } else {
      prefixes.add(text.value)
    }
  }
  const visit = (node: ts.Node) => {
    if (ts.isCallExpression(node)) {
      const name = calleeName(node)
      if (name === 't' || name === '$t') {
        addReference(node.arguments[0])
      }
      if (name === 'resolveErrorMessage') {
        addReference(node.arguments[1])
      }
    }
    if (
      ts.isPropertyAssignment(node) &&
      ts.isIdentifier(node.name) &&
      /(?:title|unit|label)Key$/.test(node.name.text)
    ) {
      addReference(node.initializer)
    }
    ts.forEachChild(node, visit)
  }
  visit(parsed)
  return { keys: [...keys], prefixes: [...prefixes] }
}

// vue-i18n 的消息体同时也是模板语法:`@` 是链接消息前缀,`|` 是复数分隔,
// `{}` 是插值。文案里出现裸 `@`(典型是 root@host)时,开发构建会把编译错误
// 输出到 console 后回退原文,生产构建则直接抛 CompileError —— 本轮 SSH 终端页
// 就是 `root@127.0.0.1` 让 t('server.ssh.authScene') 抛错、授权框永远打不开。
// 这里直接用编译器收集每条文案的 onError,不依赖运行时是否回退。
describe('locale messages', () => {
  const messages = leaves(zhCN)

  it('every message compiles without syntax errors', () => {
    const failures: string[] = []
    for (const { key, message } of messages) {
      const errors: string[] = []
      baseCompile(message, {
        onError: (error) => errors.push(`${error.name}:${error.message}`)
      })
      if (errors.length > 0) {
        failures.push(`${key} => ${errors.join(' | ')}`)
      }
    }
    expect(failures).toEqual([])
  })

  it('every referenced literal key exists in the message tree', () => {
    const defined = messageKeys(zhCN)
    const definedList = [...defined]
    const missing = sourceFiles(resolve(process.cwd(), 'src')).flatMap((path) => {
      const source = scriptSource(path, readFileSync(path, 'utf8'))
      const references = messageReferences(source)
      const display = path.slice(process.cwd().length + 1)
      return references.keys
        .filter((key) => !defined.has(key))
        .map((key) => `${display} => ${key}`)
        .concat(
          references.prefixes
            .filter((prefix) => !definedList.some((key) => key.startsWith(prefix)))
            .map((prefix) => `${display} => ${prefix}*`)
        )
    })
    expect(missing).toEqual([])
  }, 15000)

  it('renders the SSH auth scene with the selected target', () => {
    const i18n = createI18n({
      locale: 'zh-CN',
      fallbackLocale: 'zh-CN',
      messages: { 'zh-CN': zhCN },
      legacy: false
    })
    // 目标展示串由服务端下发,可能自带 @;插值数据不参与模板解析。
    expect(i18n.global.t('server.ssh.authScene', { target: 'root@192.0.2.11' })).toContain(
      'root@192.0.2.11'
    )
  })
})

describe('lazy locale namespaces', () => {
  it('loads every lazy namespace into a non-empty message tree', async () => {
    for (const name of LAZY_NAMESPACES) {
      const messages = await loadNamespace(name)
      expect(Object.keys(messages)).toEqual([name])
      const tree = messages[name] as Record<string, unknown>
      expect(tree).toBeTypeOf('object')
      expect(Object.keys(tree).length).toBeGreaterThan(0)
    }
  })

  it('serves core messages from the initial bundle without awaiting anything', () => {
    expect(i18n.global.te('common.fetchFailed')).toBe(true)
    expect(i18n.global.te('nav.banned.title')).toBe(true)
  })

  it('merges the ai dictionary when entering /ai', async () => {
    expect(i18n.global.te('ai.chat.model')).toBe(false)
    await ensureLocaleForPath('/ai/chat')
    expect(i18n.global.te('ai.chat.model')).toBe(true)
    expect(i18n.global.t('ai.chat.model')).toBe('模型')
  })

  it('skips the login page and covers every other top-level route', async () => {
    expect(namespacesForPath('/user/login')).toEqual([])
    const { default: router } = await import('@/router')
    const paths = router.options.routes.map((route) => route.path)
    expect(paths.length).toBeGreaterThan(0)
    const uncovered = paths.filter(
      (path) => namespacesForPath(path).length === 0 && !isCorePath(path)
    )
    expect(uncovered).toEqual([])
  }, 30000)

  it('loads the ai dictionary on the pages that quote ai.* outside /ai', () => {
    // 这些页面引用了 ai.* 文案（额度入口、OCR、选人框、Markdown 的 AI 对话框），
    // 不加载 ai 字典就会显示原始 key。
    for (const path of ['/manage', '/group', '/activity', '/activities', '/user', '/user/123']) {
      expect(namespacesForPath(path)).toContain('ai')
    }
  })

  it('loads manage.* messages used by the standalone activity pages', () => {
    // 活动详情/成员/登记组件复用了 manage.exports、manage.upload、
    // manage.personalPanel 与 manage.groupDetails，漏载后会在页面上显示原始 key。
    for (const path of ['/activity', '/activity/details/1', '/activities', '/activities/mine']) {
      expect(namespacesForPath(path)).toContain('manage')
    }
  })

  it('loads manage.reauth consumed by the AI key administration page', () => {
    expect(namespacesForPath('/ai/keys')).toContain('manage')
  })

  it('loads server.auth consumed by the AI chat authentication dialog', () => {
    expect(namespacesForPath('/ai/chat')).toContain('server')
  })
})
