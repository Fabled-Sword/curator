<template>
  <div class="fc-browse">
    <!-- Sticky browse chrome: the tab strip + a per-tab search bar, both pinned
         directly under the 64px TopNav (AppShell). Tabs and search live in
         ONE sticky block so the axis switcher and the search stay reachable
         no matter how far you scroll.
         Background uses the theme surface token so content scrolls cleanly
         under it (matches SettingsView's sticky tabs). -->
    <div class="fc-browse__head fc-chrome-continues">
      <v-container fluid class="py-0">
        <!-- One bar: the tabs on the left; on the right the active tab's own
             controls, then the search, all at the compact control height.
             A tab puts its controls here with
             <Teleport defer to="#fc-browse-tools">. On a narrow screen the
             right group wraps under the tabs and takes the full width. -->
        <div class="fc-browse__bar">
          <v-tabs
            v-model="tab" density="compact" color="accent"
            class="fc-browse__tabs"
          >
            <v-tab value="artists">Artists</v-tab>
            <v-tab value="tags">Tags</v-tab>
            <v-tab value="collections">Collections</v-tab>
            <v-tab v-if="auth.can('curate')" value="characters">Unnamed characters</v-tab>
          </v-tabs>

          <div class="fc-browse__right">
            <div id="fc-browse-tools" class="fc-browse__tools" />
            <v-text-field
              v-if="searchPlaceholder"
              v-model="searchInput"
              density="compact" variant="outlined" hide-details clearable
              prepend-inner-icon="mdi-magnify"
              :placeholder="searchPlaceholder"
              :aria-label="searchPlaceholder"
              class="fc-browse__search-field"
            />
          </div>
        </div>
      </v-container>
    </div>

    <!-- Each tab's view is self-contained (its own container + state). Only the
         active one is mounted; switching tabs swaps it. Both tabs read the
         shared `q` search term from route.query. -->
    <component :is="activeComponent" :key="tab" />
  </div>
</template>

<script setup>
import { computed, nextTick, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import ArtistsView from './ArtistsView.vue'
import TagsView from './TagsView.vue'
import UnnamedCharactersView from './UnnamedCharactersView.vue'
import CollectionsView from './CollectionsView.vue'
import { useAuthStore } from '../stores/auth.js'

const TABS = {
  artists: ArtistsView, tags: TagsView, collections: CollectionsView,
  characters: UnnamedCharactersView,
}
// A tab with no placeholder has no search field.
const PLACEHOLDERS = {
  artists: 'Search artists',
  tags: 'Search tags',
  collections: 'Search collections',
}

const route = useRoute()
const auth = useAuthStore()
const router = useRouter()

const tab = computed({
  get() {
    const t = route.query.tab
    if (t === 'characters' && !auth.can('curate')) return 'artists'
    return typeof t === 'string' && t in TABS ? t : 'artists'
  },
  set(value) {
    // Switching tabs starts a clean tab: the search term belongs only to the
    // tab it was typed in.
    router.replace({ name: 'browse', query: { tab: value } })
  },
})

const activeComponent = computed(() => TABS[tab.value])
const searchPlaceholder = computed(() => PLACEHOLDERS[tab.value])

// --- search term <-> route.query.q (debounced; deep-linkable) ---------------
// One sticky field drives both tabs. The term lives in the URL (q=) so it's
// shareable and survives reload; each tab view watches route.query.q and
// re-queries the server (so the search surfaces content not yet scrolled into
// view, not just a client-side filter of loaded rows).
const searchInput = ref(typeof route.query.q === 'string' ? route.query.q : '')
let debounceTimer = null
let syncingFromRoute = false

watch(searchInput, (v) => {
  if (syncingFromRoute) return
  if (debounceTimer) clearTimeout(debounceTimer)
  debounceTimer = setTimeout(() => {
    const next = (v || '').trim()
    const query = { ...route.query }
    if (next) query.q = next
    else delete query.q
    router.replace({ name: 'browse', query })
  }, 300)
})

// Keep the field in sync when q changes from elsewhere (tab switch clears it,
// browser back/forward, a deep link). Guarded so it doesn't re-trigger a route
// write.
watch(() => route.query.q, (q) => {
  const val = typeof q === 'string' ? q : ''
  if (val === searchInput.value) return
  syncingFromRoute = true
  searchInput.value = val
  nextTick(() => { syncingFromRoute = false })
})

</script>

<style scoped>
.fc-browse__head {
  position: sticky;
  top: var(--fc-nav-h, 64px); /* pins at the nav's real measured bottom */
  z-index: 4;
  /* Background is the shared .fc-chrome-continues fade — it continues the nav's
     gradient instead of a solid surface band. */
}
.fc-browse__bar {
  display: flex;
  align-items: center;
  gap: 8px 24px;
  flex-wrap: wrap;
  padding: 8px 0;
}
.fc-browse__tabs {
  flex: 0 0 auto;
  width: auto;
}
.fc-browse__right {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-left: auto;
  min-width: 0;
}
.fc-browse__tools {
  display: flex;
  align-items: center;
  gap: 12px;
}
.fc-browse__tools:empty { display: none; }
.fc-browse__search-field {
  flex: 0 1 300px;
  width: 300px;
}
@media (max-width: 760px) {
  .fc-browse__right { width: 100%; margin-left: 0; flex-wrap: wrap; }
  .fc-browse__search-field { flex: 1 1 200px; width: auto; }
}
</style>
