// Dynamic client-side compression for agent-uploaded photos. Images are
// downscaled and JPEG-encoded with an adaptive quality/size loop so the cache
// and the inline request stay small even when storage is under pressure.

export interface AgentImageCompressionResult {
  blob: Blob
  mime: string
  width: number
  height: number
  compressed: boolean
}

export interface AgentImagePrepareOptions {
  targetBytes: number
  maxSide?: number
}

const QUALITY_STEPS = [0.85, 0.75, 0.65, 0.55, 0.45]
const MIN_SIDE = 480

interface DecodedImage {
  source: CanvasImageSource
  width: number
  height: number
  release: () => void
}

function canvasToBlob(
  canvas: HTMLCanvasElement,
  mime: string,
  quality: number
): Promise<Blob | null> {
  return new Promise((resolve) => {
    try {
      canvas.toBlob((blob) => resolve(blob), mime, quality)
    } catch {
      resolve(null)
    }
  })
}

async function decodeWithBitmap(blob: Blob): Promise<DecodedImage | null> {
  if (typeof createImageBitmap !== 'function') return null
  try {
    const bitmap = await createImageBitmap(blob)
    return {
      source: bitmap,
      width: bitmap.width,
      height: bitmap.height,
      release: () => bitmap.close?.()
    }
  } catch {
    return null
  }
}

async function decodeWithElement(blob: Blob): Promise<DecodedImage | null> {
  if (typeof Image === 'undefined' || typeof URL === 'undefined') return null
  const objectUrl = URL.createObjectURL(blob)
  try {
    const image = new Image()
    await new Promise<void>((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error('图片解码超时')), 4000)
      const settle = (fn: () => void) => {
        clearTimeout(timer)
        fn()
      }
      image.onload = () => settle(resolve)
      image.onerror = () => settle(() => reject(new Error('图片解码失败')))
      image.src = objectUrl
    })
    const width = image.naturalWidth || image.width
    const height = image.naturalHeight || image.height
    if (!width || !height) {
      URL.revokeObjectURL(objectUrl)
      return null
    }
    return {
      source: image,
      width,
      height,
      release: () => URL.revokeObjectURL(objectUrl)
    }
  } catch {
    URL.revokeObjectURL(objectUrl)
    return null
  }
}

async function decodeImage(blob: Blob): Promise<DecodedImage | null> {
  return (await decodeWithBitmap(blob)) ?? (await decodeWithElement(blob))
}

function targetMaxSide(targetBytes: number): number {
  if (targetBytes < 200 * 1024) return 1080
  if (targetBytes < 450 * 1024) return 1400
  return 1800
}

export async function compressAgentImage(
  input: Blob,
  options: AgentImagePrepareOptions
): Promise<AgentImageCompressionResult> {
  if (typeof document === 'undefined') {
    throw new Error('图片压缩不可用')
  }
  const targetBytes = Math.max(32 * 1024, Math.floor(options.targetBytes))
  const decoded = await decodeImage(input)
  if (!decoded) throw new Error('图片解码失败')
  try {
    const sourceWidth = decoded.width
    const sourceHeight = decoded.height
    const maxSide = options.maxSide ?? targetMaxSide(targetBytes)
    let scale = Math.min(1, maxSide / Math.max(sourceWidth, sourceHeight))
    let best: { blob: Blob; width: number; height: number } | null = null
    for (let attempt = 0; attempt < 4; attempt += 1) {
      const width = Math.max(1, Math.round(sourceWidth * scale))
      const height = Math.max(1, Math.round(sourceHeight * scale))
      const canvas = document.createElement('canvas')
      canvas.width = width
      canvas.height = height
      const context = canvas.getContext('2d')
      if (!context) throw new Error('图片压缩不可用')
      context.fillStyle = '#ffffff'
      context.fillRect(0, 0, width, height)
      context.drawImage(decoded.source, 0, 0, width, height)
      for (const quality of QUALITY_STEPS) {
        const blob = await canvasToBlob(canvas, 'image/jpeg', quality)
        if (!blob || blob.size === 0) continue
        if (!best || blob.size < best.blob.size) {
          best = { blob, width, height }
        }
        if (blob.size <= targetBytes) {
          return {
            blob,
            mime: blob.type || 'image/jpeg',
            width,
            height,
            compressed: true
          }
        }
      }
      if (Math.max(width, height) <= MIN_SIDE || scale <= 0.25) break
      scale *= 0.78
    }
    if (!best) throw new Error('图片压缩失败')
    return {
      blob: best.blob,
      mime: best.blob.type || 'image/jpeg',
      width: best.width,
      height: best.height,
      compressed: true
    }
  } finally {
    decoded.release()
  }
}

export async function prepareAgentImage(
  input: Blob,
  options: AgentImagePrepareOptions
): Promise<AgentImageCompressionResult> {
  try {
    return await compressAgentImage(input, options)
  } catch {
    return {
      blob: input,
      mime: input.type || 'image/jpeg',
      width: 0,
      height: 0,
      compressed: false
    }
  }
}

export function blobToDataUrl(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    if (typeof FileReader === 'undefined') {
      reject(new Error('图片读取不可用'))
      return
    }
    const reader = new FileReader()
    reader.onload = () => {
      const value = typeof reader.result === 'string' ? reader.result : ''
      if (value) resolve(value)
      else reject(new Error('图片读取失败'))
    }
    reader.onerror = () => reject(new Error('图片读取失败'))
    reader.readAsDataURL(blob)
  })
}

export function newAgentImageId(): string {
  const cryptoObject = globalThis.crypto as unknown as
    | { randomUUID?: () => string }
    | undefined
  if (cryptoObject && typeof cryptoObject.randomUUID === 'function') {
    return cryptoObject.randomUUID()
  }
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`
}
