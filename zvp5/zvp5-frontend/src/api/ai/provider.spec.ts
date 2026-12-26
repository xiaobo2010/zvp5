import { describe, expect, it } from 'vitest'
import {
  buildStreamChatPayload,
  buildSubmitRunPayload,
  extractProviderFromModel
} from './provider'

describe('provider 纯逻辑辅助', () => {
  it('extractProviderFromModel 仅从 provider/model 前缀解析服务商', () => {
    expect(extractProviderFromModel('team/glm-4.6v-flash')).toBe('team')
    expect(extractProviderFromModel(' shared/gpt-4o ')).toBe('shared')
    expect(extractProviderFromModel('deepseek-chat')).toBe('')
    expect(extractProviderFromModel('/bad')).toBe('')
    expect(extractProviderFromModel(null)).toBe('')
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
})
