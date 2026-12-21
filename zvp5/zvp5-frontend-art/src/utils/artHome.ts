export interface ArtPiece {
  id: string
  src: string
}

const images = import.meta.glob<string>('../assets/art-home/art-*.jpg', {
  eager: true,
  import: 'default'
})

export const ART_PIECES: ArtPiece[] = Object.keys(images)
  .sort()
  .map((path) => ({
    id: path.slice(path.lastIndexOf('/') + 1, -4),
    src: images[path]!
  }))

export function stableHash(text: string): number {
  let hash = 2166136261
  for (let index = 0; index < text.length; index++)
    hash = Math.imul(hash ^ text.charCodeAt(index), 16777619)
  return hash >>> 0
}

export function getArtPiece(account: string): ArtPiece {
  return ART_PIECES[stableHash(account) % ART_PIECES.length]!
}

export interface ArtProgress {
  key: 'on' | 'off' | 'social'
  label: string
  value: number
  target: number
  ratio: number
}

export function getArtProgress(time: {
  onCampus: number
  offCampus: number
  socialPractice: number
}): ArtProgress[] {
  const on = Math.max(0, Number(time.onCampus) || 0)
  const off = Math.max(0, Number(time.offCampus) || 0)
  const social = Math.max(0, Number(time.socialPractice) || 0)
  const effectiveOn = on + (off > 15 ? Math.round((off - 15) / 2) : 0)
  const effectiveOff = off + (on > 25 ? Math.round((on - 25) / 3) : 0)
  return [
    {
      key: 'on',
      label: '校内义工',
      value: effectiveOn,
      target: 25,
      ratio: Math.min(1, effectiveOn / 25)
    },
    {
      key: 'off',
      label: '校外义工',
      value: effectiveOff,
      target: 15,
      ratio: Math.min(1, effectiveOff / 15)
    },
    { key: 'social', label: '社会实践', value: social, target: 18, ratio: Math.min(1, social / 18) }
  ]
}

const FULL_REVEAL_THRESHOLDS: Record<ArtProgress['key'], number> = {
  on: 0.6,
  off: 0.45,
  social: 0.4
}

// Each volunteer category reveals the artwork independently. The progress
// panel keeps the actual hour ratios; only the artwork is normalized.
export function artChannelRatios(progress: ArtProgress[]): number[] {
  return progress.map(({ key, ratio }) =>
    Math.min(1, Math.max(0, ratio) / FULL_REVEAL_THRESHOLDS[key])
  )
}

// Store positions in reveal order. Consecutive ordinals form small paper tiles.
export function artPixelOrder(width: number, height: number, seed: number): Uint32Array {
  const tile = 4
  const cols = Math.ceil(width / tile)
  const blocks = Uint32Array.from({ length: cols * Math.ceil(height / tile) }, (_, i) => i)
  let state = seed >>> 0
  for (let i = blocks.length - 1; i > 0; i--) {
    state = (state + 0x6d2b79f5) >>> 0
    let value = state
    value = Math.imul(value ^ (value >>> 15), value | 1)
    value ^= value + Math.imul(value ^ (value >>> 7), value | 61)
    const j = ((value ^ (value >>> 14)) >>> 0) % (i + 1)
    ;[blocks[i], blocks[j]] = [blocks[j]!, blocks[i]!]
  }
  const order = new Uint32Array(width * height)
  let next = 0
  for (const block of blocks) {
    const x0 = (block % cols) * tile
    const y0 = Math.floor(block / cols) * tile
    for (let y = y0; y < Math.min(y0 + tile, height); y++)
      for (let x = x0; x < Math.min(x0 + tile, width); x++) order[next++] = y * width + x
  }
  return order
}

export function createArtFrame(
  source: Uint8ClampedArray,
  order: Uint32Array,
  progress: ArtProgress[]
) {
  const pixels = new Uint8ClampedArray(source)
  const cutoffs = artChannelRatios(progress).map((ratio) => Math.ceil(ratio * order.length))
  const normal = Math.min(...cutoffs)
  function paint(pixel: number, ordinal: number) {
    const start = pixel * 4
    for (let c = 0; c < 3; c++) {
      const original = source[start + c]!
      // Keep even near-paper source pixels distinct while this mask owns them.
      const delta = original === 250 ? -1 : 250 - original
      pixels[start + c] =
        ordinal < cutoffs[c]!
          ? original
          : original + Math.sign(delta) * Math.max(1, Math.abs(delta))
    }
  }
  for (let i = normal; i < order.length; i++) paint(order[i]!, i)
  return { pixels }
}
