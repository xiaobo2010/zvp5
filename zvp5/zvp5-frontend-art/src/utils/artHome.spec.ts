import { describe, expect, it } from 'vitest'
import {
  ART_PIECES,
  artChannelRatios,
  getArtPiece,
  getArtProgress,
  artPixelOrder,
  createArtFrame,
  stableHash
} from './artHome'

describe('Art home assets and reveal', () => {
  it('assigns the same image to the same account', () => {
    expect(getArtPiece('account-7')).toEqual(getArtPiece('account-7'))
  })

  it('keeps a metadata-free pool of thirteen image assets', () => {
    expect(ART_PIECES).toHaveLength(13)
    expect(new Set(ART_PIECES.map((piece) => piece.id)).size).toBe(13)
    expect(new Set(ART_PIECES.map((piece) => piece.src)).size).toBe(13)
    for (const piece of ART_PIECES) {
      expect(Object.keys(piece).sort()).toEqual(['id', 'src'])
    }
  })

  it('keeps the volunteer hour targets and complementary conversion', () => {
    const result = getArtProgress({ onCampus: 30, offCampus: 17, socialPractice: 9 })
    expect(result.map(({ value, target }) => [value, target])).toEqual([
      [31, 25],
      [19, 15],
      [9, 18]
    ])
    expect(
      getArtProgress({ onCampus: 0, offCampus: 0, socialPractice: 0 }).map((item) => item.ratio)
    ).toEqual([0, 0, 0])
    expect(
      getArtProgress({ onCampus: 100, offCampus: 100, socialPractice: 100 }).map(
        (item) => item.ratio
      )
    ).toEqual([1, 1, 1])
  })

  it('fully reveals the painting once average completion reaches 60%', () => {
    const atSixty = [
      { key: 'on' as const, label: 'on', value: 15, target: 25, ratio: 0.6 },
      { key: 'off' as const, label: 'off', value: 9, target: 15, ratio: 0.6 },
      { key: 'social' as const, label: 'social', value: 10.8, target: 18, ratio: 0.6 }
    ]
    expect(artChannelRatios(atSixty)).toEqual([1, 1, 1])
    expect(
      artChannelRatios(getArtProgress({ onCampus: 0, offCampus: 0, socialPractice: 0 }))
    ).toEqual([0, 0, 0])
  })

  it('never lowers a channel and approaches full reveal monotonically', () => {
    let previous = 0
    for (const ratio of [0, 0.15, 0.3, 0.45, 0.6]) {
      const progress = [
        { key: 'on' as const, label: 'on', value: ratio, target: 1, ratio },
        { key: 'off' as const, label: 'off', value: ratio, target: 1, ratio },
        { key: 'social' as const, label: 'social', value: ratio, target: 1, ratio }
      ]
      const revealed = artChannelRatios(progress)
      revealed.forEach((value, index) => expect(value).toBeGreaterThanOrEqual(progress[index]!.ratio))
      expect(revealed[0]).toBeGreaterThanOrEqual(previous)
      previous = revealed[0]!
    }
  })

  it('reveals RGB channels as crisp pixels without partial blending', () => {
    const source = new Uint8ClampedArray([20, 40, 60, 255, 100, 120, 140, 255])
    const progress = [
      { key: 'on' as const, label: 'on', value: 0, target: 2, ratio: 0 },
      { key: 'off' as const, label: 'off', value: 0, target: 1, ratio: 0 },
      { key: 'social' as const, label: 'social', value: 0, target: 1, ratio: 0 }
    ]
    const first = createArtFrame(
      source,
      artPixelOrder(2, 1, stableHash('account')),
      progress
    ).pixels
    const second = createArtFrame(
      source,
      artPixelOrder(2, 1, stableHash('account')),
      progress
    ).pixels
    expect([...first]).toEqual([...second])
    expect([...first]).toEqual([250, 250, 250, 255, 250, 250, 250, 255])
  })
})
