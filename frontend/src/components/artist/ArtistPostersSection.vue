<template>
  <!-- Who posted this artist's posts, read from each post's record, and
       a way to remove everything by the posters you tick. Shown only when some
       record names a poster (today, Discord messages). Nothing is deleted until
       the preview has been read and its token confirmed. -->
  <section v-if="list && list.posters.length" class="fc-posters">
    <h2 class="fc-h2">Posters</h2>
    <p class="fc-muted text-body-2 mb-2">
      Tick anyone whose posts don't belong here, then remove their posts.
    </p>
    <v-table density="compact" class="fc-posters__table">
      <tbody>
        <tr
          v-for="p in list.posters" :key="p.key"
          class="fc-posters__row" @click="toggle(p.key)"
        >
          <td class="fc-posters__check">
            <v-checkbox-btn
              :model-value="chosen.includes(p.key)" density="compact"
              :aria-label="`Remove posts by ${p.name}`"
              @click.stop="toggle(p.key)"
            />
          </td>
          <td>
            {{ p.name }}
            <v-chip v-if="isThisArtist(p)" size="x-small" variant="tonal" class="ml-2">
              this artist
            </v-chip>
          </td>
          <td class="text-right fc-posters__n">{{ p.posts }}</td>
        </tr>
      </tbody>
    </v-table>
    <div class="d-flex align-center flex-wrap mt-2 fc-posters__foot">
      <v-btn
        size="small" variant="tonal" rounded="pill" color="error"
        prepend-icon="mdi-account-remove" :disabled="!chosen.length"
        @click="openPreview"
      >Remove their posts…</v-btn>
      <span v-if="list.unknown_posts" class="fc-muted text-caption">
        {{ list.unknown_posts }} older post{{ list.unknown_posts === 1 ? '' : 's' }}
        don't say who posted them and are never removed here.
      </span>
    </div>

    <v-dialog v-model="previewOpen" max-width="520">
      <v-card>
        <v-card-title class="fc-h2">Remove posts by {{ chosenNames }}</v-card-title>
        <v-card-text class="text-body-2">
          <v-progress-linear v-if="loading" indeterminate color="accent" class="mb-3" />
          <v-alert v-else-if="error" type="warning" variant="tonal" density="compact">
            {{ error }}
          </v-alert>
          <v-alert v-else-if="result" type="success" variant="tonal" density="compact">
            Removed {{ result.posts_deleted }} post(s), {{ result.images_deleted }} picture(s)
            and {{ result.attachments_deleted }} attachment(s).
            <template v-if="result.grouped_deleted">
              {{ result.grouped_deleted }} grouped post(s) were ungrouped; the rest
              regroup on the next sweep.
            </template>
          </v-alert>
          <template v-else-if="preview">
            <p class="mb-2">
              {{ preview.posts }} post(s), {{ preview.images }} picture(s) found only on
              them, and {{ preview.attachments }} attachment(s).
            </p>
            <p v-if="preview.grouped" class="mb-2">
              {{ preview.grouped }} grouped post(s) that include them are ungrouped; the
              rest regroup on the next sweep.
            </p>
            <p class="fc-muted">
              A picture that is also on a post you keep stays.
            </p>
          </template>
        </v-card-text>
        <v-card-actions>
          <v-spacer />
          <v-btn variant="text" @click="previewOpen = false">
            {{ result ? 'Close' : 'Cancel' }}
          </v-btn>
          <v-btn
            v-if="preview && preview.posts && !result"
            color="error" variant="flat" :loading="busy"
            @click="confirmOpen = true"
          >Remove {{ preview.posts }} post(s)</v-btn>
        </v-card-actions>
      </v-card>
      <DestructiveConfirmModal
        v-if="preview"
        v-model="confirmOpen"
        action="delete" kind="posters' posts" tier="C"
        :expected-token-override="preview.confirm_token"
        :projected-counts="{ posts: preview.posts, pictures: preview.images,
                             attachments: preview.attachments, grouped: preview.grouped }"
        @confirm="onConfirm"
      />
    </v-dialog>
  </section>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue'

import { useApi } from '../../composables/useApi.js'
import { useArtistStore } from '../../stores/artist.js'
import DestructiveConfirmModal from '../modal/DestructiveConfirmModal.vue'

const props = defineProps({
  artistId: { type: Number, required: true },
  artistName: { type: String, required: true },
  artistSlug: { type: String, required: true },
})

const api = useApi()
const artistStore = useArtistStore()

const list = ref(null)
const chosen = ref([])
const previewOpen = ref(false)
const confirmOpen = ref(false)
const loading = ref(false)
const busy = ref(false)
const error = ref('')
const preview = ref(null)
const result = ref(null)

const base = computed(() => `/api/artists/${props.artistId}/posters`)

async function load () {
  try {
    list.value = await api.get(base.value)
  } catch {
    list.value = null
  }
  const keys = new Set((list.value?.posters ?? []).map(p => p.key))
  chosen.value = chosen.value.filter(k => keys.has(k))
}
onMounted(load)
watch(() => props.artistId, () => { chosen.value = []; load() })

function toggle (key) {
  chosen.value = chosen.value.includes(key)
    ? chosen.value.filter(k => k !== key)
    : [...chosen.value, key]
}

// Lowercased, spaces and punctuation dropped: "Wrenfield" and "wrenfield" are
// the same person, and the record's handle often lacks the display name's
// spacing.
function fold (s) {
  return String(s ?? '').toLowerCase().replace(/[^\p{L}\p{N}]/gu, '')
}
function isThisArtist (p) {
  return fold(p.name) === fold(props.artistName)
}

const chosenNames = computed(() => {
  const names = (list.value?.posters ?? [])
    .filter(p => chosen.value.includes(p.key)).map(p => p.name)
  return names.length > 3 ? `${names.slice(0, 3).join(', ')} and ${names.length - 3} more`
    : names.join(', ')
})

function message (e) {
  return e?.body?.error || e?.message || String(e)
}

async function openPreview () {
  preview.value = null
  result.value = null
  error.value = ''
  previewOpen.value = true
  loading.value = true
  try {
    preview.value = await api.get(`${base.value}/preview`, {
      params: { poster: chosen.value },
    })
  } catch (e) {
    error.value = message(e)
  } finally {
    loading.value = false
  }
}

async function onConfirm (token) {
  busy.value = true
  try {
    result.value = await api.post(`${base.value}/remove`, {
      body: { posters: chosen.value, confirm: token },
    })
    chosen.value = []
    await load()
    artistStore.load(props.artistSlug)
  } catch (e) {
    error.value = message(e)
  } finally {
    busy.value = false
  }
}
</script>

<style scoped>
.fc-posters { margin-bottom: 28px; }
.fc-h2 {
  font-family: 'Fraunces', Georgia, serif;
  font-size: 20px; font-weight: 500; margin-bottom: 8px;
}
.fc-posters__table { max-width: 520px; }
.fc-posters__row { cursor: pointer; }
.fc-posters__check { width: 40px; }
.fc-posters__n { font-variant-numeric: tabular-nums; }
.fc-posters__foot { gap: 10px; }
</style>
