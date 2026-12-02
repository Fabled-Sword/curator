<template>
  <!-- Writing a post: its title and words (with a preview of how readers see
       them), its pictures in order with one as the cover, and who it is
       released to and from when. Picture changes and releases save as they
       are made; the title and words save with Save. -->
  <v-container class="fc-editor pt-2 pb-8">
    <div v-if="loading" class="fc-editor__loading">
      <v-progress-circular indeterminate color="accent" size="28" />
    </div>
    <v-alert v-else-if="loadError" type="warning" variant="tonal" class="my-6">
      {{ loadError }}
      <template #append>
        <v-btn variant="text" size="small" :to="{ name: 'posts' }">All posts</v-btn>
      </template>
    </v-alert>

    <template v-else-if="post">
      <div class="fc-editor__bar">
        <v-btn variant="text" prepend-icon="mdi-arrow-left" :to="{ name: 'posts' }">Posts</v-btn>
        <v-chip size="small" :color="statusColor" variant="tonal">{{ statusLine }}</v-chip>
        <v-spacer />
        <v-btn variant="text" prepend-icon="mdi-eye-outline" :to="{ name: 'post', params: { id: post.id } }">
          View
        </v-btn>
        <v-btn color="accent" variant="flat" :loading="saving" :disabled="!dirty" @click="save">
          Save
        </v-btn>
      </div>

      <section class="fc-editor__sec">
        <v-text-field
          v-model="title" label="Title" variant="outlined" density="comfortable"
          :counter="200" maxlength="200" hide-details="auto"
        />
        <v-tabs v-model="bodyTab" density="compact" class="mt-4">
          <v-tab value="write">Write</v-tab>
          <v-tab value="preview">Preview</v-tab>
        </v-tabs>
        <v-textarea
          v-if="bodyTab === 'write'" v-model="body" variant="outlined" auto-grow rows="6"
          placeholder="What readers see above the pictures."
          hint="A blank line starts a paragraph. **bold**, *italic*, [a link](https://example.com)."
          persistent-hint
        />
        <!-- The preview is rendered by the server, the same as readers get:
             escaped text with only paragraphs, bold, italic and links. -->
        <div v-else class="fc-editor__preview">
          <v-progress-linear v-if="previewing" indeterminate />
          <div v-else-if="previewHtml" v-html="previewHtml" />
          <p v-else class="fc-editor__muted">Nothing written yet.</p>
        </div>
      </section>

      <section class="fc-editor__sec">
        <div class="fc-editor__head">
          <h2 class="fc-h2">Pictures</h2>
          <span class="fc-editor__muted">{{ images.length }} · drag to reorder · the star marks the cover</span>
          <v-spacer />
          <v-btn
            v-if="sel.count" variant="tonal" rounded="pill" prepend-icon="mdi-plus"
            :loading="adding" @click="addSelection"
          >Add {{ sel.count }} selected</v-btn>
        </div>
        <p v-if="!images.length" class="fc-editor__muted">
          No pictures yet. Select pictures in the gallery, then add them here or
          from the selection panel's Post section.
        </p>
        <ol class="fc-editor__grid" aria-label="The post's pictures, in order">
          <li
            v-for="(img, i) in images" :key="img.id" class="fc-editor__tile"
            :class="{ 'fc-editor__tile--over': overIndex === i }"
            draggable="true"
            @dragstart="dragFrom = i" @dragover.prevent="overIndex = i"
            @dragleave="overIndex = null" @drop.prevent="dropOn(i)" @dragend="endDrag"
          >
            <img :src="img.thumbnail_url" alt="" loading="lazy" draggable="false" />
            <div class="fc-editor__tools">
              <v-btn
                :icon="img.id === coverId ? 'mdi-star' : 'mdi-star-outline'" size="x-small"
                variant="flat" :color="img.id === coverId ? 'accent' : undefined"
                :aria-label="img.id === coverId ? 'The cover' : `Make picture ${i + 1} the cover`"
                @click="setCover(img.id)"
              />
              <v-btn
                icon="mdi-chevron-left" size="x-small" variant="flat" :disabled="i === 0"
                :aria-label="`Move picture ${i + 1} earlier`" @click="move(i, i - 1)"
              />
              <v-btn
                icon="mdi-chevron-right" size="x-small" variant="flat" :disabled="i === images.length - 1"
                :aria-label="`Move picture ${i + 1} later`" @click="move(i, i + 1)"
              />
              <v-btn
                icon="mdi-close" size="x-small" variant="flat"
                :aria-label="`Take picture ${i + 1} out of the post`" @click="removeAt(i)"
              />
            </div>
          </li>
        </ol>
      </section>

      <section class="fc-editor__sec">
        <h2 class="fc-h2">Who can see it</h2>
        <p class="fc-editor__muted">{{ releaseSummary }}</p>
        <AudienceList
          v-model="rows" dated everyone empty-text="Nobody yet: this post is a draft"
          placeholder="Release to a group, a person or everyone…"
        />
        <div class="d-flex justify-end mt-3">
          <v-btn color="accent" variant="tonal" :loading="releasing" :disabled="!releasesDirty" @click="saveReleases">
            {{ rows.length ? 'Save releases' : 'Make it a draft' }}
          </v-btn>
        </div>
      </section>

      <section class="fc-editor__sec">
        <h2 class="fc-h2">Links</h2>
        <p class="fc-editor__muted">
          Anyone with a link reads this post without an account, from its first release date.
        </p>
        <ShareLinks :post-id="post.id" />
      </section>

      <section class="fc-editor__sec fc-editor__danger">
        <v-btn
          :color="confirming ? 'error' : undefined" variant="text" prepend-icon="mdi-delete-outline"
          :loading="deleting" @click="removePost"
        >{{ confirming ? 'Delete this post? Its pictures stay in the library' : 'Delete post' }}</v-btn>
      </section>
    </template>
  </v-container>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { onBeforeRouteLeave, useRoute, useRouter } from 'vue-router'

