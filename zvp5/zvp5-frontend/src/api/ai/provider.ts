export interface ProviderModelLike {
  id: string
  owned_by?: string | null
}

const PROVIDER_STORAGE_PREFIX = 'zvms.ai.provider.'

export function normalizeProvider(value: string | null | undefined): string {
  if (typeof value !== 'string') {
    return ''
  }
  return value.trim()
}

export function extractProviderFromModel(modelId: string | null | undefined): string {
  const normalized = normalizeProvider(modelId)
  const slashIndex = normalized.indexOf('/')
  if (slashIndex <= 0) {
    return ''
  }
  return normalized.slice(0, slashIndex).trim()
}

export function modelProviderOf(model: ProviderModelLike): string {
  return extractProviderFromModel(model.id) || normalizeProvider(model.owned_by)
}

export function extractProviders(models: readonly ProviderModelLike[]): string[] {
  const seen = new Set<string>()
  const result: string[] = []
  for (const item of models) {
    const provider = modelProviderOf(item)
    if (provider && !seen.has(provider)) {
      seen.add(provider)
      result.push(provider)
    }
  }
  return result
}

export type ModelProviderConflict = 'compatible' | 'mismatch' | 'unknown'

export interface ProviderModelResolution {
  conflict: ModelProviderConflict
  /** 去掉 `provider/` 前缀后的裸模型名。 */
  bareModel: string
  /** 目标服务商可用于重解析的同名模型 id；为空表示目标下没有。 */
  targetModelId: string
  /**
   * 原模型带的是别家前缀，但目标服务商有同裸名模型；后端显式 provider 时会
   * 剥离前缀改用目标服务商的同名模型。
   */
  reResolved: boolean
}

export function bareModelName(modelId: string | null | undefined): string {
  const normalized = normalizeProvider(modelId)
  const slashIndex = normalized.indexOf('/')
  return slashIndex >= 0 ? normalized.slice(slashIndex + 1).trim() : normalized
}

function providerOwnsModel(
  item: ProviderModelLike,
  provider: string,
  bare: string
): boolean {
  if (item.id === `${provider}/${bare}`) return true
  if (item.id !== bare) return false
  return normalizeProvider(item.owned_by) === provider
}

/**
 * 会话模型在显式服务商下会被怎样解析。
 *
 * 后端对 agent 显式 provider 的规则是：剥离存量模型的 `provider/` 前缀，按
 * 同裸名到目标服务商重解析。因此「前缀不同」本身不是冲突——只要目标服务商
 * 有同裸名模型就允许发送；只有目标下确实没有该裸名模型时才 mismatch。
 * 目录里完全查不到（老模型、已下线）按 unknown 处理，不阻断，避免历史会话
 * 被大面积误报。直接 `/v1` 的 model_provider_mismatch（400）是另一套语义，
 * 不走这里。
 */
export function resolveProviderModel(
  modelId: string | null | undefined,
  provider: string | null | undefined,
  models: readonly ProviderModelLike[] = []
): ProviderModelResolution {
  const normalizedProvider = normalizeProvider(provider)
  const normalizedModel = normalizeProvider(modelId)
  const bare = bareModelName(normalizedModel)
  const base: ProviderModelResolution = {
    conflict: 'compatible',
    bareModel: bare,
    targetModelId: '',
    reResolved: false
  }
  if (!normalizedProvider) {
    return base
  }
  if (!normalizedModel || !bare) {
    return { ...base, conflict: 'unknown' }
  }

  const prefix = extractProviderFromModel(normalizedModel)
  if (prefix) {
    // 前缀还在当前目录里才算一个仍然存在的服务商；否则只是历史残留，
    // 不能承诺“剥前缀后用同名模型”，也不能凭空判兼容。
    const prefixKnown = models.some(
      (item) =>
        extractProviderFromModel(item.id) === prefix ||
        normalizeProvider(item.owned_by) === prefix
    )
    if (!prefixKnown) {
      return { ...base, conflict: 'unknown' }
    }
    const target = models.find((item) => providerOwnsModel(item, normalizedProvider, bare))
    if (target) {
      return {
        conflict: 'compatible',
        bareModel: bare,
        targetModelId: target.id,
        reResolved: prefix !== normalizedProvider && target.id !== normalizedModel
      }
    }
    return { ...base, conflict: 'mismatch' }
  }

  const exact = models.find((item) => item.id === normalizedModel)
  if (exact) {
    const owned = normalizeProvider(exact.owned_by)
    if (!owned) {
      return { ...base, conflict: 'unknown' }
    }
    return { ...base, conflict: owned === normalizedProvider ? 'compatible' : 'mismatch' }
  }
  return { ...base, conflict: 'unknown' }
}

