<template>
  <!-- One post in the Posts list: its cover and first pictures, title, who
       wrote it and when it was released. Editors also see its status and who
       it is released to. -->
  <v-card class="fc-postcard" :to="to" :aria-label="`Open the post ${post.title}`">
    <div class="fc-postcard__pics">
      <img
        v-for="img in strip" :key="img.id" :src="img.thumbnail_url" alt="" loading="lazy"
        class="fc-postcard__pic"
      />
      <div v-if="!strip.length" class="fc-postcard__nopics">
        <v-icon size="28">mdi-image-off-outline</v-icon>
        <span>No pictures yet</span>
      </div>
    </div>
    <div class="fc-postcard__body">
      <div class="fc-postcard__title">{{ post.title }}</div>
      <div class="fc-postcard__meta">
        <v-chip v-if="curates" size="x-small" :color="statusColor" variant="tonal" class="mr-1">
          {{ statusLine }}
        </v-chip>
        <span v-else>{{ statusLine }}</span>
        <span> · {{ countLine }}</span>
        <span v-if="post.author?.username"> · {{ post.author.username }}</span>
      </div>
      <div v-if="curates && audience" class="fc-postcard__audience">
        <v-icon size="x-small">mdi-account-multiple-outline</v-icon> {{ audience }}
      </div>
    </div>
  </v-card>
</template>

<script setup>
import { computed } from 'vue'

import { postStatusLine } from '../../stores/releasePosts.js'
import { formatLocalDate } from '../../utils/date.js'
import { releaseLine } from '../../utils/releases.js'

const props = defineProps({
  post: { type: Object, required: true },
  curates: { type: Boolean, default: false },
  to: { type: [Object, String], required: true },
})

// The cover first, then the rest of the first pictures, at most four.
const strip = computed(() => {
  const pics = props.post.images || []
  const cover = props.post.cover
  return cover ? [cover, ...pics.filter((p) => p.id !== cover.id)].slice(0, 4) : pics.slice(0, 4)
})
const statusLine = computed(() => postStatusLine(props.post, formatLocalDate))
const statusColor = computed(() => ({ draft: undefined, scheduled: 'info', released: 'success' }[
  props.post.status]))
const countLine = computed(() => {
  const n = props.post.image_count
  return `${n.toLocaleString()} picture${n === 1 ? '' : 's'}`
})
const audience = computed(() => releaseLine(props.post.releases))
</script>

<style scoped>
.fc-postcard { display: flex; gap: 12px; padding: 10px; align-items: stretch; }
.fc-postcard__pics {
  flex: 0 0 auto;
  display: grid;
  grid-template-columns: repeat(4, 72px);
  gap: 4px;
}
.fc-postcard__pic {
  width: 72px; height: 72px;
  object-fit: cover;
  border-radius: 4px;
  background: rgb(var(--v-theme-surface-light));
}
.fc-postcard__nopics {
  grid-column: 1 / -1;
  height: 72px;
  display: flex; align-items: center; justify-content: center; gap: 6px;
  border-radius: 4px;
  background: rgb(var(--v-theme-surface-light));
  color: rgb(var(--v-theme-on-surface-variant));
  font-size: 0.8rem;
}
.fc-postcard__body { min-width: 0; display: flex; flex-direction: column; justify-content: center; }
.fc-postcard__title { font-weight: 600; overflow-wrap: anywhere; }
.fc-postcard__meta, .fc-postcard__audience {
  font-size: 0.8rem;
  color: rgb(var(--v-theme-on-surface-variant));
}
.fc-postcard__audience { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
@media (max-width: 600px) {
  .fc-postcard { flex-direction: column; }
  .fc-postcard__pics { grid-template-columns: repeat(4, 1fr); }
  .fc-postcard__pic { width: 100%; height: auto; aspect-ratio: 1; }
}
</style>
