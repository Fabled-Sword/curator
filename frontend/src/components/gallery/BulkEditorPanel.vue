<template>
  <aside class="fc-bulk-panel" :class="{ active: sel.isSelectMode }">
    <div class="fc-bulk-panel__head">
      <h3>Bulk Edit</h3>
      <v-btn
        icon="mdi-close" variant="text" size="small"
        aria-label="Stop selecting" title="Stop selecting (Esc)"
        @click="sel.exitSelectMode()"
      />
    </div>
    <div class="fc-bulk-panel__stat">{{ sel.count }} image(s) selected</div>

    <div v-if="auth.can('tag')" class="fc-bulk-panel__section">
      <h4>Add tag</h4>
      <v-autocomplete
        v-model="addModel" :items="addHits" item-title="name" item-value="id"
        :loading="addLoading" density="compact" variant="outlined" hide-details
        placeholder="Search tags…" no-filter
        @update:search="onAddSearch" @update:model-value="onAddPick"
      />
    </div>

    <div v-if="auth.can('tag')" class="fc-bulk-panel__section">
      <h4>Remove common tag</h4>
      <div v-if="sel.commonTags.length === 0" class="fc-bulk-panel__hint">
        No tags common to all selected images.
      </div>
      <v-chip
        v-for="t in sel.commonTags" :key="t.id" size="small" label
        class="ma-1" closable @click:close="sel.bulkRemove(t.id)"
      >{{ t.name }}</v-chip>
    </div>

    <div v-if="auth.can('tag')" class="fc-bulk-panel__section">
      <h4>Consensus suggestions</h4>
      <div v-if="sel.count < 2" class="fc-bulk-panel__hint">
        Select 2+ images for consensus suggestions.
      </div>
      <template v-else>
        <div
          v-for="(items, cat) in sel.consensus" :key="cat"
          class="fc-bulk-panel__cat"
        >
          <div class="fc-bulk-panel__cat-name">{{ cat }}</div>
          <template v-for="s in items" :key="s.canonical_tag_id">
            <div class="fc-bulk-panel__sug">
              <span>{{ s.name }}</span>
              <span class="fc-bulk-panel__cov">
                {{ suggestedCount(s) }} of {{ sel.count }} · {{ s.confidence.toFixed(2) }}
              </span>
              <v-btn
                size="x-small" variant="tonal" color="accent"
                :disabled="!suggestedCount(s)"
                @click="confirming = s.canonical_tag_id"
              >Accept</v-btn>
            </div>
            <!-- Preview, then confirm: the tag goes only on the pictures it
                 is suggested for. -->
            <div v-if="confirming === s.canonical_tag_id" class="fc-bulk-panel__confirm">
              <span>
                Add “{{ s.name }}” to the {{ suggestedCount(s) }} selected
                {{ suggestedCount(s) === 1 ? 'picture' : 'pictures' }} it is suggested for?
              </span>
              <div class="fc-bulk-panel__confirm-actions">
                <v-btn
                  size="x-small" color="accent" variant="flat" :loading="accepting"
                  @click="acceptConsensus(s)"
                >Add</v-btn>
                <v-btn size="x-small" variant="text" @click="confirming = null">Cancel</v-btn>
              </div>
            </div>
          </template>
        </div>
      </template>
    </div>

    <!-- Put the selection in a collection (or a new one); while the gallery
         shows one collection, take the selection out of it. -->
    <div class="fc-bulk-panel__section">
      <h4>Collection</h4>
      <CollectionPicker
        :placeholder="`Add ${sel.count} to a collection…`"
        @pick="addToCollection"
      />
      <v-btn
        v-if="gallery.collection && gallery.filter.collection_id === gallery.collection.id
          && gallery.collection.access !== 'view'"
        class="mt-2" variant="tonal" rounded="pill" block
        prepend-icon="mdi-folder-remove-outline"
        :disabled="!sel.count" :loading="takingOut"
        @click="takeOutOfCollection"
      >Take {{ sel.count }} out of {{ gallery.collection.name }}</v-btn>
    </div>

    <!-- Add the selection to a post, in selection order, or type a title to
         start a new post with it. Then open the post to write and release it. -->
    <div v-if="auth.can('curate')" class="fc-bulk-panel__section">
      <h4>Post</h4>
      <PostPicker :placeholder="`Add ${sel.count} to a post…`" @pick="addToPost" />
      <v-btn
        v-if="lastPost" class="mt-2" variant="text" rounded="pill" block
        prepend-icon="mdi-pencil" :to="{ name: 'post-edit', params: { id: lastPost.id } }"
      >Open {{ lastPost.title }}</v-btn>
    </div>

    <!-- Keep the selection from every account without curate, whatever its
         releases say, or let the releases decide again. -->
    <div v-if="auth.can('curate')" class="fc-bulk-panel__section">
      <h4>Viewers</h4>
      <div class="d-flex" style="gap: 8px;">
        <v-btn
          variant="tonal" rounded="pill" class="flex-grow-1" prepend-icon="mdi-eye-off-outline"
          :disabled="!sel.count" :loading="keeping === true" @click="setKept(true)"
        >Keep from viewers</v-btn>
        <v-btn
          variant="tonal" rounded="pill" class="flex-grow-1" prepend-icon="mdi-eye-outline"
          :disabled="!sel.count" :loading="keeping === false" @click="setKept(false)"
        >Let them see</v-btn>
      </div>
    </div>

    <!-- One zip of share copies: readable names, under the share size cap,
         metadata removed (the same copies the viewer's Save for sharing makes). -->
    <div class="fc-bulk-panel__section">
      <h4>Share</h4>
      <v-btn
        variant="tonal" rounded="pill" block
        prepend-icon="mdi-share-variant"
        :disabled="!sel.count || sel.count > MAX_SHARE_ZIP"
        @click="saveSelectionForSharing"
      >Save {{ sel.count }} for sharing</v-btn>
      <div v-if="sel.count > MAX_SHARE_ZIP" class="fc-bulk-panel__hint">
        At most {{ MAX_SHARE_ZIP }} pictures per zip
      </div>
    </div>

    <div v-if="auth.can('delete')" class="fc-bulk-panel__section">
      <h4>Destructive</h4>
      <v-btn
        color="error" variant="flat" rounded="pill" block
        prepend-icon="mdi-delete-forever"
        :disabled="!sel.count"
        :loading="deleting"
        @click="onDeleteClick"
      >Delete {{ sel.count }} selected</v-btn>
    </div>

    <div class="fc-bulk-panel__foot">
      <v-btn variant="text" block @click="sel.clear()">Clear selection</v-btn>
    </div>

    <DestructiveConfirmModal
      v-model="deleteModalOpen"
      action="delete"
      kind="images-selection"
      :expected-token-override="bulkProjected?.confirm_token || ''"
      tier="C"
      :projected-counts="bulkProjectedCounts"
      :description="bulkDescription"
      @confirm="onDeleteConfirm"
    />
  </aside>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { useGallerySelectionStore } from '../../stores/gallerySelection.js'
import { useAdminStore } from '../../stores/admin.js'
import { useAuthStore } from '../../stores/auth.js'
import { useApi } from '../../composables/useApi.js'
import { MAX_SHARE_ZIP, saveUrl, shareZipUrl } from '../../utils/shareCopy.js'
import DestructiveConfirmModal from '../modal/DestructiveConfirmModal.vue'
import CollectionPicker from '../collections/CollectionPicker.vue'
import PostPicker from '../posts/PostPicker.vue'
import { useReleasePostsStore } from '../../stores/releasePosts.js'
import { useCollectionsStore } from '../../stores/collections.js'
import { useGalleryStore } from '../../stores/gallery.js'
import { toast } from '../../utils/toast.js'

const sel = useGallerySelectionStore()
const auth = useAuthStore()
const api = useApi()
const adminStore = useAdminStore()
const collections = useCollectionsStore()
const gallery = useGalleryStore()

async function addToCollection (c) {
  if (!c || !sel.order.length) return
  try {
    const res = await collections.addImages(c.id, [...sel.order])
    const already = sel.order.length - res.added - res.unknown
    toast({
      text: `Added ${res.added} to ${c.name}` + (already > 0 ? ` (${already} already in it)` : ''),
      type: 'success',
    })
  } catch (e) {
    toast({ text: `Could not add to ${c.name}: ${e.message}`, type: 'error' })
  }
}

const posts = useReleasePostsStore()
// The post the selection last went into, offered to open next.
const lastPost = ref(null)
async function addToPost (post) {
  if (!post || !sel.order.length) return
  try {
    const res = await posts.addImages(post.id, [...sel.order])
    lastPost.value = res
    const already = sel.order.length - res.added - res.unknown
    toast({
      text: `Added ${res.added} to ${res.title}` + (already > 0 ? ` (${already} already in it)` : ''),
      type: 'success',
    })
  } catch (e) {
    toast({ text: `Could not add to ${post.title}: ${e.message}`, type: 'error' })
  }
}

const takingOut = ref(false)
async function takeOutOfCollection () {
  const c = gallery.collection
  if (!c || !sel.order.length) return
  takingOut.value = true
  try {
    const res = await collections.removeImages(c.id, [...sel.order])
    gallery.noteCollection(res.collection)
    toast({ text: `Took ${res.removed} out of ${c.name}`, type: 'success' })
    sel.clear()
    await gallery.loadInitial()
  } catch (e) {
    toast({ text: `Could not take them out of ${c.name}: ${e.message}`, type: 'error' })
  } finally {
    takingOut.value = false
  }
}

const keeping = ref(null)
async function setKept (kept) {
  if (!sel.order.length) return
  keeping.value = kept
  try {
    await api.post('/api/gallery/kept-from-viewers', {
      body: { image_ids: [...sel.order], kept },
    })
    const n = sel.order.length
    toast({
      text: kept ? `Kept ${n} from viewers` : `Viewers see ${n} as their releases say`,
      type: 'success',
    })
  } catch (e) {
    toast({ text: `Could not change them: ${e.message}`, type: 'error' })
  } finally {
    keeping.value = null
  }
}

// The zip downloads as the server builds it, one picture at a time, so the
// browser's download bar shows its progress.
function saveSelectionForSharing () {
  saveUrl(shareZipUrl(sel.order))
}

const addModel = ref(null)
const addHits = ref([])
const addLoading = ref(false)
let addDebounce = null

function onAddSearch(q) {
  if (addDebounce) clearTimeout(addDebounce)
  if (!q) { addHits.value = []; return }
  addDebounce = setTimeout(async () => {
    addLoading.value = true
    try {
      addHits.value = await api.get('/api/tags/autocomplete', {
        params: { q, limit: 20 }
      })
    } finally {
      addLoading.value = false
    }
  }, 250)
}
async function onAddPick(id) {
  if (id == null) return
  await sel.bulkAdd(id)
  addModel.value = null
  addHits.value = []
}

// Consensus accept: preview how many selected pictures the tag is suggested
// for, then confirm.
const confirming = ref(null)
const accepting = ref(false)
function suggestedCount(s) {
  return s.image_ids ? s.image_ids.length : 0
}
async function acceptConsensus(s) {
  accepting.value = true
  try {
    await sel.bulkAcceptSuggestion(s.canonical_tag_id)
    confirming.value = null
  } finally {
    accepting.value = false
  }
}

// Refresh common tags + consensus whenever the selection changes.
watch(() => sel.order.length, () => {
  if (sel.isSelectMode) sel.refresh()
})

// --- bulk delete -----------------------------------------------------

const deleting = ref(false)
const deleteModalOpen = ref(false)
const bulkProjected = ref(null)

const bulkProjectedCounts = computed(() => bulkProjected.value
  ? {
    images: bulkProjected.value.images_found,
    thumbnails: bulkProjected.value.thumbs_to_unlink,
    bytes: bulkProjected.value.bytes_on_disk,
  }
  : null,
)
const bulkDescription = computed(
  () => bulkProjected.value
    ? `${bulkProjected.value.images_found} images, `
        + `${Math.round(bulkProjected.value.bytes_on_disk / 1_048_576)} MiB on disk`
    : '',
)

// The dry-run response hands the canonical Tier-C confirm token back
// as `confirm_token` (e.g. `delete-images-1a2b3c4d`), passed straight
// to the modal via `expected-token-override`. We used to compute the
// hash client-side via `crypto.subtle.digest`, but (1) that's
// Secure-Context-gated and undefined on plain-HTTP origins
// (homelab posture), so the click silently threw TypeError and the
// modal never opened, and (2) the modal's `kind="images-selection"`
// produced `delete-images-selection-<sha8>` while the backend
// expected `delete-images-<sha8>` — so it never would have worked
// even on HTTPS.

async function onDeleteClick() {
  if (!sel.order.length) return
  deleting.value = true
  try {
    bulkProjected.value = await adminStore.projectBulkImageDelete(sel.order)
    deleteModalOpen.value = true
  } finally {
    deleting.value = false
  }
}

async function onDeleteConfirm(token) {
  deleting.value = true
  try {
    const result = await adminStore.dispatchBulkImageDelete(sel.order, token)
    const taskId = result.task_id
    if (taskId) {
      adminStore.pollTaskUntilDone(taskId).catch(() => {})
    }
    sel.clear()
  } finally {
    deleting.value = false
  }
}
</script>

<style scoped>
.fc-bulk-panel {
  position: fixed; top: 0; right: 0;
  /* min(320px, 90vw): on phones the panel never swallows the whole screen —
     leaves a sliver of the gallery visible behind it. */
  width: min(320px, 90vw); height: 100vh; z-index: 1100;
  background: rgb(var(--v-theme-surface));
  border-left: 1px solid rgb(var(--v-theme-surface-light));
  box-shadow: -2px 0 16px rgba(0, 0, 0, 0.4);
  transform: translateX(100%);
  transition: transform 0.3s ease;
  display: flex; flex-direction: column;
  overflow-y: auto;
}
.fc-bulk-panel.active { transform: translateX(0); }
.fc-bulk-panel__head {
  display: flex; align-items: center; justify-content: space-between;
  padding: 12px 16px;
  border-bottom: 1px solid rgb(var(--v-theme-surface-light));
}
.fc-bulk-panel__head h3 {
  font-family: 'Fraunces', Georgia, serif; font-size: 18px; margin: 0;
}
.fc-bulk-panel__stat {
  padding: 10px 16px; font-size: 13px; opacity: 0.8;
  background: rgba(232, 228, 216, 0.05);
}
.fc-bulk-panel__section {
  padding: 16px;
  border-bottom: 1px solid rgba(232, 228, 216, 0.06);
}
.fc-bulk-panel__section h4 {
  margin: 0 0 10px; font-size: 12px; text-transform: uppercase;
  letter-spacing: 0.04em; opacity: 0.7;
}
.fc-bulk-panel__hint { font-size: 12px; opacity: 0.6; }
.fc-bulk-panel__cat-name {
  font-size: 11px; text-transform: uppercase; opacity: 0.5; margin: 8px 0 4px;
}
.fc-bulk-panel__sug {
  display: flex; align-items: center; gap: 8px;
  padding: 4px 0; font-size: 13px;
}
.fc-bulk-panel__sug span:first-child { flex: 1; min-width: 0; }
.fc-bulk-panel__cov {
  font-variant-numeric: tabular-nums; opacity: 0.6; font-size: 11px;
}
.fc-bulk-panel__confirm {
  margin: 2px 0 8px; padding: 8px 10px; border-radius: 6px; font-size: 12px;
  background: rgb(var(--v-theme-surface-light));
}
.fc-bulk-panel__confirm-actions { display: flex; gap: 6px; margin-top: 6px; }
.fc-bulk-panel__foot { margin-top: auto; padding: 12px 16px; }
</style>