export function modelProviderConflict(
  modelId: string | null | undefined,
  provider: string | null | undefined,
  models: readonly ProviderModelLike[] = []
): ModelProviderConflict {
  return resolveProviderModel(modelId, provider, models).conflict
}

export function modelMatchesProvider(
  modelId: string | null | undefined,
  provider: string | null | undefined,
  models: readonly ProviderModelLike[] = []
): boolean {
  return modelProviderConflict(modelId, provider, models) !== 'mismatch'
}

function modelBelongsToProvider(item: ProviderModelLike, provider: string): boolean {
  const prefix = extractProviderFromModel(item.id)
  if (prefix) return prefix === provider
  const owned = normalizeProvider(item.owned_by)
  return !owned || owned === provider
}

export function filterModelsByProvider<T extends ProviderModelLike>(
  models: readonly T[],
  provider: string | null | undefined
): T[] {
  const normalizedProvider = normalizeProvider(provider)
  if (!normalizedProvider) {
    return [...models]
  }
  return models.filter((item) => modelBelongsToProvider(item, normalizedProvider))
}

export function resolveModelForProvider<T extends ProviderModelLike>(
  models: readonly T[],
  provider: string | null | undefined,
  currentModel: string | null | undefined
): { model: string; changed: boolean } {
  const current = normalizeProvider(currentModel)
  const filtered = filterModelsByProvider(models, provider)
  if (current && filtered.some((item) => item.id === current)) {
    return { model: current, changed: false }
  }
  const next = filtered[0]?.id ?? ''
  return { model: next, changed: next !== current }
}

export interface InlineAgentImagePayload {
  id: string
  dataUrl: string
}

export function buildSubmitRunPayload(
  content: string,
  options: {
    clientMsgId?: string
    attachmentOids?: string[]
    inlineImages?: InlineAgentImagePayload[]
    provider?: string | null
    isAdmin?: boolean
  } = {}
): Record<string, unknown> {
  const provider = options.isAdmin === false ? '' : normalizeProvider(options.provider)
  const inlineImages = Array.isArray(options.inlineImages)
    ? options.inlineImages.filter(
        (image) =>
          image &&
          typeof image.id === 'string' &&
          image.id.trim() &&
          typeof image.dataUrl === 'string' &&
          image.dataUrl
      )
    : []
  return {
    content,
    ...(options.clientMsgId ? { client_msg_id: options.clientMsgId } : {}),
    ...(options.attachmentOids?.length ? { attachment_oids: options.attachmentOids } : {}),
    ...(inlineImages.length
      ? {
          inline_images: inlineImages.map((image) => ({
            id: image.id.trim(),
            data_url: image.dataUrl
          }))
        }
      : {}),
    ...(provider ? { provider } : {})
  }
}

export function buildStreamChatPayload<TMessage>(options: {
  model: string
  messages: TMessage[]
  provider?: string | null
  isAdmin?: boolean
}): { model: string; messages: TMessage[]; stream: true; provider?: string } {
  const provider = options.isAdmin === false ? '' : normalizeProvider(options.provider)
  return {
    model: options.model,
    messages: options.messages,
    stream: true,
    ...(provider ? { provider } : {})
  }
}

export function providerStorageKey(userId: string | number | null | undefined): string {
  const raw = userId === null || userId === undefined ? '' : String(userId).trim()
  return `${PROVIDER_STORAGE_PREFIX}${raw || 'anon'}`
}

export function readSavedProvider(
  userId: string | number | null | undefined,
  storage: Pick<Storage, 'getItem'> | null | undefined =
    typeof window !== 'undefined' ? window.localStorage : undefined
): string {
  if (!storage) {
    return ''
  }
  try {
    return normalizeProvider(storage.getItem(providerStorageKey(userId)))
  } catch {
    return ''
  }
}

export function writeSavedProvider(
  userId: string | number | null | undefined,
  provider: string | null | undefined,
  storage: Pick<Storage, 'setItem' | 'removeItem'> | null | undefined =
    typeof window !== 'undefined' ? window.localStorage : undefined
): void {
  if (!storage) {
    return
  }
  const normalized = normalizeProvider(provider)
  const key = providerStorageKey(userId)
  try {
    if (normalized) {
      storage.setItem(key, normalized)
    } else {
      storage.removeItem(key)
    }
  } catch {
    // 禁用本地存储时静默跳过
  }
}

export function reconcileSavedProvider(
  savedProvider: string | null | undefined,
  availableProviders: readonly string[]
): { provider: string; fellBack: boolean; previousProvider: string } {
  const normalized = normalizeProvider(savedProvider)
  if (!normalized) {
    return { provider: '', fellBack: false, previousProvider: '' }
  }
  if (availableProviders.includes(normalized)) {
    return { provider: normalized, fellBack: false, previousProvider: '' }
  }
  return { provider: '', fellBack: true, previousProvider: normalized }
}
