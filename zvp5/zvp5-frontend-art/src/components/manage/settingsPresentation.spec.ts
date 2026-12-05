import { describe, expect, it } from 'vitest'
import type { SystemSettingItem } from '@/api/system/settings'
import { plainSettingText, presentSetting } from './settingsPresentation'

function makeItem(overrides: Partial<SystemSettingItem> = {}): SystemSettingItem {
  return {
    key: 'ai.context_compact_ratio',
    value: 0.8,
    type: 'float',
    group: 'ai',
    label: '上下文压缩阈值',
    description: '会话占用达到窗口的该比例时自动压缩',
    min: null,
    max: null,
    options: null,
    updated_at: null,
    updated_by: null,
    ...overrides
  }
}

describe('设置项展示文案', () => {
  it('把设置键对应的术语改写成普通用户能理解的操作说明', () => {
    expect(presentSetting(makeItem())).toMatchObject({
      label: '对话过长时自动整理',
      description: '对话占用达到该比例时自动整理历史；0.8 表示 80%'
    })
  })

  it('未知文案也会兜底替换常见技术缩写', () => {
    expect(plainSettingText('OCR 与 LLM 共用 token 额度')).toBe('文字识别 与 AI 共用 用量额度')
  })
})
