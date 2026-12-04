import { nextTick, shallowRef } from 'vue'
import type { RouteLocationNormalized, Router } from 'vue-router'
import '@/styles/route-transition.css'

/**
 * Non-blocking state for slow route changes. It is deliberately driven by the
 * router only: no page/API is allowed to toggle it, so showing the pending
 * indicator never starts an extra request or delays already-ready content.
 */
export const routeLoading = shallowRef<'default' | null>(null)

interface ViewTransitionLike {
  ready: Promise<void>
  finished: Promise<void>
  updateCallbackDone: Promise<void>
  skipTransition(): void
}

type StartViewTransition = (
  update: () => Promise<void> | void
) => ViewTransitionLike

interface PendingNavigation {
  to: RouteLocationNormalized
  timer: number
  animate: boolean
  complete?: () => void
}

const LOADING_DELAY = 220

function prefersReducedMotion(): boolean {
  return typeof window.matchMedia === 'function'
    && window.matchMedia('(prefers-reduced-motion: reduce)').matches
}

/**
 * A route is the same "screen" when its committed URL is identical. Pro uses a
 * hash router, so `fullPath` already contains the page query/mode that changes
 * the rendered surface (e.g. /volunteers/:id or /manage/users/:id).
 */
export function screenKey(route: RouteLocationNormalized): string {
  return route.fullPath
}

function pageSurface(): HTMLElement | null {
  return document.querySelector<HTMLElement>('[data-page-surface]')
    ?? document.querySelector<HTMLElement>('main#main')
}

function supportsWaapi(): boolean {
  const surface = pageSurface()
  return Boolean(surface && typeof surface.animate === 'function')
}

function animateSurface(
  keyframes: Keyframe[],
  options: KeyframeAnimationOptions
): Animation | undefined {
  const surface = pageSurface()
  return supportsWaapi() && surface
    ? surface.animate(keyframes, options)
    : undefined
}

/**
 * Arm the delayed loader for every non-identical destination, including the
 * first navigation of a direct deep link. The initial page has no outgoing
 * snapshot to animate, but its lazy chunk can still take long enough to need
 * the loader. Reduced motion only removes the slide, never the feedback.
 */
function armPending(
  to: RouteLocationNormalized,
  from: RouteLocationNormalized
): PendingNavigation | undefined {
  const initial = !from.matched.length
  if (!initial && screenKey(to) === screenKey(from)) return undefined

  const pending: PendingNavigation = {
    to,
    timer: 0,
    animate: !initial && !prefersReducedMotion(),
  }
  pending.timer = window.setTimeout(() => {
    if (pendingNavigation === pending) routeLoading.value = 'default'
  }, LOADING_DELAY)
  return pending
}

let pendingNavigation: PendingNavigation | undefined

function clearPending(): void {
  if (pendingNavigation) {
    window.clearTimeout(pendingNavigation.timer)
    pendingNavigation.complete?.()
    pendingNavigation = undefined
  }
  routeLoading.value = null
}

export function installPageTransition(router: Router): void {
  if (typeof document.startViewTransition !== 'function') {
    installSlideFallback(router)
    return
  }

  const startViewTransition = (
    document as Document & { startViewTransition: StartViewTransition }
  ).startViewTransition.bind(document)

  let active: ViewTransitionLike | undefined

  function slide(update: () => Promise<void>): ViewTransitionLike {
    active?.skipTransition()
    const transition = startViewTransition(update)
    active = transition
    void transition.ready.catch(() => undefined)
    void transition.finished
      .catch(() => undefined)
      .finally(() => {
        if (active === transition) active = undefined
      })
    return transition
  }

  router.beforeEach((to, from) => {
    // A newer navigation always supersedes the old pending timer/transition.
    clearPending()
    pendingNavigation = armPending(to, from)
  })

  router.beforeResolve(async (to) => {
    const navigation = pendingNavigation
    if (navigation?.to !== to) return
    window.clearTimeout(navigation.timer)

    // Reduced motion, or the very first page, keeps the shell static but lets
    // the delayed loader survive until afterEach clears it.
    if (!navigation.animate) return
    if (active) await active.finished.catch(() => undefined)
    if (pendingNavigation !== navigation) return

    // The overlay is only a pacing hint. Clear it before the snapshot so the
    // outgoing and incoming pages are what animate, not a loader card.
    routeLoading.value = null

    // Capture the old page before Vue Router commits the next route.
    let allowNavigation!: () => void
    const ready = new Promise<void>((resolve) => { allowNavigation = resolve })
    const committed = new Promise<void>((resolve) => { navigation.complete = resolve })
    const transition = slide(async () => {
      allowNavigation()
      await committed
      await nextTick()
    })
    void transition.updateCallbackDone.catch(allowNavigation)
    await ready
  })

  router.afterEach((to) => {
    // A stale afterEach must not clear a newer navigation's loader.
    if (pendingNavigation?.to === to) clearPending()
  })
  router.onError((_error, to) => {
    if (pendingNavigation?.to === to) clearPending()
  })
}

/**
 * Browsers without the View Transitions API still get the recognizable stairs
 * motion through WAAPI. The static shell is untouched: only the page surface
 * exits left and enters from the right. If WAAPI is also missing, navigation
 * still works and the delayed loader remains the only feedback.
 */
function installSlideFallback(router: Router): void {
  let animation: Animation | undefined

  function cancelVisual(): void {
    animation?.cancel()
    animation = undefined
  }

  function clearFallback(): void {
    clearPending()
    cancelVisual()
  }

  router.beforeEach((to, from) => {
    // Reset the old target and cancel any in-flight exit/enter animation so a
    // newer navigation cannot be mutated by the previous one.
    clearFallback()
    pendingNavigation = armPending(to, from)
  })

  router.beforeResolve(async (to) => {
    const navigation = pendingNavigation
    if (navigation?.to !== to) return
    window.clearTimeout(navigation.timer)

    // Initial deep links and reduced motion keep the loader but do not slide.
    if (!navigation.animate) return
    if (!supportsWaapi()) return

    routeLoading.value = null
    cancelVisual()
    const exiting = animateSurface(
      [
        { transform: 'translateX(0)', opacity: 1 },
        { transform: 'translateX(-2rem)', opacity: 0 },
      ],
      { duration: 150, easing: 'ease-in', fill: 'forwards' }
    )
    animation = exiting
    await exiting?.finished.catch(() => undefined)
    if (pendingNavigation !== navigation) return
  })

  router.afterEach(async (to, _from, failure) => {
    // A stale afterEach must not touch a newer navigation's pending target or
    // loader. Only the navigation that owns the pending record may settle it.
    if (pendingNavigation?.to !== to) return
    const navigation = pendingNavigation
    pendingNavigation = undefined
    window.clearTimeout(navigation.timer)
    routeLoading.value = null
    cancelVisual()
    if (failure || !navigation.animate) return
    await nextTick()
    if (router.currentRoute.value !== to) return
    animation = animateSurface(
      [
        { transform: 'translateX(2rem)', opacity: 0 },
        { transform: 'translateX(0)', opacity: 1 },
      ],
      { duration: 230, easing: 'cubic-bezier(.23, 1, .32, 1)' }
    )
  })

  router.onError((_error, to) => {
    if (pendingNavigation?.to !== to) return
    clearFallback()
  })
}
