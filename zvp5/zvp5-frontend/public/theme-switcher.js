// 同源部署的主题目录、切换和按版本记录的首次引导。各应用自行渲染入口按钮。
// 不依赖原生 <dialog>/showModal：学海平板浏览器可能没有这套 API。
;(function () {
  const meta = document.querySelector('meta[name="zvms-api-base"]')
  const base = (meta?.content || '/api').replace(/\/+$/, '')
  const active = /^\/themes\/([a-z0-9-]+)(?:\/|$)/.exec(location.pathname)?.[1] || 'canary'
  const guideKey = `zvms.theme-guide.v1.${active}`
  const pendingKey = 'zvms.theme.pending'
  const scrollLockClass = 'zvms-theme-scroll-lock'
  const english = document.documentElement.lang.toLowerCase().startsWith('en')
  const text = english
    ? {
        title: 'Choose a theme',
        guide: 'Switching reloads the page, keeps you signed in, and can be changed later from your profile.',
        dismiss: 'Not now',
        close: 'Close',
        current: 'Current',
        stable: 'Stable',
        experimental: 'Experimental',
        loading: 'Loading themes…',
        error: 'Themes could not be loaded. Check your connection and try again.',
        retry: 'Retry',
        saving: 'Saving…',
        confirm: 'Switch & reload',
        currentAction: 'Current theme',
        saveFailed: 'Could not sync to your account. Please try again.',
        themeList: 'Available themes'
      }
    : {
        title: '选择站点主题',
        guide: '切换主题会整页刷新，登录状态保留，之后可在个人页随时更换。',
        dismiss: '稍后再选',
        close: '关闭',
        current: '当前主题',
        stable: '稳定',
        experimental: '试验版',
        loading: '正在加载主题…',
        error: '主题加载失败，请检查网络后重试。',
        retry: '重试',
        saving: '正在保存…',
        confirm: '切换并刷新',
        currentAction: '当前主题',
        saveFailed: '同步到账号失败，请重试。',
        themeList: '可选主题'
      }

  function read(key) {
    try { return localStorage.getItem(key) } catch { return null }
  }

  function write(key, value) {
    try { localStorage.setItem(key, value) } catch { /* 隐私模式仍可切换 */ }
  }

  function remove(key) {
    try { localStorage.removeItem(key) } catch { /* 同上 */ }
  }

  function hasToken() {
    return Boolean(read('token'))
  }

  function element(tag, className, content) {
    const node = document.createElement(tag)
    node.className = className
    if (content) node.textContent = content
    return node
  }

  async function fetchJson(url, options) {
    const controller = new AbortController()
    const timeout = setTimeout(() => controller.abort(), 5000)
    try {
      return await fetch(url, { ...options, signal: controller.signal })
    } finally {
      clearTimeout(timeout)
    }
  }

  const overlay = element('div', 'zvms-theme-overlay')
  overlay.hidden = true
  overlay.setAttribute('role', 'presentation')

  const dialog = element('div', 'zvms-theme-dialog')
  dialog.dataset.themeApp = active
  dialog.setAttribute('role', 'dialog')
  dialog.setAttribute('aria-modal', 'true')
  dialog.setAttribute('aria-labelledby', 'zvms-theme-title')
  dialog.setAttribute('aria-describedby', 'zvms-theme-guide')

  const header = element('div', 'zvms-theme-dialog__header')
  const heading = element('div', 'zvms-theme-dialog__heading')
  const title = element('h2', 'zvms-theme-dialog__title', text.title)
  title.id = 'zvms-theme-title'
  title.tabIndex = -1
  const guide = element('p', 'zvms-theme-dialog__guide', text.guide)
  guide.id = 'zvms-theme-guide'
  heading.append(title, guide)
  const closeButton = element('button', 'zvms-theme-dialog__close')
  closeButton.type = 'button'
  closeButton.setAttribute('aria-label', text.close)
  const closeGlyph = element('span', 'zvms-theme-dialog__close-glyph', '×')
  closeGlyph.setAttribute('aria-hidden', 'true')
  closeButton.append(closeGlyph)
  header.append(heading, closeButton)

  const body = element('div', 'zvms-theme-dialog__body')

  const skeletons = element('div', 'zvms-theme-dialog__skeletons')
  skeletons.hidden = true
  skeletons.setAttribute('aria-hidden', 'true')
  for (let i = 0; i < 3; i += 1) {
    const skeleton = element('div', 'zvms-theme-dialog__skeleton')
    skeleton.setAttribute('aria-hidden', 'true')
    skeleton.append(
      element('span', 'zvms-theme-dialog__skeleton-line zvms-theme-dialog__skeleton-line--title'),
      element('span', 'zvms-theme-dialog__skeleton-line'),
      element('span', 'zvms-theme-dialog__skeleton-line zvms-theme-dialog__skeleton-line--short')
    )
    skeletons.append(skeleton)
  }

  const list = element('div', 'zvms-theme-dialog__list')
  list.setAttribute('role', 'radiogroup')
  list.setAttribute('aria-label', text.themeList)
  list.hidden = true

  const errorBox = element('div', 'zvms-theme-dialog__error')
  errorBox.hidden = true
  errorBox.setAttribute('role', 'alert')
  const errorText = element('p', 'zvms-theme-dialog__error-text')
  const retryButton = element('button', 'zvms-theme-dialog__retry', text.retry)
  retryButton.type = 'button'
  errorBox.append(errorText, retryButton)

  body.append(skeletons, list, errorBox)

  const footer = element('div', 'zvms-theme-dialog__footer')
  const status = element('p', 'zvms-theme-dialog__status')
  status.setAttribute('role', 'status')
  status.setAttribute('aria-live', 'polite')
  status.setAttribute('aria-atomic', 'true')
  const actions = element('div', 'zvms-theme-dialog__actions')
  const dismiss = element('button', 'zvms-theme-dialog__dismiss', text.dismiss)
  dismiss.type = 'button'
  const confirm = element('button', 'zvms-theme-dialog__confirm')
  confirm.type = 'button'
  confirm.disabled = true
  const spinner = element('span', 'zvms-theme-dialog__spinner')
  spinner.setAttribute('aria-hidden', 'true')
  spinner.hidden = true
  const confirmLabel = element('span', 'zvms-theme-dialog__confirm-label', text.confirm)
  confirm.append(spinner, confirmLabel)
  actions.append(dismiss, confirm)
  footer.append(status, actions)

  dialog.append(header, body, footer)
  overlay.append(dialog)
  document.body.append(overlay)

  let choices
  let state = 'idle'
  let themes = []
  let cards = []
  let selectedId = ''
  let saving = false
  let saveError = false
  let firstVisit = false
  let opener = null

  async function loadThemes() {
    if (!hasToken()) throw new Error('Theme switching requires sign-in')
    if (choices) return choices
    const token = read('token')
    if (token) {
      try {
        // 主题目录的权威来源是后端注册表；后端同时给出每个主题的页面入口
        // ``path``，前端不再自己拼 ``/themes/<id>/``。
        let endpoint = `${base}/v1/themes`
        try {
          if (new URL(base).origin !== location.origin) {
            endpoint = `${location.origin}/api/v1/themes`
          }
        } catch { /* meta 不是绝对地址时只走它本身 */ }
        const response = await fetchJson(endpoint, {
          headers: { Accept: 'application/json', Authorization: `Bearer ${token}` },
          cache: 'no-store'
        })
        if (response.ok) {
          const payload = await response.json()
          const items = Array.isArray(payload?.data?.items) ? payload.data.items : []
          const catalog = items.filter((item) => {
            if (!item || typeof item.id !== 'string' || !/^[a-z0-9][a-z0-9-]*$/.test(item.id)) return false
            if (typeof item.label !== 'string' || !item.label) return false
            return typeof item.path === 'string' && /^\/(?:themes\/[a-z0-9][a-z0-9-]*\/)?$/.test(item.path)
          }).map((item) => ({
            id: item.id,
            label: item.label,
            description: typeof item.description === 'string' ? item.description : '',
            status: item.status,
            base: item.path
          }))
          if (catalog.length) {
            choices = catalog
            return choices
          }
        }
      } catch { /* 后端不可用时回落静态清单 */ }
    }
    const response = await fetchJson('/themes.json', {
      headers: { Accept: 'application/json' },
      cache: 'no-store'
    })
    if (!response.ok) throw new Error('Theme catalog unavailable')
    const manifest = await response.json()
    choices = manifest.themes.filter((item) => {
      if (!item || typeof item.id !== 'string' || !/^[a-z0-9][a-z0-9-]*$/.test(item.id) || typeof item.label !== 'string') return false
      const expected = item.id === manifest.default ? '/' : `/themes/${item.id}/`
      return item.status !== 'deprecated' && item.base === expected
    })
    if (!choices.length) {
      choices = undefined
      throw new Error('Empty theme catalog')
    }
    return choices
  }

  function requestTheme(endpoint, id, token) {
    const controller = new AbortController()
    const timeout = setTimeout(() => controller.abort(), 1500)
    const headers = { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' }
    try {
      const xuehai = Number(window.xhBrowserJava?.getUserId?.())
      if (Number.isFinite(xuehai) && xuehai > 0) headers['Xuehai-Id'] = String(xuehai)
    } catch { /* 没有学海桥时不带头 */ }
    return fetch(endpoint, {
      method: 'PUT',
      headers,
      body: JSON.stringify({ theme: id }),
      // 页面随即整页跳转；keepalive 让这次偏好写入在卸载后继续完成，
      // 否则切主题后刷新/换设备会读回旧偏好。
      keepalive: true,
      signal: controller.signal
    }).then((response) => response.ok).catch(() => false).finally(() => clearTimeout(timeout))
  }

  async function save(id) {
    if (!hasToken()) return false
    const token = read('token')
    if (!token) return false
    // 生产页面源和静态 API 源可能不同。先走同源 /api，避免平板上跨域预检失败。
    let sameOrigin = ''
    try {
      if (new URL(base).origin !== location.origin) {
        sameOrigin = `${location.origin}/api/v1/themes/me`
      }
    } catch { /* meta 不是绝对地址时只走它本身 */ }
    if (sameOrigin && await requestTheme(sameOrigin, id, token)) return true
    return requestTheme(`${base}/v1/themes/me`, id, token)
  }

  function apiEndpoint(path) {
    try {
      if (new URL(base).origin !== location.origin) return `${location.origin}/api${path}`
    } catch { /* meta 不是绝对地址时只走它本身 */ }
    return `${base}${path}`
  }

  /**
   * 后端决定当前账号应加载哪一套前端。入口页（`/` 或 `/themes/<id>/`）
   * 与后端返回的 path 不一致时整页跳转；带 `#/...` 的深链接只在同主题内保留。
   */
  async function followBackendEntry() {
    if (!hasToken() || read(pendingKey)) return
    const token = read('token')
    if (new URL(location.href).searchParams.has('choose-theme')) return
    if (location.pathname.endsWith('/login') || location.hash.startsWith('#/login')) return
    try {
      const response = await fetch(apiEndpoint('/v1/themes/entry'), {
        headers: { Accept: 'application/json', Authorization: `Bearer ${token}` },
        cache: 'no-store'
      })
      if (!response.ok) return
      const payload = await response.json()
      const path = payload?.data?.path
      if (typeof path !== 'string' || !/^\/(?:themes\/[a-z0-9][a-z0-9-]*\/)?$/.test(path)) return
      const current = active === 'canary' ? '/' : `/themes/${active}/`
      if (path === current) return
      location.replace(path === '/' ? '/' : `${path}${location.hash}`)
    } catch { /* 后端不可达时保留当前入口 */ }
  }

  /** 上一次切换没写进后端时，在当前页补写一次；成功后解除入口锁定。 */
  async function retryPending() {
    if (!read(pendingKey) || !hasToken()) return
    if (await save(active)) remove(pendingKey)
  }

  function clearQuery() {
    const url = new URL(location.href)
    if (!url.searchParams.has('choose-theme')) return
    url.searchParams.delete('choose-theme')
    history.replaceState(history.state, '', url)
  }

  function updateActions() {
    const selected = themes.find((theme) => theme.id === selectedId)
    const isCurrent = Boolean(selected) && selected.id === active
    if (saving) {
      confirm.disabled = true
      confirm.classList.add('is-loading')
      confirm.setAttribute('aria-busy', 'true')
      spinner.hidden = false
      confirmLabel.textContent = text.saving
      closeButton.disabled = true
      dismiss.disabled = true
    } else {
      confirm.classList.remove('is-loading')
      confirm.removeAttribute('aria-busy')
      spinner.hidden = true
      closeButton.disabled = false
      dismiss.disabled = false
      if (state !== 'ready' || !selected || isCurrent) {
        confirm.disabled = true
      } else {
        confirm.disabled = false
      }
      confirmLabel.textContent = isCurrent ? text.currentAction : (state === 'ready' && saveError ? text.retry : text.confirm)
    }
    cards.forEach((card) => { card.disabled = saving })
  }

  function updateSelection() {
    cards.forEach((card) => {
      const selected = card.dataset.themeId === selectedId
      card.classList.toggle('is-selected', selected)
      card.setAttribute('aria-checked', selected ? 'true' : 'false')
      card.tabIndex = selected ? 0 : -1
    })
  }

  function selectTheme(id) {
    if (saving || state !== 'ready') return
    if (!themes.some((theme) => theme.id === id)) return
    if (selectedId === id) return
    selectedId = id
    if (saveError) {
      saveError = false
      status.textContent = ''
      delete status.dataset.state
    }
    updateSelection()
    updateActions()
  }

  function showSkeletons() {
    list.hidden = true
    list.replaceChildren()
    cards = []
    errorBox.hidden = true
    skeletons.hidden = false
  }

  function renderCards() {
    cards = themes.map((theme) => {
      const card = element('button', 'zvms-theme-dialog__option')
      card.type = 'button'
      card.dataset.themeId = theme.id
      card.setAttribute('role', 'radio')
      const head = element('span', 'zvms-theme-dialog__option-head')
      head.append(element('strong', 'zvms-theme-dialog__label', theme.label))
      const badges = element('span', 'zvms-theme-dialog__badges')
      if (theme.id === active) {
        badges.append(element('span', 'zvms-theme-dialog__badge zvms-theme-dialog__current', text.current))
      }
      if (theme.status === 'stable' || theme.status === 'experimental') {
        const badge = element(
          'span',
          `zvms-theme-dialog__badge zvms-theme-dialog__badge--status is-${theme.status}`,
          theme.status === 'stable' ? text.stable : text.experimental
        )
        badges.append(badge)
      }
      if (badges.childNodes.length) head.append(badges)
      card.append(head)
      const description = element(
        'span',
        'zvms-theme-dialog__description',
        typeof theme.description === 'string' ? theme.description : ''
      )
      card.append(description)
      card.addEventListener('click', () => { selectTheme(theme.id) })
      return card
    })
    list.replaceChildren(...cards)
    skeletons.hidden = true
    errorBox.hidden = true
    list.hidden = false
    updateSelection()
    updateActions()
  }

  async function fetchAndRender() {
    if (overlay.hidden) return
    state = 'loading'
    saveError = false
    themes = []
    selectedId = ''
    status.textContent = text.loading
    delete status.dataset.state
    dialog.setAttribute('aria-busy', 'true')
    showSkeletons()
    updateActions()
    try {
      const items = await loadThemes()
      if (overlay.hidden) return
      themes = items
      selectedId = themes.some((theme) => theme.id === active) ? active : themes[0].id
      state = 'ready'
      status.textContent = ''
      renderCards()
      dialog.removeAttribute('aria-busy')
      const focused = cards.find((card) => card.dataset.themeId === selectedId) || cards[0]
      if (focused && !saving) focused.focus()
    } catch {
      if (overlay.hidden) return
      state = 'error'
      themes = []
      cards = []
      selectedId = ''
      list.replaceChildren()
      list.hidden = true
      skeletons.hidden = true
      errorText.textContent = text.error
      errorBox.hidden = false
      status.textContent = ''
      delete status.dataset.state
      dialog.removeAttribute('aria-busy')
      updateActions()
      retryButton.focus()
    }
  }

  async function confirmSelection() {
    if (!hasToken() || saving || state !== 'ready') return
    const theme = themes.find((item) => item.id === selectedId)
    if (!theme || theme.id === active) return
    saving = true
    saveError = false
    status.textContent = text.saving
    delete status.dataset.state
    updateActions()
    let saved = false
    try { saved = await save(theme.id) } catch { saved = false }
    if (!saved) {
      saving = false
      saveError = true
      status.textContent = text.saveFailed
      status.dataset.state = 'error'
      updateActions()
      confirm.focus()
      return
    }
    write(guideKey, 'done')
    remove(pendingKey)
    write('zvms.theme', theme.id)
    status.textContent = ''
    location.assign(theme.base)
  }

  function close(reason) {
    if (overlay.hidden || saving) return
    overlay.hidden = true
    if (firstVisit && (reason === 'dismiss' || reason === 'close' || reason === 'select')) {
      write(guideKey, 'done')
    }
    firstVisit = false
    document.documentElement.classList.remove(scrollLockClass)
    document.body.classList.remove(scrollLockClass)
    clearQuery()
    const target = opener
    opener = null
    if (target && typeof target.focus === 'function') {
      try {
        if (document.contains(target)) target.focus()
      } catch { /* 元素已卸载时忽略 */ }
    }
  }

  function trapFocus(event) {
    const focusable = Array.from(
      dialog.querySelectorAll('button:not([disabled]), a[href], [tabindex]:not([tabindex="-1"])')
    ).filter((node) => !node.hidden && node.offsetParent !== null && !node.closest('[hidden]'))
    if (!focusable.length) {
      event.preventDefault()
      title.focus()
      return
    }
    const first = focusable[0]
    const last = focusable[focusable.length - 1]
    if (event.shiftKey) {
      if (document.activeElement === first || !dialog.contains(document.activeElement)) {
        event.preventDefault()
        last.focus()
      }
    } else if (document.activeElement === last || !dialog.contains(document.activeElement)) {
      event.preventDefault()
      first.focus()
    }
  }

  async function open(showGuide, trigger) {
    if (!hasToken() || !overlay.hidden || saving) return
    opener = trigger || null
    firstVisit = Boolean(showGuide)
    saveError = false
    selectedId = active
    guide.hidden = !firstVisit
    const shell = active === 'canary' ? document.querySelector('.yg-phi') : null
    const container = shell || document.body
    container.append(overlay)
    document.documentElement.classList.add(scrollLockClass)
    document.body.classList.add(scrollLockClass)
    overlay.hidden = false
    title.focus()
    await fetchAndRender()
  }

  closeButton.addEventListener('click', () => { close('close') })
  dismiss.addEventListener('click', () => { close('dismiss') })
  confirm.addEventListener('click', () => { void confirmSelection() })
  retryButton.addEventListener('click', () => {
    if (saving || state === 'loading') return
    choices = undefined
    void fetchAndRender()
  })
  overlay.addEventListener('click', (event) => {
    if (event.target === overlay && !saving) close('backdrop')
  })
  dialog.addEventListener('keydown', (event) => {
    if (event.key === 'Tab') {
      trapFocus(event)
      return
    }
    if (event.key === 'Escape') {
      event.preventDefault()
      if (!saving) close('escape')
    }
  })
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && !overlay.hidden && !saving) close('escape')
  })
  list.addEventListener('keydown', (event) => {
    if (saving || state !== 'ready' || !cards.length) return
    const currentIndex = cards.indexOf(document.activeElement)
    if (currentIndex < 0) return
    let next = -1
    if (event.key === 'ArrowRight' || event.key === 'ArrowDown') next = (currentIndex + 1) % cards.length
    else if (event.key === 'ArrowLeft' || event.key === 'ArrowUp') next = (currentIndex - 1 + cards.length) % cards.length
    else if (event.key === 'Home') next = 0
    else if (event.key === 'End') next = cards.length - 1
    if (next < 0) return
    event.preventDefault()
    const target = cards[next]
    selectTheme(target.dataset.themeId)
    target.focus()
  })
  document.addEventListener('click', (event) => {
    const trigger = event.target instanceof Element && event.target.closest('[data-zvms-theme-picker]')
    if (!trigger || event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.altKey || event.shiftKey) return
    event.preventDefault()
    if (!hasToken()) return
    void open(false, trigger)
  })

  void retryPending()
  void followBackendEntry()

  const url = new URL(location.href)
  if (url.searchParams.has('choose-theme')) {
    if (hasToken()) void open(!read(guideKey))
    else clearQuery()
  } else if (hasToken() && !read(guideKey)) {
    // 等候首屏完成，未登录或目录缺失时保持静默，不打断本地开发或独立部署。
    const ready = () => {
      setTimeout(() => {
        if (!hasToken()) return
        void loadThemes().then((items) => {
          if (hasToken() && items.length > 1 && !read(guideKey)) void open(true)
        }).catch(() => {})
      }, 650)
    }
    if (document.readyState === 'complete') ready()
    else window.addEventListener('load', ready, { once: true })
  }
})()
