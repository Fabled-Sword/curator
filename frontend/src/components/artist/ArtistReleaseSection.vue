<template>
  <!-- Who sees this artist's pictures, and from when: a group first, then
       everyone signed in on a later date, or nobody (the default). A picture
       kept from viewers stays hidden whatever this says. -->
  <section class="fc-artist-mgmt__sec fc-artist-release">
    <h2 class="fc-h2">Who can see this artist</h2>
    <p class="fc-artist-release__line">{{ summary }}</p>
    <v-progress-linear v-if="loading" indeterminate class="my-2" />
    <template v-else>
      <AudienceList
        v-model="rows" dated everyone empty-text="Only editors and admins, for now"
        placeholder="Release to a group, a person or everyone…"
      />
      <v-alert v-if="error" type="warning" variant="tonal" density="compact" class="mt-3">
        {{ error }}
      </v-alert>
      <div class="d-flex justify-end mt-3">
        <v-btn color="accent" variant="tonal" :loading="saving" :disabled="!dirty" @click="save">
          Save
        </v-btn>
      </div>
    </template>
  </section>
</template>

<script setup>
import { computed, ref, watch } from 'vue'

import { useApi } from '../../composables/useApi.js'
import { releaseBody, releaseLine, rowFromServer } from '../../utils/releases.js'
import { toast } from '../../utils/toast.js'
import AudienceList from '../sharing/AudienceList.vue'

const props = defineProps({ artistId: { type: Number, required: true } })

const api = useApi()
const saved = ref([])
const rows = ref([])
const loading = ref(false)
const saving = ref(false)
const error = ref('')

const summary = computed(() => {
  const line = releaseLine(saved.value)
  return line ? `Released to ${line}` : 'Not released: viewers see none of these pictures'
})
const dirty = computed(() => JSON.stringify(rows.value.map(releaseBody))
  !== JSON.stringify(saved.value.map(rowFromServer).map(releaseBody)))

function take (releases) {
  saved.value = releases
  rows.value = releases.map(rowFromServer)
}

watch(() => props.artistId, async (id) => {
  loading.value = true
  error.value = ''
  try {
    take((await api.get(`/api/artists/${id}/releases`)).releases)
  } catch (e) {
    error.value = e?.body?.detail || e.message
  } finally {
    loading.value = false
  }
}, { immediate: true })

async function save () {
  saving.value = true
  error.value = ''
  try {
    const body = await api.put(`/api/artists/${props.artistId}/releases`, {
      body: { releases: rows.value.map(releaseBody) },
    })
    take(body.releases)
    toast({ text: 'Releases saved', type: 'success' })
  } catch (e) {
    error.value = e?.body?.detail || e.message
  } finally {
    saving.value = false
  }
}
</script>

<style scoped>
.fc-artist-release__line {
  margin: 0 0 8px;
  font-size: 0.85rem;
  color: rgb(var(--v-theme-on-surface-variant));
}
</style>
