export interface ProProviderModelLike {
  id: string
  owned_by?: string | null
}

const PROVIDER_STORAGE_PREFIX = 'zvms.pro.ai.provider.'

export function normalizeProvider(value: string | null | undefined): string {
  return typeof value === 'string' ? value.trim() : ''
}

export function extractProviderFromModel(modelId: string | null | undefined): string {
  const normalized = normalizeProvider(modelId)
  const slashIndex = normalized.indexOf('/')
  if (slashIndex <= 0) {
    return ''
  }
  return normalized.slice(0, slashIndex).trim()
}

export function modelProviderOf(model: ProProviderModelLike): string {
  return extractProviderFromModel(model.id) || normalizeProvider(model.owned_by)
}

export function extractProviders(models: readonly ProProviderModelLike[]): string[] {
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
   * 原模型带有其他服务商前缀，但目标服务商存在同裸名模型；后端显式 provider 时会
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
  item: ProProviderModelLike,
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
  models: readonly ProProviderModelLike[] = []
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
    // 只有前缀仍存在于当前目录中，才视为仍然可用的服务商；否则仅为历史残留，
    // 此时不能按“剥离前缀后使用同名模型”处理，也不能判定为兼容。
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
  models: readonly ProProviderModelLike[] = []
): ModelProviderConflict {
  return resolveProviderModel(modelId, provider, models).conflict
}

export function modelMatchesProvider(
  modelId: string | null | undefined,
  provider: string | null | undefined,
  models: readonly ProProviderModelLike[] = []
): boolean {
  return modelProviderConflict(modelId, provider, models) !== 'mismatch'
}

function modelBelongsToProvider(item: ProProviderModelLike, provider: string): boolean {
  const prefix = extractProviderFromModel(item.id)
  if (prefix) return prefix === provider
  const owned = normalizeProvider(item.owned_by)
  return !owned || owned === provider
}

export function filterModelsByProvider<T extends ProProviderModelLike>(
  models: readonly T[],
  provider: string | null | undefined
): T[] {
  const normalizedProvider = normalizeProvider(provider)
  if (!normalizedProvider) {
    return [...models]
  }
  return models.filter((item) => modelBelongsToProvider(item, normalizedProvider))
}

