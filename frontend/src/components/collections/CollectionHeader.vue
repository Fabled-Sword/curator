<template>
  <!-- Shown above the gallery while it is filtered to one collection: the
       collection's name, picture count, whose it is or who it is shared with,
       and description; a way back to all collections; Share for its owner,
       or Links for an editor or admin the owner let change it; and Edit (rename or describe it, and delete it for its owner). -->
  <div v-if="cid" class="fc-collhead">
    <v-icon class="fc-collhead__icon">mdi-folder-heart-outline</v-icon>
    <div class="fc-collhead__text">
      <div class="fc-collhead__line">
        <span class="fc-collhead__name">{{ c?.name || `Collection #${cid}` }}</span>
        <span v-if="c" class="fc-collhead__count">
          {{ c.count.toLocaleString() }} picture{{ c.count === 1 ? '' : 's' }}
        </span>
      </div>
      <div v-if="sharedLine" class="fc-collhead__desc">
        <v-icon size="x-small">{{ c.access === 'owner' ? 'mdi-account-multiple-outline' : 'mdi-account-outline' }}</v-icon>
        {{ sharedLine }}
      </div>
      <div v-if="c?.description" class="fc-collhead__desc">{{ c.description }}</div>
    </div>
    <v-spacer />
    <v-btn
      size="small" variant="text" prepend-icon="mdi-arrow-left"
      :to="{ name: 'browse', query: { tab: 'collections' } }"
    >All collections</v-btn>
    <v-btn
      v-if="c?.access === 'owner'" size="small" variant="tonal" prepend-icon="mdi-share-variant-outline"
      @click="sharing = true"
    >Share</v-btn>
    <v-btn
      v-else-if="c?.access === 'edit' && curates" size="small" variant="tonal" prepend-icon="mdi-link-variant"
      @click="sharing = true"
    >Links</v-btn>
    <v-btn
      v-if="c && c.access !== 'view'" size="small" variant="tonal" prepend-icon="mdi-pencil"
      @click="editing = true"
    >Edit</v-btn>
    <CollectionDialog
      v-if="c" v-model="editing" :collection="c"
      @saved="gallery.noteCollection" @deleted="onDeleted"
    />
    <CollectionShareDialog v-if="c" v-model="sharing" :collection="c" @saved="gallery.noteCollection" />
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'

import { useAuthStore } from '../../stores/auth.js'
import { useGalleryStore } from '../../stores/gallery.js'
import { sharingLine } from '../../utils/releases.js'
import CollectionDialog from './CollectionDialog.vue'
import CollectionShareDialog from './CollectionShareDialog.vue'

const gallery = useGalleryStore()
const router = useRouter()
// Links to it need an editor or admin account, whoever owns the collection.
const auth = useAuthStore()
const curates = computed(() => auth.can('curate'))
const editing = ref(false)
const sharing = ref(false)

const cid = computed(() => gallery.filter.collection_id)
// The store fetches the collection when the filter names one; until it
// arrives (or if it no longer exists) the header shows the id alone.
const c = computed(() => (gallery.collection?.id === cid.value ? gallery.collection : null))
const sharedLine = computed(() => (c.value ? sharingLine(c.value) : ''))

function onDeleted () {
  gallery.noteCollection(null)
  router.push({ name: 'browse', query: { tab: 'collections' } })
}
</script>

<style scoped>
.fc-collhead {
  display: flex; align-items: center; flex-wrap: wrap; gap: 8px 12px;
  padding: 8px 4px 12px;
}
.fc-collhead__icon { color: rgb(var(--v-theme-accent)); }
.fc-collhead__text { min-width: 0; }
.fc-collhead__line { display: flex; align-items: baseline; gap: 10px; flex-wrap: wrap; }
.fc-collhead__name { font-size: 1.15rem; font-weight: 600; overflow-wrap: anywhere; }
.fc-collhead__count {
  font-size: 0.85rem;
  color: rgb(var(--v-theme-on-surface-variant));
  font-variant-numeric: tabular-nums;
}
.fc-collhead__desc {
  font-size: 0.85rem;
  color: rgb(var(--v-theme-on-surface-variant));
  max-width: 72ch;
}
</style>
