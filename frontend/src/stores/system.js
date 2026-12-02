import { defineStore } from 'pinia'
import { ref } from 'vue'
import { useApi } from '../composables/useApi.js'

export const useSystemStore = defineStore('system', () => {
  const api = useApi()
  // NOT what the nav dot reads any more: that is the
  // whole-stack verdict in systemHealth.js. /api/health only proves the web
  // container is serving, which is why a green dot here sat happily beside a
  // dead worker. refreshHealth() is still called — it is also how build/version
  // info arrives — so this stays as its by-product rather than its purpose.
  const healthy = ref(null)
  // What the instance says it is. With no version image tags published,
  // this is the only answer to "which build is this?" —
  // there is no registry name left to check it against.
  //
  // Three states, and collapsing any two of them would lie:
  //   buildLoaded=false            we have not asked yet   -> render nothing
  //   buildLoaded=true, version='' the build cannot say    -> render "unknown"
  //   buildLoaded=true, version=x  this build is x
  // A blank footer would read as "no version", which is a different claim.
  const buildVersion = ref('')
  const buildChannel = ref('')
  const buildLoaded = ref(false)
  const stats = ref(null)
  const statsLoading = ref(false)

  async function refreshHealth() {
    try {
      const body = await api.get('/api/health')
      healthy.value = body.status === 'ok'
      // Absent means "cannot say" — the server omits these rather than
      // sending empty strings, so `?? ''` preserves that rather than
      // inventing a value for it.
      buildVersion.value = body.version ?? ''
      buildChannel.value = body.channel ?? ''
      buildLoaded.value = true
    } catch {
      healthy.value = false
      // Deliberately NOT setting buildLoaded: a failed health call tells us
      // nothing about the build, and claiming "unknown" would present a
      // network blip as a defective image.
    }
  }

  async function refreshStats() {
    statsLoading.value = true
    try {
      stats.value = await api.get('/api/system/stats')
    } finally {
      statsLoading.value = false
    }
  }

  return {
    healthy, stats, statsLoading, refreshHealth, refreshStats,
    buildVersion, buildChannel, buildLoaded,
  }
})
