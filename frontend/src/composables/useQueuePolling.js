import { onMounted, onUnmounted } from 'vue'

import { useSystemActivityStore } from '../stores/systemActivity.js'

// Keeps the worker queue depths fresh while a Settings page is open, so each
// task tile's queue bar shows whether its job is already queued or running
// before someone starts it again. Every 4 s, skipped while the tab is hidden.
export function useQueuePolling () {
  const activity = useSystemActivityStore()
  let timer = null
  onMounted(() => {
    activity.loadQueues()
    timer = setInterval(() => {
      if (!document.hidden) activity.loadQueues()
    }, 4000)
  })
  onUnmounted(() => {
    if (timer) { clearInterval(timer); timer = null }
  })
}
