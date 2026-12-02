<template>
  <v-container fluid class="pt-2 pb-6">

    <!-- The search is BrowseView's (route.query.q); the platform filter joins
         it in the Browse bar. -->
    <Teleport defer to="#fc-browse-tools">
      <v-select
        v-model="platformModel"
        :items="platformItems"
        density="compact" variant="outlined" hide-details
        placeholder="Platform" aria-label="Platform" clearable
        prepend-inner-icon="mdi-web" class="fc-artists__platform"
      />
      <v-btn
        v-if="auth.can('curate')" variant="tonal" prepend-icon="mdi-eye-outline"
        @click="releasing = true"
      >Release…</v-btn>
    </Teleport>
    <ArtistBulkReleaseDialog
      v-if="releasing" v-model="releasing" @released="store.setQuery(searchTerm || '')"
    />

    <!-- Two artists that may be one creator: merge or keep apart. -->
    <ArtistDuplicatesCard v-if="auth.can('curate')" @merged="store.setQuery(searchTerm || '')" />

    <v-alert v-if="store.error" type="error" variant="tonal" closable class="my-4">
      Failed to load: {{ store.error }}
    </v-alert>
    <v-alert v-else-if="store.isEmpty" type="info" variant="tonal" class="my-4">
      No artists match.
    </v-alert>

    <div class="fc-artists__grid">
      <ArtistCard v-for="c in store.cards" :key="c.id" :card="c" />
    </div>

    <div v-if="store.loading" class="fc-artists__sentinel">
      <v-progress-circular indeterminate color="accent" size="28" />
    </div>
    <div v-else-if="store.hasMore" ref="sentinelEl" class="fc-artists__sentinel" />
  </v-container>
</template>

<script setup>
import { computed, ref, watch, onMounted } from 'vue'
import { useRoute } from 'vue-router'
import { useArtistDirectoryStore } from '../stores/artistDirectory.js'
import { usePlatformsStore } from '../stores/platforms.js'
import { useInfiniteScroll } from '../composables/useInfiniteScroll.js'
import ArtistCard from '../components/discovery/ArtistCard.vue'
import ArtistBulkReleaseDialog from '../components/artist/ArtistBulkReleaseDialog.vue'
import ArtistDuplicatesCard from '../components/artist/ArtistDuplicatesCard.vue'
import { useAuthStore } from '../stores/auth.js'

const auth = useAuthStore()
const releasing = ref(false)
const route = useRoute()
const store = useArtistDirectoryStore()
const platformsStore = usePlatformsStore()

const platformModel = ref(null)
const sentinelEl = ref(null)

const platformItems = ref([])

// Search term comes from BrowseView's shared sticky bar via route.query.q.
const searchTerm = computed(() => (typeof route.query.q === 'string' ? route.query.q : ''))
watch(searchTerm, (v) => store.setQuery(v || ''))
watch(platformModel, (v) => store.setPlatform(v || null))

useInfiniteScroll(sentinelEl, () => {
  if (store.hasMore && !store.loading) store.loadMore()
})

onMounted(async () => {
  await platformsStore.loadAll()
  // `list` — the store has no `platforms` property (test/storeUsage.spec.js).
  platformItems.value = platformsStore.list.map(p => ({
    title: p.name || p.key, value: p.key,
  }))
  // Apply any deep-linked q (and load). setQuery resets + fetches.
  store.setQuery(searchTerm.value || '')
})
</script>

<style scoped>
.fc-artists__platform { width: 190px; flex: 0 0 190px; }
.fc-artists__grid {
  display: grid;
  /* min(360px, 100%) so a card never exceeds the viewport (phones collapse to
     one column). 360 keeps a LONE column under ~732px wide, so the 3/1 preview
     strip stays ≲244px tall and always fills the card width (no dead space),
     while giving 2+ columns on a normal desktop. */
  grid-template-columns: repeat(auto-fill, minmax(min(360px, 100%), 1fr));
  gap: 12px;
}
.fc-artists__sentinel {
  display: flex; justify-content: center; padding: 32px 0; min-height: 60px;
}
</style>
