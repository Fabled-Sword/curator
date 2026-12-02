<template>
  <div v-if="store.loading && !store.overview" class="fc-artist__loading">
    <v-progress-circular indeterminate color="accent" size="36" />
  </div>

  <v-container v-else-if="store.notFound" class="pt-2 pb-6">
    <v-alert type="warning" variant="tonal">Artist not found.</v-alert>
  </v-container>

  <v-container v-else-if="store.error && !store.overview" class="pt-2 pb-6">
    <v-alert type="error" variant="tonal" closable>{{ store.error }}</v-alert>
  </v-container>

  <template v-else-if="store.overview">
    <!-- The profile's banner, across the top of the page. -->
    <div v-if="profile.banner_url" class="fc-artist__banner">
      <img :src="profile.banner_url" alt="" />
    </div>
    <ArtistHeader
      v-model="tab"
      :name="store.overview.name"
      :image-count="store.imageCount"
      :last-added="store.lastAdded"
      :avatar-url="profile.avatar_url"
      :own-work="profile.own_work"
      @rename="onRename"
    />
    <v-container fluid class="pt-2 pb-4">
      <!-- "N new since last visit" banner. Visible only on the initial
           load that triggered the visit-mark; dismissable via close
           button or by switching tabs. Re-entry only re-shows if more
           content has arrived (overview returns 0 immediately after a
           previous visit). -->
      <v-alert
        v-if="unseenBanner"
        type="info" variant="tonal" density="compact"
        class="mb-3" closable
        @click:close="unseenBanner = false"
      >
        <span class="fc-artist__unseen-msg">
          <strong>{{ store.overview.unseen_count_at_visit }}</strong>
          new since last visit, marked New at the top of the gallery
        </span>
      </v-alert>
      <v-window v-model="tab">
        <v-window-item value="gallery">
          <ArtistAbout v-if="profile.bio_html || profile.links.length" :profile="profile" />
          <ArtistGalleryTab :slug="slug" />
        </v-window-item>
        <v-window-item v-if="auth.can('curate')" value="management">
          <ArtistManagementTab :overview="store.overview" />
        </v-window-item>
      </v-window>
    </v-container>
  </template>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'

import { useArtistStore } from '../stores/artist.js'
import { toast } from '../utils/toast.js'
import ArtistAbout from '../components/artist/ArtistAbout.vue'
import ArtistHeader from '../components/artist/ArtistHeader.vue'
import ArtistGalleryTab from '../components/artist/ArtistGalleryTab.vue'
import ArtistManagementTab from '../components/artist/ArtistManagementTab.vue'
import { useTabQuery } from '../composables/useTabQuery.js'
import { useAuthStore } from '../stores/auth.js'

const VALID_TABS = ['gallery', 'management']

const auth = useAuthStore()
const route = useRoute()
const store = useArtistStore()

const slug = computed(() => route.params.slug)
// The artist's profile (backend services/artist_profile.py); empty until loaded.
const profile = computed(() => store.overview?.profile || { links: [] })
const { tab, resolve } = useTabQuery(VALID_TABS, () => 'gallery')

// Rename the artist's display name. Slug/route unchanged, so no
// navigation — the header just reflects the new name; also refresh the tab title.
async function onRename (name) {
  try {
    await store.rename(name)
    document.title = `${store.overview.name} — Fabled Curator`
  } catch (e) {
    toast({ text: `Rename failed: ${e.message}`, type: 'error' })
  }
}

// One-shot banner — reset on each new artist-slug load so it re-appears
// when navigating between artists that each have unseen content.
const unseenBanner = ref(false)

watch(slug, async (s) => {
  if (!s) return
  await store.load(s)
  document.title = store.overview
    ? `${store.overview.name} — Fabled Curator`
    : 'Fabled Curator'
  tab.value = resolve()
  unseenBanner.value = (store.overview?.unseen_count_at_visit || 0) > 0
}, { immediate: true })
</script>

<style scoped>
.fc-artist__banner {
  width: 100%;
  aspect-ratio: 5 / 1;
  max-height: 280px;
  min-height: 96px;
  overflow: hidden;
  background: rgb(var(--v-theme-surface-light));
}
.fc-artist__banner img { display: block; width: 100%; height: 100%; object-fit: cover; }
.fc-artist__loading {
  display: flex; justify-content: center; padding: 64px 0;
}
.fc-artist__unseen-msg {
  font-size: 14px;
}
</style>