import AudienceList from '../components/sharing/AudienceList.vue'
import ShareLinks from '../components/sharing/ShareLinks.vue'
import { useGallerySelectionStore } from '../stores/gallerySelection.js'
import { postStatusLine, useReleasePostsStore } from '../stores/releasePosts.js'
import { formatLocalDate } from '../utils/date.js'
import { releaseBody, releaseLine, rowFromServer } from '../utils/releases.js'
import { toast } from '../utils/toast.js'

const route = useRoute()
const router = useRouter()
const store = useReleasePostsStore()
const sel = useGallerySelectionStore()

const post = ref(null)
const loading = ref(false)
const loadError = ref('')
const title = ref('')
const body = ref('')
const images = ref([])
const rows = ref([])
const bodyTab = ref('write')
const previewHtml = ref('')
const previewing = ref(false)
const saving = ref(false)
const adding = ref(false)
const releasing = ref(false)
const deleting = ref(false)
const confirming = ref(false)
const dragFrom = ref(null)
const overIndex = ref(null)

const coverId = computed(() => post.value?.cover_image_id ?? images.value[0]?.id ?? null)
const dirty = computed(() => !!post.value && (title.value !== post.value.title || body.value !== post.value.body))
const releasesDirty = computed(() => !!post.value && JSON.stringify(rows.value.map(releaseBody))
  !== JSON.stringify(post.value.releases.map(rowFromServer).map(releaseBody)))
const statusLine = computed(() => postStatusLine(post.value, formatLocalDate))
const statusColor = computed(() => ({ scheduled: 'info', released: 'success' }[post.value?.status]))
const releaseSummary = computed(() => {
  const line = releaseLine(post.value?.releases)
  return line ? `Released to ${line}` : 'Only editors and admins see a draft.'
})

// Take the server's answer as the saved state; the title and words being
// typed are kept unless asked.
function take (answer, { fields = false } = {}) {
  post.value = answer
  images.value = answer.images
  rows.value = answer.releases.map(rowFromServer)
  if (fields) {
    title.value = answer.title
    body.value = answer.body
  }
}

watch(() => route.params.id, async (id) => {
  if (!id) return
  loading.value = true
  loadError.value = ''
  try {
    take(await store.get(id), { fields: true })
  } catch (e) {
    post.value = null
    loadError.value = e.status === 404 ? 'There is no such post.' : e.message
  } finally {
    loading.value = false
  }
}, { immediate: true })

watch(bodyTab, async (tab) => {
  if (tab !== 'preview') return
  previewing.value = true
  try {
    previewHtml.value = (await store.preview(body.value)).html
  } catch (e) {
    previewHtml.value = ''
    toast({ text: `Could not show the preview: ${e.message}`, type: 'error' })
  } finally {
    previewing.value = false
  }
})

async function save () {
  saving.value = true
  try {
    take(await store.update(post.value.id, { title: title.value, body: body.value }), { fields: true })
    toast({ text: 'Post saved', type: 'success' })
  } catch (e) {
    toast({ text: `Could not save: ${e.message}`, type: 'error' })
  } finally {
    saving.value = false
  }
}

