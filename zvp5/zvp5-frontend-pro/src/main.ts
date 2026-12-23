import { themePageBase } from './composables/themePageBase'
import { createApp } from 'vue'

import App from './App.vue'
import { installPageTransition } from './composables/pageTransition'
import router from './router'
import 'katex/dist/katex.min.css'
import './styles/base.css'

// 静态托管仅在根站回退时，将旧的 history 深链接改写为当前子应用的 hash 路由。
const base = themePageBase
const prefix = base === '/' ? '' : base.replace(/\/$/, '')
const rest = window.location.pathname.startsWith(`${prefix}/`)
  ? window.location.pathname.slice(prefix.length + 1)
  : ''
if (rest && rest !== 'index.html') {
  const url = new URL(window.location.href)
  const query = url.search
  url.pathname = base
  url.search = ''
  url.hash = `#/${rest}${query}${url.hash}`
  window.location.replace(url)
}

/**
 * 平板/触屏没有 hover，且 iOS Safari 只有在文档上挂过触摸监听时才稳定触发
 * ``:active``。给按下的按钮添加一个短时生效的类，使按压动画在抬起后仍能播放完整，
 * 不会因一次快速 tap 被提前取消。
 */
function installTouchPressFeedback() {
  if (!window.matchMedia || !window.matchMedia('(hover: none), (pointer: coarse)').matches) {
    return
  }

  const SELECTOR =
    'button, a[href], [role="button"], .liquid-btn, .register-entry__choice'
  let pressed: HTMLElement | null = null

  const release = () => {
    pressed?.classList.remove('is-touch-pressed')
    pressed = null
  }

  window.addEventListener(
    'pointerdown',
    (event) => {
      if (event.pointerType === 'mouse' && event.button !== 0) return
      const target = (event.target as Element | null)?.closest<HTMLElement>(SELECTOR)
      if (!target) return
      if (target.matches(':disabled, [aria-disabled="true"]')) return

      release()
      pressed = target
      // 同一按钮连续点击时，先强制一次样式计算，使动画从头重新播放，避免被
      // 浏览器当作类名未变化而合并。
      void target.offsetWidth
      target.classList.add('is-touch-pressed')
      window.setTimeout(release, 420)
    },
    { passive: true }
  )

  window.addEventListener('pointercancel', release, { passive: true })
}

installTouchPressFeedback()
installPageTransition(router)

createApp(App).use(router).mount('#app')
