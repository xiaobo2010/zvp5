import { promises as fs } from 'node:fs'
import path from 'node:path'
import type { Plugin } from 'vite'

function staticAssetPath(base: string, relativePath: string): string {
  return base === '/' ? `/${relativePath}` : `${base}${relativePath}`
}

/**
 * Workbox must fetch precached entries with CORS when they live on another
 * origin. Move only Vite's hashed `assets/` files there; the SPA shell, PWA
 * manifest, and icons stay on the page origin so they do not require CORS.
 */
export function rewritePrecacheAssetUrls(sw: string, staticBase: string): string {
  if (staticBase === '/') return sw
  return sw.replace(
    /url:"(assets\/[^"]+)"/g,
    (_match, relativePath: string) => `url:"${staticAssetPath(staticBase, relativePath)}"`
  )
}

/**
 * Move Workbox's hashed precache entries to the configured static origin.
 * `sw.js` itself is still served from the page origin.
 *
 * vite 8 (rolldown) emits `sw.js` in closeBundle, after index transforms, so
 * rewrite the final file on disk.
 */
export function crossOriginPwaAssets(staticBase: string): Plugin {
  let outDir = 'dist'
  return {
    name: 'zvms-cross-origin-pwa-assets',
    apply: 'build',
    enforce: 'post',
    configResolved(config) {
      outDir = path.resolve(config.root, config.build.outDir)
    },
    closeBundle: {
      order: 'post',
      async handler() {
        if (staticBase === '/') return

        const swPath = path.join(outDir, 'sw.js')
        const sw = await fs.readFile(swPath, 'utf8')
        await fs.writeFile(swPath, rewritePrecacheAssetUrls(sw, staticBase))
      }
    }
  }
}
