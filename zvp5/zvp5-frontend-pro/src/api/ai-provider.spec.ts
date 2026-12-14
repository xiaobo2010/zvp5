import { describe, expect, it } from 'vitest'
import {
  bareModelName,
  filterModelsByProvider,
  modelMatchesProvider,
  modelProviderConflict,
  resolveProAiErrorCopy,
  resolveProviderModel
} from './ai-provider'

const MODELS = [
  { id: 'team/glm-4.6v-flash', owned_by: 'team' },
  { id: 'team/qwen-max', owned_by: 'team' },
  { id: 'team/gpt-4o-mini', owned_by: 'team' },
  { id: 'shared/gpt-4o-mini', owned_by: 'shared' },
  { id: 'deepseek-chat', owned_by: 'deepseek' }
]

describe('provider 切换与会话模型兼容', () => {
  it('裸名解析：取第一个斜杠之后的部分', () => {
    expect(bareModelName('team/glm-4.6v-flash')).toBe('glm-4.6v-flash')
    expect(bareModelName('deepseek-chat')).toBe('deepseek-chat')
    expect(bareModelName('')).toBe('')
  })

  it('前缀不同但目标服务商有同裸名模型时允许发送，并提示将重解析', () => {
    const resolution = resolveProviderModel('shared/gpt-4o-mini', 'team', MODELS)
    expect(resolution.conflict).toBe('compatible')
    expect(resolution.reResolved).toBe(true)
    expect(resolution.bareModel).toBe('gpt-4o-mini')
    expect(resolution.targetModelId).toBe('team/gpt-4o-mini')
    expect(modelMatchesProvider('shared/gpt-4o-mini', 'team', MODELS)).toBe(true)
  })

  it('目标服务商没有该裸名模型时才判为冲突', () => {
    const models = MODELS.filter((item) => item.id !== 'team/gpt-4o-mini')
    const resolution = resolveProviderModel('shared/gpt-4o-mini', 'team', models)
    expect(resolution.conflict).toBe('mismatch')
    expect(modelMatchesProvider('shared/gpt-4o-mini', 'team', models)).toBe(false)
    expect(modelProviderConflict('shared/gpt-4o-mini', 'team', models)).toBe('mismatch')
  })

  it('存量裸名在目录中能按 owned_by 判断，不会全误报', () => {
    expect(modelMatchesProvider('deepseek-chat', 'deepseek', MODELS)).toBe(true)
    expect(modelMatchesProvider('deepseek-chat', 'team', MODELS)).toBe(false)
    expect(resolveProviderModel('deepseek-chat', 'team', MODELS).conflict).toBe('mismatch')
  })

  it('目录里查不到的旧裸名按 unknown 放行', () => {
    const resolution = resolveProviderModel('retired-model', 'team', MODELS)
    expect(resolution.conflict).toBe('unknown')
    expect(modelMatchesProvider('retired-model', 'team', MODELS)).toBe(true)
  })

  it('前缀服务商已从目录删除时不承诺重解析，返回 unknown', () => {
    const resolution = resolveProviderModel('deleted-provider/glm-4.6v-flash', 'team', MODELS)
    expect(resolution.conflict).toBe('unknown')
    expect(resolution.reResolved).toBe(false)
    expect(resolution.targetModelId).toBe('')
    expect(modelMatchesProvider('deleted-provider/glm-4.6v-flash', 'team', MODELS)).toBe(true)
  })

  it('前缀仍在目录但目标没有同裸名模型时仍是冲突', () => {
    const models = MODELS.filter((item) => item.id !== 'team/gpt-4o-mini')
    const resolution = resolveProviderModel('known-provider/gpt-4o-mini', 'team', [
      ...models,
      { id: 'known-provider/other-model', owned_by: 'known-provider' }
    ])
    expect(resolution.conflict).toBe('mismatch')
  })

  it('同前缀直接兼容，不触发重解析提示', () => {
    const resolution = resolveProviderModel('team/qwen-max', 'team', MODELS)
    expect(resolution.conflict).toBe('compatible')
    expect(resolution.reResolved).toBe(false)
  })

  it('模型下拉按严格归属过滤，不因同名模型混入别家条目', () => {
    expect(filterModelsByProvider(MODELS, 'team').map((item) => item.id)).toEqual([
      'team/glm-4.6v-flash',
      'team/qwen-max',
      'team/gpt-4o-mini'
    ])
    expect(filterModelsByProvider(MODELS, 'shared').map((item) => item.id)).toEqual([
      'shared/gpt-4o-mini'
    ])
    expect(filterModelsByProvider(MODELS, '')).toHaveLength(MODELS.length)
  })

  it('自动模式不提示冲突', () => {
    expect(resolveProviderModel('shared/gpt-4o-mini', '', MODELS).conflict).toBe('compatible')
  })
})

describe('新增运行错误码文案', () => {
  it('服务商冲突与锁损坏都有明确文案', () => {
    const conflict = resolveProAiErrorCopy('AI_RUN_PROVIDER_CONFLICT', '', 409)
    expect(conflict.title).toContain('服务商')
    expect(conflict.hint).toContain('发送请求')

    const invalid = resolveProAiErrorCopy('AI_RUN_PROVIDER_LOCK_INVALID', '', 500)
    expect(invalid.title).toContain('锁定')
    expect(invalid.hint).toContain('新建会话')
  })

  it('动态码文案不再重复“请请”', () => {
    const copy = resolveProAiErrorCopy('AI_AGENT_TOTP_REQUIRED', '', 422)
    expect(copy.hint).not.toContain('请请')
    expect(copy.hint).toContain('动态码')
  })

  it('工具超时有独立文案', () => {
    const copy = resolveProAiErrorCopy('AI_AGENT_TOOL_TIMEOUT', '', 504)
    expect(copy.title).toContain('超时')
  })
})
