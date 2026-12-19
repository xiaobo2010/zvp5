import { aiRequest } from './ai/http'

/** GET /v1/themes/entry 响应：后端决定登录后加载哪个页面。 */
export interface GetThemeEntryResponse {
  theme: string
  path: string
}

/** GET /v1/themes/stats 响应：主题使用统计。 */
export interface ThemeStatsItem {
  id: string
  label: string
  count: number
  percent: number
}

export interface GetThemeStatsResponse {
  total: number
  items: ThemeStatsItem[]
  other: number
}

/**
 * 获取后端决定的整站入口（需登录）。
 */
export async function getThemeEntry(): Promise<GetThemeEntryResponse> {
  return await aiRequest<GetThemeEntryResponse>({
    method: 'get',
    url: '/v1/themes/entry'
  })
}

/**
 * 获取主题使用统计（严格 admin）。
 */
export async function getThemeStats(): Promise<GetThemeStatsResponse> {
  return await aiRequest<GetThemeStatsResponse>({
    method: 'get',
    url: '/v1/themes/stats'
  })
}