export function resolveModelForProvider<T extends ProProviderModelLike>(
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

export function providerStorageKey(userId: string | null | undefined): string {
  const raw = typeof userId === 'string' ? userId.trim() : ''
  return `${PROVIDER_STORAGE_PREFIX}${raw || 'anon'}`
}

export function readSavedProvider(userId: string | null | undefined): string {
  if (typeof window === 'undefined') {
    return ''
  }
  try {
    return normalizeProvider(window.localStorage.getItem(providerStorageKey(userId)))
  } catch {
    return ''
  }
}

export function writeSavedProvider(userId: string | null | undefined, provider: string | null | undefined): void {
  if (typeof window === 'undefined') {
    return
  }
  const normalized = normalizeProvider(provider)
  const key = providerStorageKey(userId)
  try {
    if (normalized) {
      window.localStorage.setItem(key, normalized)
    } else {
      window.localStorage.removeItem(key)
    }
  } catch {
    // 禁用存储时静默降级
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

export interface ProAiErrorCopy {
  title: string
  hint: string
}

const AI_ERROR_MAP: Record<string, ProAiErrorCopy> = {
  provider_forbidden: {
    title: '无权指定服务商',
    hint: '仅管理员支持显式指定服务商，普通用户请保持自动模式或联系管理员处理。'
  },
  provider_not_found: {
    title: '服务商不存在或未启用',
    hint: '所选服务商当前不在可用配置中，请切换其他服务商、改回自动模式，或联系管理员检查配置。'
  },
  model_provider_mismatch: {
    title: '模型与服务商不匹配',
    hint: '当前所选模型不属于该服务商，请切换服务商、改回自动模式，或新建会话重选模型。'
  },
  provider_unavailable: {
    title: '指定服务商当前不可用',
    hint: '该服务商当前无可用通道或上游异常，请改回自动模式、更换其他服务商重试，或联系管理员排查。'
  },
  model_ambiguous: {
    title: '模型名称存在歧义',
    hint: '多个服务商均提供同名模型，请改用带服务商前缀的模型或由管理员指定服务商。'
  },
  model_not_found: {
    title: '模型不可用',
    hint: '所选模型不在当前可用列表内，请更换模型后重试。'
  },
  AI_NO_PROVIDER: {
    title: '暂无可用服务商',
    hint: '该模型当前没有可用的服务商凭据，请换个模型或联系管理员检查配置。'
  },
  AI_FORBIDDEN: {
    title: '无权使用 AI 服务',
    hint: '当前账号或角色不在访问白名单内，请联系管理员开通。'
  },
  AI_DISABLED: {
    title: 'AI 服务已关闭',
    hint: '网关当前处于关闭状态，请稍后再试或联系管理员。'
  },
  AI_RATE_LIMITED: {
    title: '请求过于频繁',
    hint: '已触发每分钟请求限制，请稍等后再重试。'
  },
  AI_BUSY: {
    title: '网关繁忙',
    hint: '当前并发已满，请稍后重试。'
  },
  AI_QUOTA_EXCEEDED: {
    title: '额度已用尽',
    hint: '本月额度已用完，请联系管理员调整上限或等待周期重置。'
  },
  insufficient_quota: {
    title: '本月额度已用尽',
    hint: '共享额度或个人配额已耗尽，请联系管理员调整或更换个人 Key。'
  },
  AI_CONVERSATION_MODEL_LOCKED: {
    title: '模型已锁定',
    hint: '这个会话已经有消息了，模型不能更换；如需换模型，请新建一个会话。'
  },
  AI_CONVERSATION_NOT_FOUND: {
    title: '会话不存在',
    hint: '该会话可能已被删除，请刷新会话列表。'
  },
  AI_RUN_CONFLICT: {
    title: '当前已有任务在执行',
    hint: '同一会话同时只能有一个任务运行，请等待当前任务完成或先中止它。'
  },
  AI_RUN_NOT_FOUND: {
    title: '任务不存在',
    hint: '运行记录可能已过期或被清理，请刷新页面后重试。'
  },
  AI_RUN_INTERRUPTED: {
    title: '任务被中断',
    hint: '服务重启或运行心跳超时，已完成轮次仍保留，可直接重试。'
  },
  AI_RUN_PROVIDER_CONFLICT: {
    title: '发送请求的服务商冲突',
    hint: '同一发送请求不能更换服务商；自动任务开始后也不能再追加显式服务商。请保持原服务商重试，或新建会话。'
  },
  AI_RUN_PROVIDER_LOCK_INVALID: {
    title: '服务商锁定记录异常',
    hint: '该会话持久化的服务商锁定信息损坏，运行无法继续；请新建会话后重试。'
  },
  AI_SAFETY_REJECTED: {
    title: '请求未通过内容安全审核',
    hint: '请调整提问内容后重新发送。'
  },
  AI_AGENT_MODERATION_REJECTED: {
    title: '请求已被内容审核拦截',
    hint: '请调整表达后重试，多次违规将触发账号封禁。'
  },
  AI_AGENT_UNLOCK_REQUIRED: {
    title: '需要先验证密码',
    hint: '执行前需验证账号密码，验证后 30 分钟内有效。'
  },
  AI_AGENT_TOTP_REQUIRED: {
    title: '旧版动态码授权已下线',
    hint: '写操作现在由 AI 直接执行，无需动态码或批准按钮；请重新发送操作请求。'
  },
  AI_AGENT_TOTP_INVALID: {
    title: '旧版动态码校验失败',
    hint: '旧版提案授权流程已下线，请重新发送操作请求，AI 会直接执行。'
  },
  AI_AGENT_TOTP_USED: {
    title: '旧版动态码已被使用',
    hint: '旧版提案授权流程已下线，请重新发送操作请求。'
  },
  AI_AGENT_TOTP_RATE_LIMITED: {
    title: '旧版动态码校验过于频繁',
    hint: '旧版提案授权流程已下线，请重新发送操作请求。'
  },
  AI_AGENT_PROPOSAL_FORBIDDEN: {
    title: '旧版提案不可操作',
    hint: '提案审批已下线，写操作会直接执行；请重新发送操作请求。'
  },
  AI_AGENT_PROPOSAL_CONFLICT: {
    title: '旧版提案已处理',
    hint: '提案审批已下线，请直接重新发送操作请求。'
  },
  AI_AGENT_PROPOSAL_EXPIRED: {
    title: '旧版提案已过期',
    hint: '提案审批已下线，请直接重新发送操作请求。'
  },
  AI_AGENT_PROPOSAL_DENIED: {
    title: '没有执行权限',
    hint: '当前账号无权执行该写操作，请联系管理员。'
  },
  AI_AGENT_PROPOSAL_TAMPERED: {
    title: '旧版提案参数校验失败',
    hint: '提案审批已下线，请直接重新发送操作请求。'
  },
  AI_AGENT_PROPOSAL_UNKNOWN_TOOL: {
    title: '旧版提案工具不可用',
    hint: '该工具已下线或改名，请重新发起对话。'
  },
  AI_AGENT_TOOL_FAILED: {
    title: '写操作执行失败',
    hint: '服务端执行写操作时报错，请检查参数后重试。'
  },
  AI_AGENT_TOOL_TIMEOUT: {
    title: '写操作执行超时',
    hint: '工具执行时间超过上限，请缩短操作范围后重试。'
  },
  AI_UPSTREAM_AUTH: {
    title: '上游鉴权失败',
    hint: '上游服务拒绝了网关凭据，请管理员检查 Key 是否有效。'
  },
  AI_UPSTREAM_RATE_LIMIT: {
    title: '上游限流',
    hint: '上游服务暂时限流，请稍后重试或切换其他服务商。'
  },
  AI_UPSTREAM_ERROR: {
    title: '上游服务异常',
    hint: '上游返回异常，请稍后重试或切换其他服务商。'
  },
  AI_UPSTREAM_REJECTED: {
    title: '请求被上游拒绝',
    hint: '上游拒绝了本次参数或模型请求，请核对模型与服务商配置。'
  },
  AI_TIMEOUT: {
    title: '响应超时',
    hint: '上游长时间未返回结果，请稍后重试。'
  }
}

export function resolveProAiErrorCopy(
  code: string | null | undefined,
  fallbackMessage = '',
  status = 0
): ProAiErrorCopy {
  const normalizedCode = typeof code === 'string' ? code.trim() : ''
  if (normalizedCode && AI_ERROR_MAP[normalizedCode]) {
    return AI_ERROR_MAP[normalizedCode]!
  }
  if (status === 401) {
    return { title: '登录状态已失效', hint: '请重新登录后再试。' }
  }
  if (status === 403) {
    return { title: '无权执行此操作', hint: fallbackMessage || '请联系管理员确认权限设置。' }
  }
  if (status === 429) {
    return { title: '请求过于频繁', hint: fallbackMessage || '请稍候再试。' }
  }
  return {
    title: fallbackMessage || '请求失败',
    hint: '请稍后重试；若持续失败，可保留请求编号交由管理员排查。'
  }
}
