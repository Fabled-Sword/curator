<template>
  <section v-if="items.length" class="fc-morelike" aria-label="More like this post">
    <div class="fc-morelike__head">
      <h2 class="fc-morelike__title">More like this</h2>
      <RouterLink
        class="fc-morelike__all"
        :to="{ name: 'gallery', query: { similar_to: anchorId } }"
      >See all similar</RouterLink>
    </div>
    <ol class="fc-morelike__strip">
      <li v-for="img in items" :key="img.id">
        <button
          type="button" class="fc-morelike__item"
          :aria-label="`Open image ${img.id}`" @click="open(img.id)"
        >
          <img :src="img.thumbnail_url" alt="" loading="lazy" />
          <span v-if="img.artist" class="fc-morelike__artist">{{ img.artist.name }}</span>
        </button>
      </li>
    </ol>
  </section>
</template>

<script setup>
import { ref, watch } from 'vue'
import { useApi } from '../../composables/useApi.js'
import { useModalStore } from '../../stores/modal.js'

// Pictures that look like the post's first picture, from the rest of the
// library: a way onward from a post to work like it. Leaves out the post's
// own pictures; renders nothing while loading, on an error, or when the
// picture has no embedding.
const props = defineProps({
  anchorId: { type: Number, default: null },
  excludeIds: { type: Array, default: () => [] }
})

const api = useApi()
const modal = useModalStore()
const items = ref([])
let asked = 0

watch(() => props.anchorId, async (id) => {
  items.value = []
  if (id == null) return
  const mine = ++asked
  try {
    const body = await api.get('/api/gallery/similar', {
      params: { similar_to: id, limit: 24, exclude_ids: props.excludeIds.join(',') }
    })
    if (mine !== asked) return
    const own = new Set(props.excludeIds)
    items.value = (body.images || []).filter(i => !own.has(i.id)).slice(0, 18)
  } catch {
    if (mine === asked) items.value = []
  }
}, { immediate: true })

function open(id) {
  modal.open(id, { playlistIds: items.value.map(i => i.id) })
}
</script>

<style scoped>
.fc-morelike { margin-top: 28px; }
.fc-morelike__head {
  display: flex; align-items: baseline; gap: 12px; margin-bottom: 10px;
  padding-bottom: 6px; border-bottom: 1px solid rgb(var(--v-theme-surface-light));
}
.fc-morelike__title {
  font-family: 'Fraunces', Georgia, serif; font-size: 20px; font-weight: 500; margin: 0;
  color: rgb(var(--v-theme-on-surface));
}
.fc-morelike__all { font-size: 13px; color: rgb(var(--v-theme-accent)); }
.fc-morelike__strip {
  list-style: none; margin: 0; padding: 0 0 6px;
  display: flex; gap: 8px; overflow-x: auto;
}
.fc-morelike__item {
  position: relative; display: block; width: 150px; height: 200px;
  padding: 0; border: 0; border-radius: 6px; overflow: hidden; cursor: pointer;
  background: rgb(var(--v-theme-surface-light));
}
.fc-morelike__item:focus-visible { outline: 2px solid rgb(var(--v-theme-accent)); outline-offset: 2px; }
.fc-morelike__item img { width: 100%; height: 100%; object-fit: cover; display: block; }
.fc-morelike__artist {
  position: absolute; left: 0; right: 0; bottom: 0; padding: 12px 6px 4px;
  font-size: 11px; text-align: left; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  background: linear-gradient(to top, rgba(var(--v-theme-background), 0.8), rgba(var(--v-theme-background), 0));
  color: rgb(var(--v-theme-on-surface));
}
</style>
