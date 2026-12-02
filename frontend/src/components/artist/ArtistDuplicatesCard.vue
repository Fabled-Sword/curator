<template>
  <!-- Renders nothing when no pair is waiting — and shown above the
       Browse → Artists list. -->
  <v-card v-if="total" variant="tonal" class="mb-4 fc-dup">
    <v-card-text>
      <template v-for="group in groups" :key="group.key">
        <div v-if="group.rows.length" class="fc-dup__group">
          <div class="fc-dup__head">
            <v-icon icon="mdi-account-multiple-outline" size="small" class="me-2" />
            <strong>{{ group.label(group.rows.length) }}</strong>
          </div>
          <div v-for="p in group.rows" :key="`${p.a.id}-${p.b.id}`" class="fc-dup__row">
            <div class="fc-dup__body">
              <RouterLink :to="`/artist/${p.a.slug}`">{{ p.a.name }}</RouterLink>
              <span class="fc-dup__dim"> {{ p.a.pictures }} pictures</span>
              <span class="fc-dup__amp">&amp;</span>
              <RouterLink :to="`/artist/${p.b.slug}`">{{ p.b.name }}</RouterLink>
              <span class="fc-dup__dim"> {{ p.b.pictures }} pictures</span>
              <span v-if="p.shared_posts" class="fc-dup__dim"> · {{ p.shared_posts }} shared posts</span>
            </div>
            <v-btn size="small" variant="tonal" @click="startMerge(p)">Merge…</v-btn>
            <v-btn
              size="small" variant="text" :loading="dismissing === p"
              @click="dismiss(p)"
            >Different artists</v-btn>
          </div>
        </div>
      </template>
    </v-card-text>

    <ArtistMergeDialog
      v-model="mergeOpen" :a="mergePair?.a" :b="mergePair?.b"
      :default-keep-id="mergePair?.keep_id" @merged="onMerged"
    />
  </v-card>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { useApi } from '../../composables/useApi.js'
import { toast } from '../../utils/toast.js'
import ArtistMergeDialog from './ArtistMergeDialog.vue'

// Pairs of artists that may be one creator, to merge or keep apart. Shown on
// the Subscriptions screen only while there are any.
const emit = defineEmits(['merged'])
const api = useApi()

const certain = ref([])
const alike = ref([])
const dismissing = ref(null)
const mergeOpen = ref(false)
const mergePair = ref(null)

const total = computed(() => certain.value.length + alike.value.length)
const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`
const groups = computed(() => [
  { key: 'certain', rows: certain.value,
    label: n => `${plural(n, 'pair of artists holds', 'pairs of artists hold')} the same posts` },
  { key: 'alike', rows: alike.value,
    label: n => `${plural(n, 'pair of artists has', 'pairs of artists have')} alike names — the same creator?` }
])

async function load () {
  try {
    const body = await api.get('/api/artists/duplicates')
    certain.value = body.certain
    alike.value = body.alike
  } catch {
    certain.value = []
    alike.value = []
  }
}
onMounted(load)

function startMerge (p) {
  mergePair.value = p
  mergeOpen.value = true
}

async function dismiss (p) {
  dismissing.value = p
  try {
    await api.post('/api/artists/duplicates/dismiss', { body: { a: p.a.id, b: p.b.id } })
    certain.value = certain.value.filter(x => x !== p)
    alike.value = alike.value.filter(x => x !== p)
  } catch (e) {
    toast({ text: `Could not save: ${e.message}`, type: 'error' })
  } finally {
    dismissing.value = null
  }
}

// A merge removes one artist, which may sit in other pairs too: re-read.
function onMerged (out) {
  load()
  emit('merged', out)
}
</script>

<style scoped>
.fc-dup__group + .fc-dup__group { margin-top: 16px; }
.fc-dup__head { display: flex; align-items: center; margin: 8px 0 4px; }
.fc-dup__row {
  display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
  padding: 6px 0; border-top: 1px solid rgba(var(--v-theme-on-surface), 0.12);
}
.fc-dup__body { flex: 1; min-width: 0; overflow-wrap: anywhere; }
.fc-dup__amp { margin: 0 6px; }
/* Dim text is the theme token, never bare opacity. */
.fc-dup__dim { color: rgb(var(--v-theme-on-surface-variant)); font-size: 0.8125rem; }
</style>
