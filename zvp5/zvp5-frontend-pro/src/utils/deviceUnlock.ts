// Xuehai tablet attachment access requires a 5-minute password unlock token.
// The main site has a full Pinia/Element-Plus implementation; Pro keeps a
// dependency-free version with the same backend contract: prompt for the
// current password, exchange it for a short token via `/v1/users/auth`, cache
// it in memory, and send it as `X-Device-Unlock`.

import { CanaryApiError, fetchProfile, isXuehaiDevice, verifyPassword } from '@/api/canary'

export const DEVICE_UNLOCK_REASON = '平板访问附件需要验证密码，解锁后 5 分钟内有效'

const UNLOCK_TTL_MS = 5 * 60 * 1000
const EXPIRY_SKEW_MS = 5 * 1000

export class DeviceUnlockCancelledError extends Error {
  constructor() {
    super('已取消设备验证')
    this.name = 'DeviceUnlockCancelledError'
  }
}

type DeviceUnlockPrompt = (reason: string) => Promise<string | null>

interface UnlockCache {
  token: string
  expiresAt: number
}

let cache: UnlockCache = { token: '', expiresAt: 0 }
let pending: Promise<string> | null = null
let promptHandler: DeviceUnlockPrompt | null = null

export function registerDeviceUnlockPrompt(handler: DeviceUnlockPrompt): () => void {
  promptHandler = handler
  return () => {
    if (promptHandler === handler) promptHandler = null
  }
}

function expiryOf(token: string): number {
  try {
    const encoded = token.split('.')[1]
    if (encoded) {
      const normalized = encoded.replace(/-/g, '+').replace(/_/g, '/')
      const padded = normalized + '='.repeat((4 - (normalized.length % 4)) % 4)
      const binary = atob(padded)
      const bytes = Uint8Array.from(binary, (char) => char.charCodeAt(0))
      const claims = JSON.parse(new TextDecoder().decode(bytes)) as { exp?: unknown }
      if (typeof claims.exp === 'number' && Number.isFinite(claims.exp)) {
        return claims.exp * 1000
      }
    }
  } catch {
    // Fall back to the conservative local TTL.
  }
  return Date.now() + UNLOCK_TTL_MS
}

export function cachedUnlockToken(): string {
  if (!cache.token) return ''
  if (Date.now() >= cache.expiresAt - EXPIRY_SKEW_MS) {
    cache = { token: '', expiresAt: 0 }
    return ''
  }
  return cache.token
}

export function clearDeviceUnlock(): void {
  cache = { token: '', expiresAt: 0 }
}

export async function ensureDeviceUnlock(options?: { reason?: string }): Promise<string> {
  if (!isXuehaiDevice()) return ''
  const cached = cachedUnlockToken()
  if (cached) return cached

  if (!pending) {
    const reason = options?.reason || DEVICE_UNLOCK_REASON
    pending = (async () => {
      if (!promptHandler) {
        throw new CanaryApiError('设备验证弹窗未就绪，请刷新页面后重试。', 403, 'DEVICE_LOCKED')
      }
      const password = await promptHandler(reason)
      if (!password) throw new DeviceUnlockCancelledError()
      const profile = await fetchProfile()
      const token = await verifyPassword(String(profile.id), password)
      if (!token) throw new Error('设备解锁失败')
      cache = { token, expiresAt: expiryOf(token) }
      return token
    })().finally(() => {
      pending = null
    })
  }
  return pending
}

/**
 * The backend's device gate is a 403 with detail
 * `学海设备需要密码解锁后访问媒体库`; some routes may also expose a code.
 */
export function isDeviceLockedError(reason: unknown): boolean {
  if (!reason || typeof reason !== 'object') return false
  const record = reason as { status?: unknown; code?: unknown; message?: unknown }
  if (record.status !== 403) return false
  const code = typeof record.code === 'string' ? record.code.toUpperCase() : ''
  const message = typeof record.message === 'string' ? record.message : ''
  return (
    code === 'DEVICE_LOCKED' ||
    code === 'DEVICE_NOT_UNLOCKED' ||
    /学海设备需要密码解锁|device_locked|device not unlocked/i.test(message)
  )
}
