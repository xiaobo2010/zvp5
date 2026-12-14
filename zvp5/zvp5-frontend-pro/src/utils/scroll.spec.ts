import { describe, expect, it } from 'vitest'
import {
  decideHistoryScroll,
  distanceFromBottom,
  isNearBottom,
  nextStickState,
  resolveScrollStick
} from './scroll'

describe('聊天贴底判断', () => {
  it('距离底部在容差内视为贴底', () => {
    expect(isNearBottom({ scrollTop: 900, clientHeight: 400, scrollHeight: 1300 })).toBe(true)
    expect(
      isNearBottom({ scrollTop: 836, clientHeight: 400, scrollHeight: 1300 })
    ).toBe(true)
  })

  it('上滑超过容差后停止自动跟随', () => {
    const metrics = { scrollTop: 200, clientHeight: 400, scrollHeight: 1300 }
    expect(distanceFromBottom(metrics)).toBe(700)
    expect(isNearBottom(metrics)).toBe(false)
    expect(nextStickState(metrics)).toBe(false)
  })

  it('内容不足一屏时不出现负距离', () => {
    expect(distanceFromBottom({ scrollTop: 0, clientHeight: 500, scrollHeight: 300 })).toBe(0)
    expect(isNearBottom({ scrollTop: 0, clientHeight: 500, scrollHeight: 300 })).toBe(true)
  })

  it('支持自定义容差', () => {
    const metrics = { scrollTop: 900, clientHeight: 400, scrollHeight: 1400 }
    expect(isNearBottom(metrics, 10)).toBe(false)
    expect(isNearBottom(metrics, 100)).toBe(true)
  })
})

describe('历史刷新后的滚动决策', () => {
  it('手动刷新时已上滑：保持阅读位置，只累计新消息', () => {
    expect(
      decideHistoryScroll({ wasSticky: false, previousCount: 60, nextCount: 61 })
    ).toEqual({ follow: false, newMessages: 1 })
  })

  it('上滑但条数没变：不滚底也不误报新消息', () => {
    expect(
      decideHistoryScroll({ wasSticky: false, previousCount: 60, nextCount: 60 })
    ).toEqual({ follow: false, newMessages: 0 })
  })

  it('原本贴底：刷新后继续贴底，不显示新消息计数', () => {
    expect(
      decideHistoryScroll({ wasSticky: true, previousCount: 60, nextCount: 61 })
    ).toEqual({ follow: true, newMessages: 0 })
  })

  it('首次加载不把已有消息算成“新消息”', () => {
    expect(
      decideHistoryScroll({ wasSticky: false, previousCount: 0, nextCount: 60 })
    ).toEqual({ follow: false, newMessages: 0 })
  })
})

describe('程序化平滑滚动', () => {
  const top = { scrollTop: 0, clientHeight: 400, scrollHeight: 1300 }
  const bottom = { scrollTop: 900, clientHeight: 400, scrollHeight: 1300 }

  it('滚动过程中的中间位置不改变跟随状态', () => {
    expect(resolveScrollStick(true, true, top)).toBe(true)
    expect(resolveScrollStick(true, false, bottom)).toBe(false)
  })

  it('滚动结束后按真实位置恢复', () => {
    expect(resolveScrollStick(false, false, bottom)).toBe(true)
    expect(resolveScrollStick(false, true, top)).toBe(false)
  })
})
