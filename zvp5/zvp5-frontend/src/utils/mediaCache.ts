// Frontend media cache shared by static media (promo video/poster) and
// compressed agent-uploaded images. It is an IndexedDB store kept separate
// from the backend attachment library: entries are evicted by LRU under a
// storage-aware dynamic budget, and agent images are compressed before storing.

export type MediaCacheKind = 'static' | 'agent'

export interface MediaCacheEntry {
  key: string
  kind: MediaCacheKind
  blob: Blob
  mime: string
  size: number
  createdAt: number
  lastAccess: number
  meta?: Record<string, unknown>
}

export interface MediaCacheStats {
  totalBytes: number
  maxBytes: number
  entries: number
  staticBytes: number
  staticEntries: number
  agentBytes: number
  agentEntries: number
}

const DB_NAME = 'zvp5-media-cache'
const DB_VERSION = 1
const STORE_NAME = 'entries'

const MAX_TOTAL_BYTES = 64 * 1024 * 1024
const MIN_TOTAL_BYTES = 8 * 1024 * 1024
const STATIC_KIND_RATIO = 0.75
const AGENT_KIND_RATIO = 0.45
const AGENT_IMAGE_MIN_TARGET = 120 * 1024
const AGENT_IMAGE_MAX_TARGET = 900 * 1024

let dbPromise: Promise<IDBDatabase | null> | null = null

function openDB(): Promise<IDBDatabase | null> {
  if (dbPromise) return dbPromise
  dbPromise = new Promise((resolve) => {
    let settled = false
    const timer = setTimeout(() => finish(null), 1500)
    const finish = (db: IDBDatabase | null) => {
      if (settled) {
        db?.close()
        return
      }
      settled = true
      clearTimeout(timer)
      resolve(db)
    }
    try {
      if (typeof indexedDB === 'undefined') {
        finish(null)
        return
      }
      const request = indexedDB.open(DB_NAME, DB_VERSION)
      request.onupgradeneeded = () => {
        const db = request.result
        if (!db.objectStoreNames.contains(STORE_NAME)) {
          const store = db.createObjectStore(STORE_NAME, { keyPath: 'key' })
          store.createIndex('kind', 'kind')
          store.createIndex('lastAccess', 'lastAccess')
        }
      }
      request.onsuccess = () => {
        request.result.onversionchange = () => request.result.close()
        finish(request.result)
      }
      request.onerror = request.onblocked = () => finish(null)
    } catch {
      finish(null)
    }
  })
  return dbPromise
}

function unavailable(): Promise<IDBDatabase | null> {
  return Promise.resolve(null)
}

async function readAllEntries(): Promise<MediaCacheEntry[]> {
  const db = await (typeof indexedDB === 'undefined' ? unavailable() : openDB())
  if (!db) return []
  return new Promise((resolve) => {
    let entries: MediaCacheEntry[] = []
    const timer = setTimeout(() => resolve([]), 1500)
    const finish = (value: MediaCacheEntry[]) => {
      clearTimeout(timer)
      resolve(value)
    }
    try {
      const tx = db.transaction(STORE_NAME, 'readonly')
      const request = tx.objectStore(STORE_NAME).getAll()
      request.onsuccess = () => {
        entries = Array.isArray(request.result) ? (request.result as MediaCacheEntry[]) : []
      }
      tx.oncomplete = () => finish(entries)
      tx.onerror = tx.onabort = () => finish([])
    } catch {
      finish([])
    }
  })
}

async function getRawEntry(key: string): Promise<MediaCacheEntry | null> {
  const db = await openDB()
  if (!db) return null
  return new Promise((resolve) => {
    let entry: MediaCacheEntry | null = null
    const timer = setTimeout(() => resolve(null), 1500)
    const finish = (value: MediaCacheEntry | null) => {
      clearTimeout(timer)
      resolve(value)
    }
    try {
      const tx = db.transaction(STORE_NAME, 'readonly')
      const request = tx.objectStore(STORE_NAME).get(key)
      request.onsuccess = () => {
        const value = request.result as MediaCacheEntry | undefined
        entry = value && value.blob instanceof Blob ? value : null
      }
      tx.oncomplete = () => finish(entry)
      tx.onerror = tx.onabort = () => finish(null)
    } catch {
      finish(null)
    }
  })
}

