<template>
  <!-- What a share link shows (/s/<token>), to anyone holding the link and
       without an account: one collection or post, read-only. Its pictures
       load as the page scrolls; one opens large, and the arrow keys step
       through them. Before the item opens, only its name and the date. -->
  <main class="fc-shared">
    <div v-if="state === 'loading'" class="fc-shared__center">
      <v-progress-circular indeterminate color="accent" size="32" />
    </div>

    <div v-else-if="state === 'missing'" class="fc-shared__center fc-shared__note">
      <v-icon size="40">mdi-link-variant-off</v-icon>
      <h1 class="fc-shared__note-title">This link doesn’t work</h1>
      <p>It may have been turned off, or it has expired. Ask whoever shared it for a new one.</p>
    </div>

    <div v-else-if="state === 'error'" class="fc-shared__center fc-shared__note">
      <v-icon size="40">mdi-cloud-alert-outline</v-icon>
      <h1 class="fc-shared__note-title">Couldn’t load this</h1>
      <p>{{ error }}</p>
      <v-btn variant="tonal" @click="load">Try again</v-btn>
    </div>

    <div v-else-if="item.opens_at" class="fc-shared__center fc-shared__note">
      <v-icon size="40">mdi-calendar-clock-outline</v-icon>
      <h1 class="fc-shared__note-title">{{ item.title }}</h1>
      <p>Opens {{ formatLocalDate(item.opens_at) }}. Come back then.</p>
    </div>

    <article v-else class="fc-shared__item">
      <header class="fc-shared__head">
        <h1 class="fc-shared__title">{{ item.title }}</h1>
        <div class="fc-shared__meta">{{ metaLine }}</div>
      </header>
      <p v-if="item.description" class="fc-shared__text">{{ item.description }}</p>
      <!-- body_html is rendered on the server from plain text: it is escaped
           first and carries only <p>, <br>, <strong>, <em> and http(s) links. -->
      <div v-if="item.body_html" class="fc-shared__text" v-html="item.body_html" />
      <div class="fc-shared__grid">
        <button
          v-for="(img, i) in images" :key="img.id" type="button" class="fc-shared__pic"
          :aria-label="`Open picture ${i + 1} of ${item.image_count}`" @click="open(i)"
        >
          <img :src="img.thumbnail_url" alt="" loading="lazy" />
          <v-icon v-if="isVideo(img)" class="fc-shared__play" size="32">mdi-play-circle</v-icon>
        </button>
      </div>
      <p v-if="!item.image_count" class="fc-shared__none">There are no pictures here yet.</p>
      <div ref="moreEl" class="fc-shared__more">
        <v-progress-circular v-if="loadingMore" indeterminate color="accent" size="24" />
      </div>
    </article>

    <v-dialog v-model="viewing" fullscreen transition="fade-transition">
      <div
        v-if="current" class="fc-shared__viewer" role="dialog" aria-modal="true"
        :aria-label="`Picture ${index + 1} of ${item.image_count}`"
        @click.self="viewing = false"
      >
        <video
          v-if="isVideo(current)" :key="current.id" :src="current.image_url"
          class="fc-shared__full" controls autoplay
        />
        <img v-else :key="current.id" :src="current.image_url" alt="" class="fc-shared__full" />
        <v-btn
          icon="mdi-close" variant="text" class="fc-shared__close" aria-label="Close"
          @click="viewing = false"
        />
        <v-btn
          v-if="index > 0" icon="mdi-chevron-left" variant="text"
          class="fc-shared__step fc-shared__step--prev" aria-label="Previous picture"
          @click="step(-1)"
        />
        <v-btn
          v-if="index < images.length - 1" icon="mdi-chevron-right" variant="text"
          class="fc-shared__step fc-shared__step--next" aria-label="Next picture"
          @click="step(1)"
        />
        <div class="fc-shared__count">{{ index + 1 }} / {{ item.image_count }}</div>
      </div>
    </v-dialog>
  </main>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'

import { useApi } from '../composables/useApi.js'
import { useInfiniteScroll } from '../composables/useInfiniteScroll.js'
import { formatLocalDate } from '../utils/date.js'

const route = useRoute()
const api = useApi()
const state = ref('loading')
const error = ref('')
const item = ref(null)
const images = ref([])
const nextOffset = ref(null)
const loadingMore = ref(false)
const moreEl = ref(null)
const viewing = ref(false)
const index = ref(0)

const base = computed(() => `/s/${encodeURIComponent(route.params.token)}/item`)
const current = computed(() => images.value[index.value] || null)
const metaLine = computed(() => {
  const it = item.value
  const n = it.image_count
  const parts = []
  if (it.author) parts.push(it.author)
  if (it.released_at) parts.push(formatLocalDate(it.released_at))
  parts.push(`${n.toLocaleString()} picture${n === 1 ? '' : 's'}`)
  return parts.join(' · ')
})

