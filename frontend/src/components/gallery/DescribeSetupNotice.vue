<template>
  <!-- Search by description needs model files on the server. This says what
       is missing, starts the download on request (it shows in Activity), and
       runs the search once the files are in place. -->
  <v-alert
    v-if="setup"
    :type="setup.supported ? 'info' : 'warning'" variant="tonal"
    class="mb-4" density="comfortable"
  >
    <template v-if="setup.enabled === false">
      Search by description is turned off. Turn it on in
      <router-link :to="{ name: 'settings', query: { tab: 'features' } }">Settings → Features → Search</router-link>.
    </template>
    <template v-else-if="!setup.supported">
      Search by description needs a SigLIP 2 embedding model. This library uses
      {{ setup.model }}.
    </template>
    <template v-else-if="setup.fetching">
      <div class="mb-2">Downloading the search model files from Hugging Face…</div>
      <v-progress-linear indeterminate rounded />
    </template>
    <template v-else>
      <div class="mb-2">
        Search by description needs {{ needsWeights ? 'the model weights (several GB)' : 'the model’s text files (a small download)' }}
        for {{ setup.model }}, from Hugging Face.
      </div>
      <v-btn
        color="accent" variant="flat" size="small" rounded="pill"
        prepend-icon="mdi-download" :loading="starting" @click="start"
      >Download</v-btn>
    </template>
  </v-alert>
</template>

<script setup>
import { computed, onUnmounted, ref, watch } from 'vue'

import { useGalleryStore } from '../../stores/gallery.js'
import { toast } from '../../utils/toast.js'

const store = useGalleryStore()
const setup = computed(() => store.describeSetup)
const needsWeights = computed(() => (setup.value?.missing || []).some((f) => f.startsWith('model.')))
const starting = ref(false)
let poll = null

async function start () {
  starting.value = true
  try {
    await store.startDescribeSetup()
  } catch (e) {
    toast({ text: `Could not start the download: ${e.message}`, type: 'error' })
  } finally {
    starting.value = false
  }
}

// While the download runs, check every 5 s; run the search once it's ready.
async function check () {
  try {
    const state = await store.refreshDescribeSetup()
    if (state.ready) await store.loadDescribe()
  } catch { /* keep polling; the next check may answer */ }
}

watch(() => setup.value?.fetching, (fetching) => {
  if (fetching && !poll) poll = setInterval(check, 5000)
  if (!fetching && poll) { clearInterval(poll); poll = null }
}, { immediate: true })

onUnmounted(() => { if (poll) clearInterval(poll) })
</script>
