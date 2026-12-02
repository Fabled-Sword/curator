<template>
  <!-- One post in a reader's feed (Home): its cover beside the title, who
       wrote it and when it was released, the opening of its text, and a few
       more of its pictures. The whole card opens the post. -->
  <v-card class="fc-feedcard" :to="to" :aria-label="`Read the post ${post.title}`">
    <div class="fc-feedcard__cover">
      <img v-if="post.cover" :src="post.cover.thumbnail_url" alt="" loading="lazy" />
      <v-icon v-else size="32">mdi-post-outline</v-icon>
    </div>
    <div class="fc-feedcard__body">
      <div class="fc-feedcard__title">{{ post.title }}</div>
      <div class="fc-feedcard__meta">{{ meta }}</div>
      <p v-if="post.excerpt" class="fc-feedcard__excerpt">{{ post.excerpt }}</p>
      <div v-if="more.length" class="fc-feedcard__strip">
        <img
          v-for="img in more" :key="img.id" :src="img.thumbnail_url" alt="" loading="lazy"
          class="fc-feedcard__pic"
        />
        <span v-if="extra > 0" class="fc-feedcard__extra">+{{ extra.toLocaleString() }}</span>
      </div>
    </div>
  </v-card>
</template>

<script setup>
import { computed } from 'vue'

import { postStatusLine } from '../../stores/releasePosts.js'
import { formatLocalDate } from '../../utils/date.js'

const props = defineProps({
  post: { type: Object, required: true },
  to: { type: [Object, String], required: true },
})

// The pictures after the cover that the list carries (at most three).
const more = computed(() => {
  const coverId = props.post.cover?.id
  return (props.post.images || []).filter((p) => p.id !== coverId).slice(0, 3)
})
const extra = computed(() => props.post.image_count - more.value.length - (props.post.cover ? 1 : 0))
const meta = computed(() => {
  const n = props.post.image_count
  const parts = [postStatusLine(props.post, formatLocalDate)]
  if (props.post.author?.username) parts.unshift(props.post.author.username)
  parts.push(`${n.toLocaleString()} picture${n === 1 ? '' : 's'}`)
  return parts.join(' · ')
})
</script>

<style scoped>
.fc-feedcard { display: flex; gap: 16px; padding: 12px; align-items: stretch; }
.fc-feedcard__cover {
  flex: 0 0 auto;
  width: 220px; height: 220px;
  border-radius: 6px;
  overflow: hidden;
  display: flex; align-items: center; justify-content: center;
  background: rgb(var(--v-theme-surface-light));
  color: rgb(var(--v-theme-on-surface-variant));
}
.fc-feedcard__cover img { display: block; width: 100%; height: 100%; object-fit: cover; }
.fc-feedcard__body { min-width: 0; display: flex; flex-direction: column; gap: 4px; }
.fc-feedcard__title { font-size: 1.15rem; font-weight: 600; overflow-wrap: anywhere; }
.fc-feedcard__meta { font-size: 0.8rem; color: rgb(var(--v-theme-on-surface-variant)); }
.fc-feedcard__excerpt {
  margin: 4px 0 0;
  line-height: 1.5;
  overflow-wrap: anywhere;
  display: -webkit-box;
  -webkit-line-clamp: 4;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
.fc-feedcard__strip { display: flex; align-items: center; gap: 6px; margin-top: auto; padding-top: 8px; }
.fc-feedcard__pic {
  width: 56px; height: 56px;
  object-fit: cover;
  border-radius: 4px;
  background: rgb(var(--v-theme-surface-light));
}
.fc-feedcard__extra { font-size: 0.85rem; color: rgb(var(--v-theme-on-surface-variant)); padding-left: 4px; }
@media (max-width: 600px) {
  .fc-feedcard { flex-direction: column; }
  .fc-feedcard__cover { width: 100%; height: auto; aspect-ratio: 4 / 3; }
}
</style>
