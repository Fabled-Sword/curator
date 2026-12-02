import { ref, computed } from 'vue'
import { useApi } from './useApi.js'
import { useAsyncAction } from './useAsyncAction.js'
import { useInflightToken } from './useInflightToken.js'

// A cursor-paged list: the server answers `{ [itemsKey]: [...], next_cursor }`
// and the list grows page by page until next_cursor is null.
//
//   const list = useCursorList('/api/tags/directory', {
//     params: () => ({ kind: kind.value, q: q.value }),
//   })
//   list.items / list.loading / list.error / list.hasMore / list.isEmpty
//   list.loadMore()   — the next page (the first, on a fresh list)
//   list.reset()      — drop everything and load page one again, for a
//                       changed filter
//
// Two guards every such list needs:
//   - an inflight token, so typing "alice" then "alice bob" discards the
//     first answer instead of showing it under the second query;
//   - `isEmpty` only after a load has finished, so "nothing matches" never
//     flashes before the first page arrives or between a filter change and
//     its fetch.
// `params` returns the filters; null, undefined and '' are left out.
export function useCursorList(endpoint, { params = () => ({}), itemsKey = 'cards', pageSize = 60 } = {}) {
  const api = useApi()
  const items = ref([])
  const nextCursor = ref(null)
  const loaded = ref(false)
  const { loading, error, run } = useAsyncAction({ errorAs: 'message' })
  const inflight = useInflightToken()
  let started = false

  // One page at a time. Two loads at once each throw the other's answer
  // away (the inflight token), and the discarded one still ends `loading`,
  // which shows the scroll sentinel again and starts a third: two requests
  // for page one could chase each other for as long as they overlapped.
  let pending = null

  function loadMore() {
    if (pending) return pending
    if (started && nextCursor.value === null) return Promise.resolve()
    const p = fetchPage().finally(() => { if (pending === p) pending = null })
    pending = p
    return p
  }

  async function fetchPage() {
    const t = inflight.claim()
    await run(async () => {
      const query = { limit: pageSize }
      for (const [key, value] of Object.entries(params())) {
        if (value !== null && value !== undefined && value !== '') query[key] = value
      }
      if (nextCursor.value) query.cursor = nextCursor.value
      const body = await api.get(endpoint, { params: query })
      if (!t.isCurrent()) return
      items.value.push(...body[itemsKey])
      nextCursor.value = body.next_cursor
      started = true
    })
    if (t.isCurrent()) loaded.value = true
  }

  async function reset() {
    inflight.cancel()
    pending = null
    items.value = []
    nextCursor.value = null
    started = false
    loaded.value = false
    await loadMore()
  }

  const hasMore = computed(() => !started || nextCursor.value !== null)
  const isEmpty = computed(
    () => loaded.value && !loading.value
      && items.value.length === 0 && error.value === null
  )

  return { items, loading, error, hasMore, isEmpty, loadMore, reset }
}
