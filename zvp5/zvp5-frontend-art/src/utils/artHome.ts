import art01 from '@/assets/art-home/art-01.jpg'
import art02 from '@/assets/art-home/art-02.jpg'
import art03 from '@/assets/art-home/art-03.jpg'
import art04 from '@/assets/art-home/art-04.jpg'
import art05 from '@/assets/art-home/art-05.jpg'
import art06 from '@/assets/art-home/art-06.jpg'
import art07 from '@/assets/art-home/art-07.jpg'
import art08 from '@/assets/art-home/art-08.jpg'
import art09 from '@/assets/art-home/art-09.jpg'
import art10 from '@/assets/art-home/art-10.jpg'
import art11 from '@/assets/art-home/art-11.jpg'
import art12 from '@/assets/art-home/art-12.jpg'
import art13 from '@/assets/art-home/art-13.jpg'
import art14 from '@/assets/art-home/art-14.jpg'
import art15 from '@/assets/art-home/art-15.jpg'
import art16 from '@/assets/art-home/art-16.jpg'
import art17 from '@/assets/art-home/art-17.jpg'
import art18 from '@/assets/art-home/art-18.jpg'
import art19 from '@/assets/art-home/art-19.jpg'
import art20 from '@/assets/art-home/art-20.jpg'
import art21 from '@/assets/art-home/art-21.jpg'
import art22 from '@/assets/art-home/art-22.jpg'
import art23 from '@/assets/art-home/art-23.jpg'

export interface ArtPiece {
  id: string
  src: string
}

export const ART_PIECES: ArtPiece[] = [
  { id: 'art-01', src: art01 },
  { id: 'art-02', src: art02 },
  { id: 'art-03', src: art03 },
  { id: 'art-04', src: art04 },
  { id: 'art-05', src: art05 },
  { id: 'art-06', src: art06 },
  { id: 'art-07', src: art07 },
  { id: 'art-08', src: art08 },
  { id: 'art-09', src: art09 },
  { id: 'art-10', src: art10 },
  { id: 'art-11', src: art11 },
  { id: 'art-12', src: art12 },
  { id: 'art-13', src: art13 },
  { id: 'art-14', src: art14 },
  { id: 'art-15', src: art15 },
  { id: 'art-16', src: art16 },
  { id: 'art-17', src: art17 },
  { id: 'art-18', src: art18 },
  { id: 'art-19', src: art19 },
  { id: 'art-20', src: art20 },
  { id: 'art-21', src: art21 },
  { id: 'art-22', src: art22 },
  { id: 'art-23', src: art23 }
]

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
