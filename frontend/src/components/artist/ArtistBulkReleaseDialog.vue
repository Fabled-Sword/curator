<template>
  <!-- Release several artists at once: pick them, pick who sees them and
       from when, and every one of them gets exactly those releases (what
       each had before is replaced). -->
  <v-dialog
    :model-value="modelValue" max-width="560" scrollable
    @update:model-value="emit('update:modelValue', $event)"
  >
    <v-card>
      <v-card-title>Release artists</v-card-title>
      <v-card-text>
        <v-autocomplete
          v-model="artistIds" :items="names" item-title="name" item-value="id"
          label="Artists" variant="outlined" density="comfortable" multiple chips closable-chips
          :loading="loadingNames" class="mb-4" hide-details
        />
        <h3 class="fc-bulkrel__heading">Who can see them</h3>
        <AudienceList
          v-model="rows" dated everyone empty-text="Nobody: releasing to nobody takes them back"
          placeholder="Add a group, a person or everyone…"
        />
        <v-alert v-if="error" type="warning" variant="tonal" density="compact" class="mt-3">
          {{ error }}
        </v-alert>
      </v-card-text>
      <v-card-actions>
        <span class="fc-bulkrel__note">Replaces what each artist had</span>
        <v-spacer />
        <v-btn variant="text" @click="emit('update:modelValue', false)">Cancel</v-btn>
        <v-btn
          color="accent" variant="flat" :loading="saving" :disabled="!artistIds.length"
          @click="release"
        >Release {{ artistIds.length || '' }}</v-btn>
      </v-card-actions>
    </v-card>
  </v-dialog>
</template>

<script setup>
import { ref } from 'vue'

import { useApi } from '../../composables/useApi.js'
import { releaseBody } from '../../utils/releases.js'
import { toast } from '../../utils/toast.js'
import AudienceList from '../sharing/AudienceList.vue'

defineProps({ modelValue: { type: Boolean, default: false } })
const emit = defineEmits(['update:modelValue', 'released'])

const api = useApi()
const names = ref([])
const loadingNames = ref(false)
const artistIds = ref([])
const rows = ref([])
const saving = ref(false)
const error = ref('')

async function loadNames () {
  if (names.value.length || loadingNames.value) return
  loadingNames.value = true
  try {
    names.value = await api.get('/api/artists/names')
  } catch (e) {
    error.value = e.message
  } finally {
    loadingNames.value = false
  }
}
// Mounted when opened (ArtistsView), so the names load then.
loadNames()

async function release () {
  saving.value = true
  error.value = ''
  try {
    const body = await api.post('/api/artists/releases', {
      body: { artist_ids: artistIds.value, releases: rows.value.map(releaseBody) },
    })
    const n = body.artists.length
    toast({ text: `Released ${n} ${n === 1 ? 'artist' : 'artists'}`, type: 'success' })
    emit('released', body.artists)
    emit('update:modelValue', false)
    artistIds.value = []
    rows.value = []
  } catch (e) {
    error.value = e?.body?.detail || e.message
  } finally {
    saving.value = false
  }
}
</script>

<style scoped>
.fc-bulkrel__heading { margin: 0 0 6px; font-size: 0.9rem; font-weight: 600; }
.fc-bulkrel__note {
  padding-left: 8px;
  font-size: 0.8rem;
  color: rgb(var(--v-theme-on-surface-variant));
}
</style>