async function deleteEntries(keys: string[]): Promise<void> {
  if (!keys.length) return
  const db = await openDB()
  if (!db) return
  await new Promise<void>((resolve) => {
    const timer = setTimeout(resolve, 1500)
    const finish = () => {
      clearTimeout(timer)
      resolve()
    }
    try {
      const tx = db.transaction(STORE_NAME, 'readwrite')
      const store = tx.objectStore(STORE_NAME)
      for (const key of keys) store.delete(key)
      tx.oncomplete = finish
      tx.onerror = tx.onabort = finish
    } catch {
      finish()
    }
  })
}

function kindLimit(kind: MediaCacheKind, total: number): number {
  return Math.max(
    1,
    Math.floor(total * (kind === 'static' ? STATIC_KIND_RATIO : AGENT_KIND_RATIO))
  )
}

export async function getMediaCacheBudget(): Promise<number> {
  try {
    const navigatorObject = globalThis.navigator as
      | (Navigator & { storage?: { estimate?: () => Promise<{ quota?: number; usage?: number }> } })
      | undefined
    const estimate = await navigatorObject?.storage?.estimate?.()
    if (
      estimate &&
      typeof estimate.quota === 'number' &&
      estimate.quota > 0
    ) {
      const used = typeof estimate.usage === 'number' ? estimate.usage : 0
      const free = Math.max(0, estimate.quota - used)
      return Math.max(
        MIN_TOTAL_BYTES,
        Math.min(MAX_TOTAL_BYTES, Math.floor(free * 0.1))
      )
    }
  } catch {
    // Storage estimates are advisory; fall back to the fixed cap.
  }
  return MAX_TOTAL_BYTES
}

async function enforceBudget(protectedKeys: Set<string> = new Set()): Promise<void> {
  const [entries, budget] = await Promise.all([readAllEntries(), getMediaCacheBudget()])
  if (!entries.length) return
  let total = entries.reduce((sum, entry) => sum + entry.size, 0)
  let staticBytes = entries
    .filter((entry) => entry.kind === 'static')
    .reduce((sum, entry) => sum + entry.size, 0)
  let agentBytes = entries
    .filter((entry) => entry.kind === 'agent')
    .reduce((sum, entry) => sum + entry.size, 0)
  const staticLimit = kindLimit('static', budget)
  const agentLimit = kindLimit('agent', budget)
  const ordered = [...entries].sort((a, b) => {
    if (a.lastAccess !== b.lastAccess) return a.lastAccess - b.lastAccess
    return a.createdAt - b.createdAt
  })
  const removeKeys: string[] = []
  for (const entry of ordered) {
    const overTotal = total > budget
    const overKind =
      entry.kind === 'static' ? staticBytes > staticLimit : agentBytes > agentLimit
    if (!overTotal && !overKind) break
    if (protectedKeys.has(entry.key)) continue
    total -= entry.size
    if (entry.kind === 'static') staticBytes -= entry.size
    else agentBytes -= entry.size
    removeKeys.push(entry.key)
  }
  await deleteEntries(removeKeys)
}

export async function deleteMediaCacheEntry(key: string): Promise<void> {
  await deleteEntries([key])
}

export async function clearMediaCache(kind?: MediaCacheKind): Promise<void> {
  const entries = await readAllEntries()
  const keys = entries
    .filter((entry) => !kind || entry.kind === kind)
    .map((entry) => entry.key)
  await deleteEntries(keys)
}

export async function getMediaCacheStats(): Promise<MediaCacheStats> {
  const [entries, maxBytes] = await Promise.all([readAllEntries(), getMediaCacheBudget()])
  const stats: MediaCacheStats = {
    totalBytes: 0,
    maxBytes,
    entries: entries.length,
    staticBytes: 0,
    staticEntries: 0,
    agentBytes: 0,
    agentEntries: 0
  }
  for (const entry of entries) {
    const size = Number.isFinite(entry.size) ? entry.size : entry.blob?.size ?? 0
    stats.totalBytes += size
    if (entry.kind === 'static') {
      stats.staticBytes += size
      stats.staticEntries += 1
    } else {
      stats.agentBytes += size
      stats.agentEntries += 1
    }
  }
  return stats
}

async function touchEntry(entry: MediaCacheEntry, now: number): Promise<void> {
  const db = await openDB()
  if (!db) return
  await new Promise<void>((resolve) => {
    const timer = setTimeout(resolve, 1000)
    const finish = () => {
      clearTimeout(timer)
      resolve()
    }
    try {
      const tx = db.transaction(STORE_NAME, 'readwrite')
      tx.objectStore(STORE_NAME).put({ ...entry, lastAccess: now })
      tx.oncomplete = finish
      tx.onerror = tx.onabort = finish
    } catch {
      finish()
    }
  })
}

