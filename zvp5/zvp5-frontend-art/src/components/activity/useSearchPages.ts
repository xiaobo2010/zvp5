import { computed, ref, shallowRef } from 'vue'
import { resolveErrorMessage } from '@/utils/errorMessage'

// The API paginates activities, people and registrations separately. Cache their
// filtered results and read one hit ahead to tell whether another UI page exists.
export function useSearchPages<T>(size: number) {
  const rows = shallowRef<T[]>([])
  const page = ref(1)
  const busy = ref(false)
  const error = ref('')
  const results = computed(() => rows.value.slice((page.value - 1) * size, page.value * size))
  const hasNext = computed(() => rows.value.length > page.value * size)
  let source: AsyncGenerator<T[]> | undefined
  let signal: AbortSignal

  async function goTo(target: number) {
    if (busy.value || target < 1 || signal.aborted) return
    const current = signal
    busy.value = true
    try {
      while (source && rows.value.length <= target * size) {
        const batch = await source.next()
        if (current.aborted) return
        if (batch.done) source = undefined
        else rows.value = rows.value.concat(batch.value)
      }
      page.value = Math.min(target, Math.max(1, Math.ceil(rows.value.length / size)))
    } catch (reason) {
      if (!current.aborted) error.value = resolveErrorMessage(reason, 'activity.search.failed')
    } finally {
      if (!current.aborted) busy.value = false
    }
  }

  function reset(batches: AsyncGenerator<T[]> | undefined, request: AbortSignal, target = 1) {
    signal = request
    source = batches
    page.value = 1
    rows.value = []
    error.value = ''
    busy.value = false
    if (source) void goTo(target)
  }

  return { rows, results, page, hasNext, busy, error, goTo, reset }
}
