<template>
  <!-- One collection in Browse → Collections: its cover (the picture added
       last), name, count and description. Opens the gallery filtered to it. -->
  <v-card
    class="fc-collcard" :to="{ name: 'gallery', query: { collection_id: String(collection.id) } }"
    :aria-label="`Open the collection ${collection.name}, ${countLine}`"
  >
    <div class="fc-collcard__cover">
      <img v-if="collection.cover" :src="collection.cover.thumbnail_url" alt="" loading="lazy" />
      <div v-else class="fc-collcard__empty">
        <v-icon size="32">mdi-folder-heart-outline</v-icon>
        <span>Empty</span>
      </div>
    </div>
    <v-card-text class="fc-collcard__body">
      <div class="fc-collcard__name">{{ collection.name }}</div>
      <div class="fc-collcard__count">{{ countLine }}</div>
      <div v-if="sharedLine" class="fc-collcard__shared">
        <v-icon size="x-small">{{ collection.access === 'owner' ? 'mdi-account-multiple-outline' : 'mdi-account-outline' }}</v-icon>
        {{ sharedLine }}
      </div>
      <div v-if="collection.description" class="fc-collcard__desc">{{ collection.description }}</div>
    </v-card-text>
  </v-card>
</template>

<script setup>
import { computed } from 'vue'

import { sharingLine } from '../../utils/releases.js'

const props = defineProps({ collection: { type: Object, required: true } })
const sharedLine = computed(() => sharingLine(props.collection))
const countLine = computed(() => {
  const n = props.collection.count
  return `${n.toLocaleString()} picture${n === 1 ? '' : 's'}`
})
</script>

<style scoped>
.fc-collcard { display: flex; flex-direction: column; }
.fc-collcard__cover {
  aspect-ratio: 4 / 3;
  overflow: hidden;
  background: rgb(var(--v-theme-surface-light));
}
.fc-collcard__cover img {
  display: block; width: 100%; height: 100%;
  object-fit: cover;
}
.fc-collcard__empty {
  height: 100%;
  display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 4px;
  color: rgb(var(--v-theme-on-surface-variant));
  font-size: 0.8rem;
}
.fc-collcard__body { padding: 10px 12px 12px; }
.fc-collcard__name { font-weight: 600; overflow-wrap: anywhere; }
.fc-collcard__count {
  font-size: 0.8rem;
  color: rgb(var(--v-theme-on-surface-variant));
  font-variant-numeric: tabular-nums;
}
.fc-collcard__shared {
  font-size: 0.8rem;
  color: rgb(var(--v-theme-on-surface-variant));
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.fc-collcard__desc {
  margin-top: 4px;
  font-size: 0.8rem;
  color: rgb(var(--v-theme-on-surface-variant));
  display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden;
}
</style>
