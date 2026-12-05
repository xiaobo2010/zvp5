import { describe, expect, it } from 'vitest'
import { rewritePrecacheAssetUrls } from './vite-plugin-cross-origin-pwa-assets'

describe('rewritePrecacheAssetUrls', () => {
  const staticBase = 'https://static.example/'

  it('moves hashed assets to the static origin', () => {
    const sw = 'precache([{url:"assets/index-abc.js",revision:null}])'

    expect(rewritePrecacheAssetUrls(sw, staticBase)).toContain(
      'url:"https://static.example/assets/index-abc.js"'
    )
  })

  it('keeps the app shell and PWA root files on the page origin', () => {
    const sw =
      'precache([{url:"index.html"},{url:"apple-touch-icon.png"},{url:"manifest.webmanifest"}])'

    expect(rewritePrecacheAssetUrls(sw, staticBase)).toBe(sw)
  })

  it('leaves same-origin builds unchanged', () => {
    const sw = 'precache([{url:"assets/index-abc.js"}])'

    expect(rewritePrecacheAssetUrls(sw, '/')).toBe(sw)
  })
})
