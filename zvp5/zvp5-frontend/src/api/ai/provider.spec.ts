import { describe, expect, it } from 'vitest'
import {
  buildStreamChatPayload,
  buildSubmitRunPayload,
  extractProviderFromModel,
  extractProviders,
  filterModelsByProvider,
  modelMatchesProvider,
  providerStorageKey,
  readSavedProvider,
  reconcileSavedProvider,
  resolveModelForProvider,
  resolveProviderModel,
  writeSavedProvider
} from './provider'

function createMemoryStorage(initial: Record<string, string> = {}) {
  const store = new Map(Object.entries(initial))
  return {
    getItem: (key: string) => store.get(key) ?? null,
    setItem: (key: string, value: string) => {
      store.set(key, value)
    },
    removeItem: (key: string) => {
      store.delete(key)
    }
  }
}

describe('provider 纯逻辑辅助', () => {
  const models = [
    { id: 'team/glm-4.6v-flash', owned_by: 'team' },
    { id: 'team/qwen-max', owned_by: 'team' },
    { id: 'shared/gpt-4o-mini', owned_by: 'shared' },
    { id: 'deepseek-chat', owned_by: 'deepseek' }
  ]

  it('extractProviderFromModel 仅从 provider/model 前缀解析服务商', () => {
    expect(extractProviderFromModel('team/glm-4.6v-flash')).toBe('team')
    expect(extractProviderFromModel(' shared/gpt-4o ')).toBe('shared')
    expect(extractProviderFromModel('deepseek-chat')).toBe('')
    expect(extractProviderFromModel('/bad')).toBe('')
    expect(extractProviderFromModel(null)).toBe('')
  })

  it('extractProviders 去重提取模型列表中的全部服务商', () => {
    expect(extractProviders(models)).toEqual(['team', 'shared', 'deepseek'])
  })

  it('filterModelsByProvider 在自动模式保留全部模型，指定时按服务商过滤', () => {
    expect(filterModelsByProvider(models, '')).toHaveLength(4)
    expect(filterModelsByProvider(models, 'team').map((item) => item.id)).toEqual([
      'team/glm-4.6v-flash',
      'team/qwen-max'
    ])
    expect(filterModelsByProvider(models, 'deepseek').map((item) => item.id)).toEqual([
      'deepseek-chat'
    ])
  })

  it('modelMatchesProvider 校验模型与服务商是否兼容', () => {
    expect(modelMatchesProvider('team/glm-4.6v-flash', 'team', models)).toBe(true)
    expect(modelMatchesProvider('shared/gpt-4o-mini', 'team', models)).toBe(false)
    expect(modelMatchesProvider('deepseek-chat', 'deepseek', models)).toBe(true)
    expect(modelMatchesProvider('deepseek-chat', 'team', models)).toBe(false)
    expect(modelMatchesProvider('shared/gpt-4o-mini', '', models)).toBe(true)
  })

  it('resolveModelForProvider 在切换服务商时保留兼容模型或纠正不兼容模型', () => {
    expect(resolveModelForProvider(models, 'team', 'team/qwen-max')).toEqual({
      model: 'team/qwen-max',
      changed: false
    })
    expect(resolveModelForProvider(models, 'shared', 'team/qwen-max')).toEqual({
      model: 'shared/gpt-4o-mini',
      changed: true
    })
    expect(resolveModelForProvider(models, 'missing', 'team/qwen-max')).toEqual({
      model: '',
      changed: true
    })
  })

  it('buildSubmitRunPayload：自动模式或非管理员不带 provider，管理员显式选择时携带 provider', () => {
    const autoPayload = buildSubmitRunPayload('你好', {
      clientMsgId: 'k1',
      attachmentOids: ['att1'],
      provider: ''
    })
    expect(autoPayload).toEqual({
      content: '你好',
      client_msg_id: 'k1',
      attachment_oids: ['att1']
    })
    expect('provider' in autoPayload).toBe(false)

    const nonAdminPayload = buildSubmitRunPayload('你好', {
      clientMsgId: 'k2',
      provider: 'team',
      isAdmin: false
    })
    expect(nonAdminPayload).toEqual({ content: '你好', client_msg_id: 'k2' })
    expect('provider' in nonAdminPayload).toBe(false)

    const adminPayload = buildSubmitRunPayload('你好', {
      clientMsgId: 'k3',
      provider: '  team  ',
      isAdmin: true
    })
    expect(adminPayload).toEqual({
      content: '你好',
      client_msg_id: 'k3',
      provider: 'team'
    })

    const inlinePayload = buildSubmitRunPayload('看图', {
      inlineImages: [{ id: ' img-1 ', dataUrl: 'data:image/png;base64,AA' }]
    })
    expect(inlinePayload).toEqual({
      content: '看图',
      inline_images: [{ id: 'img-1', data_url: 'data:image/png;base64,AA' }]
    })
  })

  it('buildStreamChatPayload：仅在显式 provider 时附带字段', () => {
    const plain = buildStreamChatPayload({
      model: 'gpt-4o',
      messages: [{ role: 'user', content: 'hi' }]
    })
    expect(plain).toEqual({
      model: 'gpt-4o',
      messages: [{ role: 'user', content: 'hi' }],
      stream: true
    })
    expect('provider' in plain).toBe(false)

    const withProvider = buildStreamChatPayload({
      model: 'gpt-4o',
      messages: [{ role: 'user', content: 'hi' }],
      provider: 'shared',
      isAdmin: true
    })
    expect(withProvider).toEqual({
      model: 'gpt-4o',
      messages: [{ role: 'user', content: 'hi' }],
      stream: true,
      provider: 'shared'
    })
  })

  it('管理员持久化读/写与可用性核对回退', () => {
    const storage = createMemoryStorage()
    expect(providerStorageKey('u1')).toBe('zvms.ai.provider.u1')

    writeSavedProvider('u1', 'team', storage)
    expect(readSavedProvider('u1', storage)).toBe('team')

    expect(reconcileSavedProvider('team', ['team', 'shared'])).toEqual({
      provider: 'team',
      fellBack: false,
      previousProvider: ''
    })
    expect(reconcileSavedProvider('legacy', ['team', 'shared'])).toEqual({
      provider: '',
      fellBack: true,
      previousProvider: 'legacy'
    })

    writeSavedProvider('u1', '', storage)
    expect(readSavedProvider('u1', storage)).toBe('')
  })

  it('显式 provider 时按裸名重解析：目标有同名模型就兼容，没有才冲突', () => {
    const withReplacement = [
      ...models,
      { id: 'shared/deepseek-chat', owned_by: 'shared' },
      { id: 'team/deepseek-chat', owned_by: 'team' }
    ]
    const resolved = resolveProviderModel('shared/deepseek-chat', 'team', withReplacement)
    expect(resolved.conflict).toBe('compatible')
    expect(resolved.reResolved).toBe(true)
    expect(resolved.bareModel).toBe('deepseek-chat')
    expect(resolved.targetModelId).toBe('team/deepseek-chat')
    expect(modelMatchesProvider('shared/deepseek-chat', 'team', withReplacement)).toBe(true)

    const missing = resolveProviderModel('shared/deepseek-chat', 'other', withReplacement)
    expect(missing.conflict).toBe('mismatch')
    expect(modelMatchesProvider('shared/deepseek-chat', 'other', withReplacement)).toBe(false)
  })

  it('前缀服务商已从目录删除时不承诺重解析', () => {
    const resolved = resolveProviderModel('deleted-provider/deepseek-chat', 'team', models)
    expect(resolved.conflict).toBe('unknown')
    expect(resolved.reResolved).toBe(false)
  })
})
