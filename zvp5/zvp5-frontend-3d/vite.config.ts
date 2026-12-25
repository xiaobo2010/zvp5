import { fileURLToPath, URL } from 'node:url'

import vue from '@vitejs/plugin-vue'
import { defineConfig } from 'vite'

export default defineConfig(({ command }) => ({
  // The theme builds under /themes/astra-alpha/ (manifest base). Deployment's
  // build-theme-apps.mjs always appends --base, so this default mainly keeps
  // standalone `pnpm build` / `pnpm preview` consistent with production.
  // Dev keeps the root path for convenience.
  base: command === 'build' ? '/themes/astra-alpha/' : '/',
  plugins: [vue()],
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url))
    }
  },
  server: {
    port: 5283,
    strictPort: true
  },
  preview: {
    port: 5284
  }
}))
