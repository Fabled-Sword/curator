<template>
  <!-- A post as its readers see it: title, who wrote it and when it was
       released, its words, then its pictures. A picture opens in the image
       viewer, which steps through the post's pictures in order. Editors get
       an Edit button. -->
  <v-container class="fc-post pt-2 pb-8">
    <div v-if="loading" class="fc-post__loading">
      <v-progress-circular indeterminate color="accent" size="28" />
    </div>
    <v-alert v-else-if="error" type="warning" variant="tonal" class="my-6">
      {{ error }}
      <template #append>
        <v-btn variant="text" size="small" :to="{ name: 'posts' }">All posts</v-btn>
      </template>
    </v-alert>
    <article v-else-if="post">
      <header class="fc-post__head">
        <h1 class="fc-post__title">{{ post.title }}</h1>
        <div class="fc-post__meta">
          <span v-if="post.author?.username">{{ post.author.username }} · </span>
          <span>{{ statusLine }}</span>
          <span> · {{ post.image_count }} picture{{ post.image_count === 1 ? '' : 's' }}</span>
        </div>
        <v-btn
          v-if="auth.can('curate')" variant="tonal" rounded="pill" prepend-icon="mdi-pencil"
          class="fc-post__edit" :to="{ name: 'post-edit', params: { id: post.id } }"
        >Edit</v-btn>
      </header>
      <!-- body_html is rendered on the server from plain text: it is escaped
           first and carries only <p>, <br>, <strong>, <em> and http(s) links. -->
      <div v-if="post.body_html" class="fc-post__body" v-html="post.body_html" />
      <div class="fc-post__grid">
        <button
          v-for="img in post.images" :key="img.id" type="button" class="fc-post__pic"
          :aria-label="`Open picture ${post.images.indexOf(img) + 1} of ${post.images.length}`"
          @click="openPicture(img.id)"
        >
          <img :src="img.thumbnail_url" alt="" loading="lazy" />
        </button>
      </div>
      <p v-if="!post.images.length" class="fc-post__nopics">This post has no pictures you can see.</p>
    </article>
  </v-container>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'

import { useAuthStore } from '../stores/auth.js'
import { useModalStore } from '../stores/modal.js'
import { postStatusLine, useReleasePostsStore } from '../stores/releasePosts.js'
import { formatLocalDate } from '../utils/date.js'

const route = useRoute()
const auth = useAuthStore()
const modal = useModalStore()
const store = useReleasePostsStore()
const post = ref(null)
const loading = ref(false)
const error = ref('')

const statusLine = computed(() => postStatusLine(post.value, formatLocalDate))

watch(() => route.params.id, async (id) => {
  if (!id) return
  loading.value = true
  error.value = ''
  try {
    post.value = await store.get(id)
    document.title = `${post.value.title} — Curator`
  } catch (e) {
    post.value = null
    error.value = e.status === 404 ? 'This post isn’t here, or isn’t released to you.' : e.message
  } finally {
    loading.value = false
  }
}, { immediate: true })

function openPicture (id) {
  modal.open(id, { playlistIds: post.value.images.map((i) => i.id) })
}
</script>

<style scoped>
.fc-post { max-width: 880px; }
.fc-post__loading { display: flex; justify-content: center; padding: 48px; }
.fc-post__head { position: relative; margin: 8px 0 16px; padding-right: 96px; }
.fc-post__title { margin: 0; font-size: 1.6rem; font-weight: 600; overflow-wrap: anywhere; }
.fc-post__meta { font-size: 0.85rem; color: rgb(var(--v-theme-on-surface-variant)); }
.fc-post__edit { position: absolute; top: 0; right: 0; }
.fc-post__body { margin-bottom: 20px; line-height: 1.6; overflow-wrap: anywhere; }
.fc-post__body :deep(p) { margin: 0 0 12px; }
.fc-post__body :deep(a) { color: rgb(var(--v-theme-accent)); }
.fc-post__grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(180px, 1fr));
  gap: 8px;
}
.fc-post__pic {
  padding: 0; border: 0; border-radius: 6px; overflow: hidden;
  aspect-ratio: 1;
  background: rgb(var(--v-theme-surface-light));
  cursor: zoom-in;
}
.fc-post__pic:focus-visible { outline: 2px solid rgb(var(--v-theme-accent)); outline-offset: 2px; }
.fc-post__pic img { display: block; width: 100%; height: 100%; object-fit: cover; }
.fc-post__nopics { color: rgb(var(--v-theme-on-surface-variant)); }
@media (max-width: 600px) {
  .fc-post__head { padding-right: 0; }
  .fc-post__edit { position: static; margin-top: 8px; }
  .fc-post__grid { grid-template-columns: repeat(2, 1fr); }
}
</style>