const isVideo = (img) => (img.mime || '').startsWith('video/')

async function load () {
  state.value = 'loading'
  try {
    const body = await api.get(base.value)
    item.value = body
    images.value = body.images || []
    nextOffset.value = body.next_offset ?? null
    document.title = `${body.title} — Fabled Curator`
    state.value = 'ready'
  } catch (e) {
    if (e.status === 404) {
      state.value = 'missing'
    } else {
      error.value = e.message
      state.value = 'error'
    }
  }
}

async function loadMore () {
  if (state.value !== 'ready' || loadingMore.value || nextOffset.value == null) return
  loadingMore.value = true
  try {
    const body = await api.get(base.value, { params: { offset: nextOffset.value } })
    images.value = [...images.value, ...(body.images || [])]
    nextOffset.value = body.next_offset ?? null
  } catch {
    // The sentinel asks again on the next scroll.
  } finally {
    loadingMore.value = false
  }
}

function open (i) {
  index.value = i
  viewing.value = true
}

function step (by) {
  const next = index.value + by
  if (next < 0 || next >= images.value.length) return
  index.value = next
  // Stepping near the end of what is loaded fetches the next page.
  if (next >= images.value.length - 3) loadMore()
}

function onKey (e) {
  if (!viewing.value) return
  if (e.key === 'ArrowRight') step(1)
  else if (e.key === 'ArrowLeft') step(-1)
}

useInfiniteScroll(moreEl, loadMore)
watch(() => route.params.token, load)
onMounted(() => {
  load()
  window.addEventListener('keydown', onKey)
})
onBeforeUnmount(() => window.removeEventListener('keydown', onKey))
</script>

<style scoped>
.fc-shared {
  min-height: 100vh;
  padding: 24px 16px 48px;
  background: rgb(var(--v-theme-background));
  color: rgb(var(--v-theme-on-background));
}
.fc-shared__center {
  min-height: 70vh;
  display: flex; flex-direction: column; align-items: center; justify-content: center;
  gap: 8px;
  text-align: center;
}
.fc-shared__note { color: rgb(var(--v-theme-on-surface-variant)); max-width: 460px; margin: 0 auto; }
.fc-shared__note-title { margin: 4px 0 0; font-size: 1.3rem; color: rgb(var(--v-theme-on-surface)); }
.fc-shared__item { max-width: 1100px; margin: 0 auto; }
.fc-shared__head { margin-bottom: 12px; }
.fc-shared__title { margin: 0; font-size: 1.7rem; font-weight: 600; overflow-wrap: anywhere; }
.fc-shared__meta { font-size: 0.85rem; color: rgb(var(--v-theme-on-surface-variant)); }
.fc-shared__text { max-width: 760px; margin: 0 0 20px; line-height: 1.6; overflow-wrap: anywhere; }
.fc-shared__text :deep(p) { margin: 0 0 12px; }
.fc-shared__text :deep(a) { color: rgb(var(--v-theme-accent)); }
.fc-shared__grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(180px, 1fr));
  gap: 8px;
}
.fc-shared__pic {
  position: relative;
  padding: 0; border: 0; border-radius: 6px; overflow: hidden;
  aspect-ratio: 1;
  background: rgb(var(--v-theme-surface-light));
  cursor: zoom-in;
}
.fc-shared__pic:focus-visible { outline: 2px solid rgb(var(--v-theme-accent)); outline-offset: 2px; }
.fc-shared__pic img { display: block; width: 100%; height: 100%; object-fit: cover; }
.fc-shared__play {
  position: absolute; inset: 0; margin: auto;
  color: rgb(var(--v-theme-on-surface));
  opacity: 0.85;
}
.fc-shared__none { color: rgb(var(--v-theme-on-surface-variant)); }
.fc-shared__more { display: flex; justify-content: center; padding: 24px; min-height: 24px; }
.fc-shared__viewer {
  position: relative;
  width: 100%; height: 100%;
  display: flex; align-items: center; justify-content: center;
  background: rgba(var(--v-theme-background), 0.96);
}
.fc-shared__full { max-width: 100%; max-height: 100%; object-fit: contain; }
.fc-shared__close { position: absolute; top: 8px; right: 8px; }
.fc-shared__step { position: absolute; top: 50%; transform: translateY(-50%); }
.fc-shared__step--prev { left: 8px; }
.fc-shared__step--next { right: 8px; }
.fc-shared__count {
  position: absolute; bottom: 12px; left: 0; right: 0;
  text-align: center;
  font-size: 0.85rem;
  color: rgb(var(--v-theme-on-surface-variant));
}
@media (max-width: 600px) {
  .fc-shared__grid { grid-template-columns: repeat(2, 1fr); }
}
</style>
