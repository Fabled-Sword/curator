<template>
  <!-- Browse → Collections: the account's collections and those shared with
       it, as cards in name order. The shared Browse search field narrows the
       cards by name. -->
  <v-container fluid class="pt-2 pb-6">
    <Teleport defer to="#fc-browse-tools">
      <v-btn color="accent" variant="flat" prepend-icon="mdi-plus" @click="creating = true">
        New collection
      </v-btn>
    </Teleport>

    <v-alert v-if="store.error" type="error" variant="tonal" class="my-4">
      Could not load collections: {{ store.error }}
      <template #append>
        <v-btn variant="text" size="small" @click="store.load()">Try again</v-btn>
      </template>
    </v-alert>

    <div v-else-if="store.loaded && !store.items.length" class="fc-colls__empty">
      <v-icon size="40">mdi-folder-heart-outline</v-icon>
      <p class="fc-colls__empty-title">No collections yet</p>
      <p>
        A collection groups pictures that have no artist or post, such as memes,
        reaction images or references. Make one with New collection, or select
        pictures in the gallery and add them to a collection from the bulk editor;
        the image viewer's Collections section adds one picture at a time. A folder
        put in the import folder under <code>collections/</code> becomes a collection
        of the same name. Your collections are yours until you share one.
      </p>
    </div>

    <v-alert v-else-if="store.loaded && !shown.length" type="info" variant="tonal" class="my-4">
      No collection matches “{{ term }}”.
    </v-alert>

    <div class="fc-colls__grid">
      <CollectionCard v-for="c in shown" :key="c.id" :collection="c" />
    </div>

    <div v-if="store.loading && !store.loaded" class="fc-colls__loading">
      <v-progress-circular indeterminate color="accent" size="28" />
    </div>

    <CollectionDialog v-model="creating" @saved="openCollection" />
  </v-container>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import CollectionCard from '../components/collections/CollectionCard.vue'
import CollectionDialog from '../components/collections/CollectionDialog.vue'
import { useCollectionsStore } from '../stores/collections.js'

const store = useCollectionsStore()
const route = useRoute()
const router = useRouter()
const creating = ref(false)

const term = computed(() => (typeof route.query.q === 'string' ? route.query.q.trim() : ''))
const shown = computed(() => {
  const needle = term.value.toLowerCase()
  return needle ? store.items.filter((c) => c.name.toLowerCase().includes(needle)) : store.items
})

// Counts and covers change as pictures are added elsewhere, so the list is
// fetched each time the tab opens.
onMounted(() => store.load())

function openCollection (c) {
  router.push({ name: 'gallery', query: { collection_id: String(c.id) } })
}
</script>

<style scoped>
.fc-colls__grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(200px, 1fr));
  gap: 12px;
}
.fc-colls__empty {
  max-width: 520px;
  margin: 48px auto;
  text-align: center;
  color: rgb(var(--v-theme-on-surface-variant));
}
.fc-colls__empty-title {
  margin: 8px 0 4px;
  font-weight: 600;
  color: rgb(var(--v-theme-on-surface));
}
.fc-colls__loading { display: flex; justify-content: center; padding: 32px; }
</style>
