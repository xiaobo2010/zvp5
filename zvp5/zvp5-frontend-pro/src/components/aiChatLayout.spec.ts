import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

const chatSource = readFileSync(resolve(process.cwd(), 'src/components/AiChatPanel.vue'), 'utf8')
const viewSource = readFileSync(resolve(process.cwd(), 'src/views/AiGatewayView.vue'), 'utf8')
const tabsSource = readFileSync(resolve(process.cwd(), 'src/components/AnimatedTabs.vue'), 'utf8')
const siteNavSource = readFileSync(resolve(process.cwd(), 'src/components/SiteNav.vue'), 'utf8')

describe('移动端布局回归约束', () => {
  it('390px 下模型/服务商 select 不受桌面 flex-basis 撑高', () => {
    expect(chatSource).toContain('.control-row > .model-select')
    expect(chatSource).toContain('.control-row > .provider-select')
    expect(chatSource).toMatch(
      /\.control-row > \.model-select,[\s\S]*?flex: none;[\s\S]*?min-height: 44px;/
    )
  })

  it('会话模型说明可换行，不靠右侧裁切或省略号掩盖', () => {
    const block = chatSource.match(/\.control-session \{([\s\S]*?)\}/)
    expect(block?.[1]).toContain('white-space: normal')
    expect(block?.[1]).toContain('overflow-wrap: anywhere')
    expect(block?.[1]).not.toContain('text-overflow: ellipsis')
  })

  it('聊天控制区允许收缩，避免内部内容顶出右边界', () => {
    expect(chatSource).toMatch(/\.chat-controls \{[\s\S]*?min-width: 0;/)
    expect(chatSource).toMatch(/\.control-row \{[\s\S]*?min-width: 0;/)
  })

  it('移动副标题使用精简文案，桌面文案保留完整语义', () => {
    expect(viewSource).toContain('ai-gateway__subtitle--desktop')
    expect(viewSource).toContain('ai-gateway__subtitle--mobile')
    expect(viewSource).toContain('只读管理控制台 · 密钥、模型、额度与调用观测')
    expect(viewSource).toContain('只读控制台 · 密钥、模型、额度与调用')
    expect(viewSource).toMatch(
      /@media \(max-width: 640px\)[\s\S]*?\.ai-gateway__subtitle--desktop \{\s*display: none;/
    )
  })

  it('顶部 tabs 保持横滑能力，移动端给出继续滑动的渐隐提示', () => {
    expect(tabsSource).toContain('overflow-x: auto')
    expect(tabsSource).toContain('scrollbar-width: none')
    expect(viewSource).toMatch(
      /@media \(max-width: 640px\)[\s\S]*?\.ai-gateway__tabs::after/
    )
    expect(viewSource).toContain('scroll-snap-type: x proximity')
  })

  it('全局导航与会话抽屉是两个入口，aria-label 明确区分', () => {
    expect(siteNavSource).toContain('打开导航菜单')
    expect(chatSource).toContain("mobileSessionsOpen ? '关闭会话列表' : '打开会话列表'")
    expect(chatSource).toContain('aria-haspopup="dialog"')
  })

  it('短视口给工作区固定下限，消息区不被压成 0', () => {
    expect(chatSource).toMatch(
      /@media \(max-height: 700px\) and \(min-width: 769px\)[\s\S]*?\.ai-chat-panel \{\s*height: 480px;\s*min-height: 480px;/
    )
    expect(chatSource).toMatch(
      /@media \(max-height: 700px\) and \(min-width: 769px\)[\s\S]*?\.chat-list \{\s*min-height: 150px;/
    )
  })

  it('≤640 的 panel--chat 内边距不被后面的 .panel 规则覆盖', () => {
    expect(viewSource).toMatch(/\.panel\.panel--chat \{[\s\S]*?padding: var\(--space-3\);/)
  })

  it('抽屉在移动转桌面时自动关闭并解锁 body', () => {
    expect(chatSource).toContain("matchMedia('(min-width: 769px)')")
    expect(chatSource).toContain('closeMobileSessions(false)')
    expect(chatSource).toContain('desktopMediaQuery?.removeEventListener')
  })

  it('selectSession 走统一 close 函数，不直接改抽屉状态', () => {
    const block = chatSource.match(/async function selectSession\([\s\S]*?\n\}/)
    expect(block?.[0]).toContain('closeMobileSessions()')
    expect(block?.[0]).not.toContain('mobileSessionsOpen.value = false')
  })
})
