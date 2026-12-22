// Admin agent image attachments (purpose=agent) for the standalone Pro app.
//
// Mirrors the main frontend's upload/read calls against `/api/attachments`:
// uploads are multipart and thumbnails are fetched as same-origin blobs with
// the Bearer token. On Xuehai tablets the attachment library also requires the
// 5-minute `X-Device-Unlock` token, so every request here carries the device
// id and the cached unlock token (obtained before the camera/picker opens).

import { API_BASE, ApiError } from './http'
import { currentXuehaiId } from './canary'
import { cachedUnlockToken } from '@/utils/deviceUnlock'

export interface AgentAttachmentResult {
  _id: string
  mime?: string
  size?: number
  width?: number
  height?: number
  purpose?: string
  thumb_oid?: string | null
}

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

async function uploadAgentImage(file: File): Promise<AgentAttachmentResult> {
  const form = new FormData()
  form.append('file', file)
  form.append('purpose', 'agent')

  const response = await fetch(`${API_BASE}/attachments`, {
    method: 'POST',
    headers: authHeaders(),
    body: form,
    credentials: 'include'
  })
  const payload = await readJson(response)
  if (!response.ok) {
    const detail = errorDetail(payload, `照片上传失败（${response.status}）`)
    throw new ApiError(detail.message, response.status, detail.code)
  }
  if (payload && typeof payload === 'object') {
    const envelope = payload as { status?: unknown; data?: unknown; message?: unknown; code?: unknown }
    if (envelope.status === 'error') {
      const message = typeof envelope.message === 'string' ? envelope.message : '照片上传失败'
      const code = typeof envelope.code === 'string' ? envelope.code : ''
      throw new ApiError(message, response.status, code)
    }
    const data = envelope.data
    if (data && typeof data === 'object' && !Array.isArray(data)) {
      return data as AgentAttachmentResult
    }
  }
  throw new ApiError('照片上传失败', response.status)
}

export async function uploadAgentImages(files: File[]): Promise<AgentAttachmentResult[]> {
  const results: AgentAttachmentResult[] = []
  for (const file of files) {
    results.push(await uploadAgentImage(file))
  }
  return results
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
