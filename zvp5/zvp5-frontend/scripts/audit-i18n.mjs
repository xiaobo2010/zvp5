import { readdirSync, readFileSync } from 'node:fs'
import { join, relative, resolve } from 'node:path'
import * as ts from 'typescript'

const projectRoot = resolve(import.meta.dirname, '..')
const sourceRoot = join(projectRoot, 'src')
const lazyRoots = new Set(['activity', 'ai', 'manage', 'server'])
const cjkPattern = /[\u3400-\u9fff]/
const nonDisplayLiterals = new Map([
  [
    'src/views/activity/VolunteerRegister.vue',
    new Set(['校内', '校外', '社会实践', '学号', '编号', '姓名', '时长', '小时', '模式', '备注'])
  ],
  ['src/components/manage/ZAttachmentAudit.vue', new Set(['需要密码验证后才能继续'])],
  ['src/components/manage/ZBanRules.vue', new Set(['内置'])]
])

function isNonDisplayLiteral(path, text) {
  const normalized = path.replaceAll('\\', '/')
  for (const [suffix, literals] of nonDisplayLiterals) {
    if (normalized.endsWith(suffix) && literals.has(text)) return true
  }
  return false
}

function sourceFiles(dir) {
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

function scriptSource(path, source) {
  if (!path.endsWith('.vue')) return source
  return [...source.matchAll(/<script\b[^>]*>([\s\S]*?)<\/script>/gi)]
    .map((match) => match[1] ?? '')
    .join('\n')
}

function callName(node) {
  if (ts.isIdentifier(node.expression)) return node.expression.text
  if (ts.isPropertyAccessExpression(node.expression)) return node.expression.name.text
  return ''
}

function messageRoot(node) {
  let value = null
  if (ts.isStringLiteralLike(node)) value = node.text
  if (ts.isTemplateExpression(node)) value = node.head.text
  if (!value) return null
  const root = value.slice(0, value.indexOf('.'))
  return lazyRoots.has(root) ? root : null
}

function keysInFile(path) {
  const source = scriptSource(path, readFileSync(path, 'utf8'))
  const parsed = ts.createSourceFile(path, source, ts.ScriptTarget.Latest, true)
  const keys = new Set()
  const visit = (node) => {
    if (ts.isCallExpression(node)) {
      const name = callName(node)
      if (name === 't' || name === '$t') {
        const key = node.arguments[0] && ts.isStringLiteralLike(node.arguments[0])
          ? node.arguments[0].text
          : null
        const root = key ? messageRoot(node.arguments[0]) : null
        if (key && root) keys.add(key)
      }
    }
    ts.forEachChild(node, visit)
  }
  visit(parsed)
  return keys
}

function hardcodedTemplateText(path, source) {
  if (!path.endsWith('.vue')) return []
  const start = source.search(/<template\b/i)
  const end = source.lastIndexOf('</template>')
  if (start < 0 || end < 0) return []
  return source
    .slice(start, end)
    .replace(/<!--[\s\S]*?-->/g, '')
    .split(/\r?\n/)
    .map((line, index) => ({
      text: line
        .replace(/\{\{[\s\S]*?\}\}/g, ' ')
        .replace(/<[^>]+>/g, ' ')
        .replace(/\s+/g, ' ')
        .trim(),
      line: index + source.slice(0, start).split(/\r?\n/).length
    }))
    .filter((entry) => cjkPattern.test(entry.text))
}

function hardcodedScriptText(path, source) {
  const scripts = [...source.matchAll(/<script\b[^>]*>([\s\S]*?)<\/script>/gi)]
    .map((match) => match[1] ?? '')
    .join('\n')
  const parsed = ts.createSourceFile(path, scripts, ts.ScriptTarget.Latest, true)
  const entries = []
  const visit = (node) => {
    if (
      ts.isStringLiteralLike(node) &&
      cjkPattern.test(node.text) &&
      !isNonDisplayLiteral(path, node.text)
    ) {
      entries.push(node.text)
    }
    ts.forEachChild(node, visit)
  }
  visit(parsed)
  return entries
}

const byArea = new Map()
const details = []
for (const path of sourceFiles(sourceRoot)) {
  const keys = keysInFile(path)
  if (keys.size === 0) continue
  const display = relative(projectRoot, path).replaceAll('\\', '/')
  const parts = display.split('/')
  const area = parts[1] === 'components' || parts[1] === 'views'
    ? `${parts[0]}/${parts[1]}/${parts[2]}`
    : `${parts[0]}/${parts[1]}`
  const counts = byArea.get(area) ?? new Map()
  for (const key of keys) {
    const root = key.slice(0, key.indexOf('.'))
    counts.set(root, (counts.get(root) ?? 0) + 1)
  }
  byArea.set(area, counts)
  details.push({ path: display, keys: [...keys].sort() })
}

for (const [area, counts] of [...byArea].sort(([a], [b]) => a.localeCompare(b))) {
  console.log(`${area}: ${[...counts].map(([root, count]) => `${root}=${count}`).join(' ')}`)
}

if (process.argv.includes('--details')) {
  for (const entry of details) {
    console.log(`\n${entry.path}`)
    for (const key of entry.keys) console.log(`  ${key}`)
  }
}

if (process.argv.includes('--hardcoded')) {
  console.log('\nHardcoded Chinese')
  for (const path of sourceFiles(sourceRoot)) {
    const source = readFileSync(path, 'utf8')
    const display = relative(projectRoot, path).replaceAll('\\', '/')
    for (const entry of hardcodedTemplateText(path, source)) {
      console.log(`${display}:${entry.line}: ${entry.text}`)
    }
    for (const text of hardcodedScriptText(path, source)) {
      console.log(`${display}: ${text}`)
    }
  }
}
