<template>
  <!-- The image viewer's Collections section: which of the account's
       collections (and those shared with it) this picture is in (each chip
       opens that collection; ✕ takes the picture out of one it may change),
       and a picker to put it in another one or a new one. -->
  <section class="fc-viewcoll" aria-label="Collections this picture is in">
    <h3 class="fc-viewcoll__title">Collections</h3>
    <div class="fc-viewcoll__chips">
      <v-chip
        v-for="c in inCollections" :key="c.id"
        size="small" variant="tonal" color="accent" :closable="c.access !== 'view'"
        prepend-icon="mdi-folder-heart-outline"
        :title="`Open ${c.name}`"
        @click="openCollection(c)"
        @click:close="takeOut(c)"
      >{{ c.name }}</v-chip>
      <span v-if="loaded && !inCollections.length" class="text-caption">In no collection.</span>
    </div>
    <CollectionPicker class="mt-2" :exclude-ids="ids" @pick="putIn" />
  </section>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { useRouter } from 'vue-router'

import { useApi } from '../../composables/useApi.js'
import { useCollectionsStore } from '../../stores/collections.js'
import { useGalleryStore } from '../../stores/gallery.js'
import { useModalStore } from '../../stores/modal.js'
import { toast } from '../../utils/toast.js'
import CollectionPicker from './CollectionPicker.vue'

const api = useApi()
const router = useRouter()
const modal = useModalStore()
const store = useCollectionsStore()
const gallery = useGalleryStore()

const ids = ref([])
const loaded = ref(false)

const inCollections = computed(() => ids.value.map((id) => store.byId[id]).filter(Boolean))

watch(() => modal.currentImageId, async (imageId) => {
  ids.value = []
  loaded.value = false
  if (imageId == null) return
  try {
    const [res] = await Promise.all([
      api.get(`/api/collections/of-image/${imageId}`),
      store.ensureLoaded(),
    ])
    if (modal.currentImageId === imageId) {
      ids.value = res.collection_ids
      loaded.value = true
    }
  } catch { /* the section stays empty; the picker still works */ }
}, { immediate: true })

async function putIn (c) {
  if (!c) return
  const imageId = modal.currentImageId
  try {
    await store.addImages(c.id, [imageId])
    if (modal.currentImageId === imageId && !ids.value.includes(c.id)) ids.value = [...ids.value, c.id]
    toast({ text: `Added to ${c.name}`, type: 'success' })
  } catch (e) {
    toast({ text: `Could not add to ${c.name}: ${e.message}`, type: 'error' })
  }
}

async function takeOut (c) {
  const imageId = modal.currentImageId
  try {
    await store.removeImages(c.id, [imageId])
    ids.value = ids.value.filter((id) => id !== c.id)
    toast({ text: `Taken out of ${c.name}`, type: 'success' })
    // The gallery behind the viewer is showing this collection: drop the tile.
    if (gallery.filter.collection_id === c.id) {
      gallery.images = gallery.images.filter((i) => i.id !== imageId)
    }
  } catch (e) {
    toast({ text: `Could not take it out of ${c.name}: ${e.message}`, type: 'error' })
  }
}

function openCollection (c) {
  modal.close()
  router.push({ name: 'gallery', query: { collection_id: String(c.id) } })
}
</script>

<style scoped>
.fc-viewcoll { padding: 0 16px 16px; }
.fc-viewcoll__title {
  font-family: 'Fraunces', Georgia, serif;
  font-size: 18px;
  font-weight: 500;
  color: rgb(var(--v-theme-on-surface));
  margin-bottom: 12px;
}
.fc-viewcoll__chips { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
</style>
