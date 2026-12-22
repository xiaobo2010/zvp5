// Legacy attachment-library reads for the standalone Pro app.
//
// New agent photos are compressed and cached in the frontend media cache and
// submitted inline, so this module only serves historical `attachment://`
// thumbnails. On Xuehai tablets the attachment library still requires the
// 5-minute `X-Device-Unlock` token.

import { API_BASE, ApiError } from './http'
import { currentXuehaiId } from './canary'
import { cachedUnlockToken } from '@/utils/deviceUnlock'

const OID_RE = /^[0-9a-fA-F]{24}$/

function authHeaders(): Headers {
  const headers = new Headers()
  const token = localStorage.getItem('token') ?? ''
  if (token) headers.set('Authorization', `Bearer ${token}`)
  const device = currentXuehaiId()
  if (device) {
    headers.set('Xuehai-Id', device)
    headers.set('X-Device-Unlock', cachedUnlockToken())
  }
  return headers
}

function errorDetail(payload: unknown, fallback: string): { message: string; code: string } {
  if (typeof payload === 'string' && payload.trim()) {
    return { message: payload.trim(), code: '' }
  }
  if (!payload || typeof payload !== 'object') {
    return { message: fallback, code: '' }
  }
  const record = payload as { detail?: unknown; message?: unknown; code?: unknown }
  if (typeof record.detail === 'string' && record.detail) {
    return { message: record.detail, code: '' }
  }
  if (record.detail && typeof record.detail === 'object') {
    const detail = record.detail as { message?: unknown; code?: unknown }
    return {
      message:
        typeof detail.message === 'string' && detail.message
          ? detail.message
          : fallback,
      code: typeof detail.code === 'string' ? detail.code : ''
    }
  }
  if (typeof record.message === 'string' && record.message) {
    return {
      message: record.message,
      code: typeof record.code === 'string' ? record.code : ''
    }
  }
  return {
    message: fallback,
    code: typeof record.code === 'string' ? record.code : ''
  }
}

async function readJson(response: Response): Promise<unknown> {
  const text = await response.text()
  if (!text) return null
  try {
    return JSON.parse(text)
  } catch {
    return text
  }
}

export async function getAttachmentThumb(oid: string): Promise<Blob> {
  const normalized = oid.trim().toLowerCase()
  if (!OID_RE.test(normalized)) {
    throw new ApiError('附件标识无效。', 400)
  }
  const response = await fetch(`${API_BASE}/attachments/${normalized}/thumb`, {
    method: 'GET',
    headers: authHeaders(),
    credentials: 'include'
  })
  if (!response.ok) {
    const payload = await readJson(response)
    const detail = errorDetail(payload, `缩略图读取失败（${response.status}）`)
    throw new ApiError(detail.message, response.status, detail.code)
  }
  return response.blob()
}
