import { aiRequest } from './http'

/**
 * 当前用户的 AI 偏好设置（/ai/me/*）。
 *
 * 走 zvp 面 envelope 拆包与错误归一，与 conversations / keys 等接口同一套外壳。
 */

function normalizeModel(value: unknown): string | null {
  if (typeof value !== 'string') {
    return null
  }
  const trimmed = value.trim()
  return trimmed || null
}

/** 当前用户的有效默认模型；没有可用模型时为 null。 */
export async function getMyDefaultModel(): Promise<string | null> {
  const data = await aiRequest<{ model?: unknown }>({
    method: 'get',
    url: '/ai/me/default-model'
  })
  return normalizeModel(data?.model)
}

/** 设置用户默认模型；null 表示跟随可用列表第一项。 */
export async function setMyDefaultModel(model: string | null): Promise<string | null> {
  const data = await aiRequest<{ model?: unknown }>({
    method: 'put',
    url: '/ai/me/default-model',
    data: { model }
  })
  return normalizeModel(data?.model)
}
