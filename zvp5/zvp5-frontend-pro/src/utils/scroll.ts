/** 距离底部多少像素以内仍算「贴底」。 */
export const BOTTOM_STICK_THRESHOLD = 64

export interface ScrollMetrics {
  scrollTop: number
  clientHeight: number
  scrollHeight: number
}

export function distanceFromBottom(metrics: ScrollMetrics): number {
  return Math.max(0, metrics.scrollHeight - metrics.scrollTop - metrics.clientHeight)
}

/**
 * 用户是否仍贴着底部。
 *
 * 轮询/刷新只在这个状态下自动滚动；上滑阅读时保持当前位置，由「回到最新」
 * 按钮负责。64px 的容差用于容纳不同滚轮步进与最后一行高度差。
 */
export function isNearBottom(
  metrics: ScrollMetrics,
  threshold = BOTTOM_STICK_THRESHOLD
): boolean {
  return distanceFromBottom(metrics) <= threshold
}

export function nextStickState(metrics: ScrollMetrics): boolean {
  return isNearBottom(metrics)
}

/**
 * 程序化平滑滚动期间，浏览器会连续派发中间位置的 scroll 事件；不能拿这些
 * 中间位置判断用户“上滑”，否则会误标新消息。等滚动结束后再按真实位置恢复。
 */
export function resolveScrollStick(
  programmatic: boolean,
  currentStick: boolean,
  metrics: ScrollMetrics
): boolean {
  if (programmatic) return currentStick
  return isNearBottom(metrics)
}

export interface HistoryScrollDecision {
  /** 重新加载后是否仍贴底跟随。 */
  follow: boolean
  /** 不跟随时需要提示的新消息条数。 */
  newMessages: number
}

/**
 * 历史消息重新加载后的滚动决策。
 *
 * 手动刷新/后台轮询都不该改阅读位置：请求发起时用户若已上滑，刷新后保持
 * 原位置，只累计新消息数；原本贴底则继续贴底。初始进入、切换会话由调用方
 * 显式 force，不走这里。
 */
export function decideHistoryScroll(input: {
  wasSticky: boolean
  previousCount: number
  nextCount: number
}): HistoryScrollDecision {
  if (input.wasSticky) {
    return { follow: true, newMessages: 0 }
  }
  const added = Math.max(0, input.nextCount - input.previousCount)
  return {
    follow: false,
    newMessages: input.previousCount > 0 ? added : 0
  }
}