export async function getMediaCacheEntry(key: string): Promise<MediaCacheEntry | null> {
  const entry = await getRawEntry(key)
  if (!entry) return null
  const now = Date.now()
  void touchEntry(entry, now)
  return { ...entry, lastAccess: now }
}

export async function putMediaCache(
  kind: MediaCacheKind,
  key: string,
  blob: Blob,
  options: { mime?: string; meta?: Record<string, unknown> } = {}
): Promise<boolean> {
  if (typeof indexedDB === 'undefined') return false
  if (!blob || !(blob.size > 0)) return false
  const db = await openDB()
  if (!db) return false
  const budget = await getMediaCacheBudget()
  if (blob.size > Math.min(budget, kindLimit(kind, budget))) return false
  const now = Date.now()
  const existing = await getRawEntry(key)
  const entry: MediaCacheEntry = {
    key,
    kind,
    blob,
    mime: options.mime || blob.type || 'application/octet-stream',
    size: blob.size,
    createdAt: existing?.createdAt ?? now,
    lastAccess: now,
    ...(options.meta ? { meta: options.meta } : {})
  }
  const stored = await new Promise<boolean>((resolve) => {
    const timer = setTimeout(() => resolve(false), 1500)
    const finish = (ok: boolean) => {
      clearTimeout(timer)
      resolve(ok)
    }
    try {
      const tx = db.transaction(STORE_NAME, 'readwrite')
      tx.objectStore(STORE_NAME).put(entry)
      tx.oncomplete = () => finish(true)
      tx.onerror = tx.onabort = () => finish(false)
    } catch {
      finish(false)
    }
  })
  if (!stored) return false
  await enforceBudget(new Set([key]))
  return true
}

export async function computeAgentImageTargetBytes(): Promise<number> {
  const [budget, stats] = await Promise.all([
    getMediaCacheBudget(),
    getMediaCacheStats()
  ])
  const agentLimit = kindLimit('agent', budget)
  const pressure = stats.agentBytes / Math.max(1, agentLimit)
  let target = Math.round(budget / 64)
  target = Math.max(AGENT_IMAGE_MIN_TARGET, Math.min(AGENT_IMAGE_MAX_TARGET, target))
  if (pressure > 0.75) target = Math.round(target * 0.6)
  else if (pressure > 0.5) target = Math.round(target * 0.8)
  return Math.max(60 * 1024, target)
}

export async function storeAgentImage(
  id: string,
  blob: Blob,
  meta?: Record<string, unknown>
): Promise<boolean> {
  return putMediaCache('agent', `agent:${id}`, blob, {
    mime: blob.type || 'image/jpeg',
    meta
  })
}

export async function loadAgentImage(id: string): Promise<Blob | null> {
  if (!id) return null
  const entry = await getMediaCacheEntry(`agent:${id}`)
  return entry?.blob ?? null
}

export async function deleteAgentImage(id: string): Promise<void> {
  if (!id) return
  await deleteEntries([`agent:${id}`])
}

export async function clearAgentImageCache(): Promise<void> {
  await clearMediaCache('agent')
}

export async function clearStaticMediaCache(): Promise<void> {
  await clearMediaCache('static')
}

export function isCacheableStaticMediaUrl(url: string): boolean {
  if (!url) return false
  if (typeof window === 'undefined') return false
  return url.startsWith('/media/')
}

export interface ResolvedMediaSource {
  src: string
  revoke: () => void
}

export async function resolveStaticMediaSource(url: string): Promise<ResolvedMediaSource> {
  const noop = () => {}
  if (!url || typeof indexedDB === 'undefined' || !isCacheableStaticMediaUrl(url)) {
    return { src: url, revoke: noop }
  }
  const key = `static:${url}`
  const cached = await getMediaCacheEntry(key)
  if (cached?.blob) {
    const src = URL.createObjectURL(cached.blob)
    return { src, revoke: () => URL.revokeObjectURL(src) }
  }
  try {
    const response = await fetch(url, { credentials: 'same-origin' })
    if (!response.ok) return { src: url, revoke: noop }
    const blob = await response.blob()
    if (!blob.size) return { src: url, revoke: noop }
    const stored = await putMediaCache('static', key, blob, {
      mime: blob.type || '',
      meta: { url }
    })
    if (!stored) return { src: url, revoke: noop }
    const src = URL.createObjectURL(blob)
    return { src, revoke: () => URL.revokeObjectURL(src) }
  } catch {
    return { src: url, revoke: noop }
  }
}