async function saveOrder (ids) {
  const before = images.value
  images.value = ids.map((id) => before.find((i) => i.id === id))
  try {
    take(await store.setImages(post.value.id, ids))
  } catch (e) {
    images.value = before
    toast({ text: `Could not change the pictures: ${e.message}`, type: 'error' })
  }
}

function move (from, to) {
  const ids = images.value.map((i) => i.id)
  const [id] = ids.splice(from, 1)
  ids.splice(to, 0, id)
  saveOrder(ids)
}

function endDrag () {
  dragFrom.value = null
  overIndex.value = null
}

function dropOn (to) {
  const from = dragFrom.value
  endDrag()
  if (from != null && from !== to) move(from, to)
}

function removeAt (i) {
  saveOrder(images.value.filter((_, n) => n !== i).map((img) => img.id))
}

async function setCover (id) {
  try {
    take(await store.update(post.value.id, { cover_image_id: id }))
  } catch (e) {
    toast({ text: `Could not set the cover: ${e.message}`, type: 'error' })
  }
}

async function addSelection () {
  adding.value = true
  try {
    const answer = await store.addImages(post.value.id, [...sel.order])
    take(answer)
    toast({ text: `Added ${answer.added} picture${answer.added === 1 ? '' : 's'}`, type: 'success' })
  } catch (e) {
    toast({ text: `Could not add them: ${e.message}`, type: 'error' })
  } finally {
    adding.value = false
  }
}

async function saveReleases () {
  releasing.value = true
  try {
    take(await store.setReleases(post.value.id, rows.value.map(releaseBody)))
    toast({ text: rows.value.length ? 'Releases saved' : 'The post is a draft again', type: 'success' })
  } catch (e) {
    toast({ text: e?.body?.error || e.message, type: 'error' })
  } finally {
    releasing.value = false
  }
}

async function removePost () {
  if (!confirming.value) {
    confirming.value = true
    return
  }
  deleting.value = true
  try {
    await store.remove(post.value.id)
    toast({ text: `Deleted the post “${post.value.title}”`, type: 'success' })
    post.value = null
    router.push({ name: 'posts' })
  } catch (e) {
    toast({ text: `Could not delete it: ${e.message}`, type: 'error' })
  } finally {
    deleting.value = false
    confirming.value = false
  }
}

onBeforeRouteLeave(() => {
  if (dirty.value && !window.confirm('Leave without saving the title and words?')) return false
  return true
})
</script>

<style scoped>
.fc-editor { max-width: 960px; }
.fc-editor__loading { display: flex; justify-content: center; padding: 48px; }
.fc-editor__bar {
  position: sticky; top: var(--fc-nav-h, 64px); z-index: 2;
  display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
  padding: 8px 0;
  background: rgb(var(--v-theme-background));
}
.fc-editor__sec { margin-top: 20px; }
.fc-h2 {
  font-family: 'Fraunces', Georgia, serif;
  font-size: 20px; font-weight: 500; margin-bottom: 8px;
}
.fc-editor__head { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; margin-bottom: 8px; }
.fc-editor__head .fc-h2 { margin: 0; }
.fc-editor__muted { font-size: 0.85rem; color: rgb(var(--v-theme-on-surface-variant)); }
.fc-editor__preview {
  min-height: 140px;
  padding: 12px 16px;
  border: 1px solid rgba(var(--v-border-color), var(--v-border-opacity));
  border-radius: 4px;
  line-height: 1.6;
  overflow-wrap: anywhere;
}
.fc-editor__preview :deep(p) { margin: 0 0 12px; }
.fc-editor__preview :deep(a) { color: rgb(var(--v-theme-accent)); }
.fc-editor__grid {
  list-style: none; margin: 0; padding: 0;
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(150px, 1fr));
  gap: 8px;
}
.fc-editor__tile {
  position: relative;
  aspect-ratio: 1;
  border-radius: 6px; overflow: hidden;
  background: rgb(var(--v-theme-surface-light));
  cursor: grab;
  outline: 2px solid transparent;
}
.fc-editor__tile--over { outline-color: rgb(var(--v-theme-accent)); }
.fc-editor__tile img { display: block; width: 100%; height: 100%; object-fit: cover; }
.fc-editor__tools {
  position: absolute; left: 4px; right: 4px; bottom: 4px;
  display: flex; gap: 2px; justify-content: space-between;
}
.fc-editor__danger { border-top: 1px solid rgba(var(--v-border-color), var(--v-border-opacity)); padding-top: 12px; }
</style>
