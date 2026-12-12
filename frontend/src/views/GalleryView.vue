<template>
  <v-container
    fluid class="pt-2 pb-6 fc-gallery-drop"
    @dragenter="onDragEnter" @dragover="onDragOver" @dragleave="onDragLeave" @drop="onDrop"
  >
    <!-- A picture file dragged over the gallery: drop it to find it in the
         library (FindPictureDialog). Dragging anything else is left alone. -->
    <div v-if="fileOver" class="fc-gallery-drop__target" aria-hidden="true">
      <v-icon size="40">mdi-image-search-outline</v-icon>
      <div>Drop to find this picture in your library</div>
    </div>
    <FindPictureDialog />
    <Teleport to="#fc-nav-actions">
      <v-menu :close-on-content-click="false" location="bottom end">
        <template #activator="{ props: menu }">
          <v-btn
            v-bind="menu" size="small" variant="tonal"
            :icon="layout === 'rows' ? 'mdi-view-quilt' : 'mdi-view-grid'"
            aria-label="Gallery layout"
          />
        </template>
        <v-card class="fc-gallery-layout-menu" min-width="260">
          <v-card-text>
            <v-btn-toggle
              v-model="layout" mandatory density="compact" variant="outlined"
              divided class="mb-3"
            >
              <v-btn value="rows" prepend-icon="mdi-view-quilt">Shapes</v-btn>
              <v-btn value="square" prepend-icon="mdi-view-grid">Squares</v-btn>
            </v-btn-toggle>
            <v-slider
              v-model="rowHeight"
              :min="ROW_HEIGHT_MIN" :max="ROW_HEIGHT_MAX" :step="20"
              :disabled="layout !== 'rows'"
              label="Size" hide-details density="compact" color="accent"
              prepend-icon="mdi-image-size-select-small"
              append-icon="mdi-image-size-select-large"
            />
            <v-switch
              v-model="stacked" color="accent" density="compact" hide-details
              label="Stack posts and their copies" class="mt-2"
            />
            <v-switch
              v-if="auth.can('tag')"
              v-model="suggestions" color="accent" density="compact" hide-details
              label="Show tag suggestions"
            />
          </v-card-text>
        </v-card>
      </v-menu>
      <v-btn
        :color="sel.isSelectMode ? 'accent' : undefined"
        :variant="sel.isSelectMode ? 'flat' : 'tonal'"
        size="small"
        :title="sel.isSelectMode ? 'Stop selecting (Esc)' : 'Select pictures to edit together'"
        @click="sel.isSelectMode ? sel.exitSelectMode() : sel.enterSelectMode()"
      >{{ sel.isSelectMode ? 'Done' : 'Select' }}</v-btn>
    </Teleport>

    <div class="fc-gallery-layout">
      <div class="fc-gallery-layout__main">
        <PostInfoHeader />
        <CollectionHeader v-if="store.filter.post_id == null" />
        <SavedSearchStrip v-if="store.filter.post_id == null" />
        <GalleryFilterBar v-if="store.filter.post_id == null" />
        <HiddenReviewStrip v-if="store.filter.post_id == null && auth.can('curate')" />
        <DescribeSetupNotice v-if="store.describeSetup" />
        <p v-if="store.loading && store.filter.describe" class="fc-describe-wait">
          Finding pictures that match… The first search after a quiet spell also
          loads the model, which can take up to a minute.
        </p>
        <EmptyState v-if="store.isEmpty && !store.describeSetup" />
        <GalleryGrid v-else @open="openImage" />
        <MoreLikeThisRow
          v-if="store.filter.post_id != null && store.images.length"
          :anchor-id="store.images[0].id"
          :exclude-ids="store.images.map((i) => i.id)"
        />
      </div>
      <TimelineSidebar
        v-if="store.images.length > 0 && store.filter.similar_to == null && store.filter.describe == null"
        class="fc-gallery-layout__sidebar"
      />
    </div>

    <BulkEditorPanel />
  </v-container>
</template>

<script setup>
import { onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useGalleryStore } from '../stores/gallery.js'
import { useModalStore } from '../stores/modal.js'
import GalleryGrid from '../components/gallery/GalleryGrid.vue'
import GalleryFilterBar from '../components/gallery/GalleryFilterBar.vue'
import HiddenReviewStrip from '../components/gallery/HiddenReviewStrip.vue'
import TimelineSidebar from '../components/gallery/TimelineSidebar.vue'
import EmptyState from '../components/gallery/EmptyState.vue'
import DescribeSetupNotice from '../components/gallery/DescribeSetupNotice.vue'
import FindPictureDialog from '../components/gallery/FindPictureDialog.vue'
import { usePictureLookupStore } from '../stores/pictureLookup.js'
import PostInfoHeader from '../components/gallery/PostInfoHeader.vue'
import SavedSearchStrip from '../components/gallery/SavedSearchStrip.vue'
import CollectionHeader from '../components/collections/CollectionHeader.vue'
import BulkEditorPanel from '../components/gallery/BulkEditorPanel.vue'
import MoreLikeThisRow from '../components/gallery/MoreLikeThisRow.vue'
import { escapeAction, useGallerySelectionStore } from '../stores/gallerySelection.js'
import { useAuthStore } from '../stores/auth.js'
import {
  ROW_HEIGHT_MAX, ROW_HEIGHT_MIN, useGalleryLayout
} from '../composables/useGalleryLayout.js'

const store = useGalleryStore()
const modal = useModalStore()
const sel = useGallerySelectionStore()
const auth = useAuthStore()
const { layout, rowHeight, stacked, suggestions } = useGalleryLayout()
const route = useRoute()
const router = useRouter()
const lookup = usePictureLookupStore()

// Dropping a picture file on the gallery looks it up. Only drags carrying
// files count; `depth` follows enter/leave through child elements, so the
// target doesn't flicker as the pointer crosses the grid.
const fileOver = ref(false)
let depth = 0
const carriesFiles = (e) => Array.from(e.dataTransfer?.types || []).includes('Files')

function onDragEnter (e) {
  if (!carriesFiles(e) || lookup.open) return
  e.preventDefault()
  depth += 1
  fileOver.value = true
}
function onDragOver (e) {
  if (carriesFiles(e) && !lookup.open) e.preventDefault()
}
function onDragLeave (e) {
  if (!carriesFiles(e) || lookup.open) return
  depth = Math.max(0, depth - 1)
  if (depth === 0) fileOver.value = false
}
function onDrop (e) {
  if (!carriesFiles(e) || lookup.open) return
  e.preventDefault()
  depth = 0
  fileOver.value = false
  const file = e.dataTransfer.files?.[0]
  if (file) lookup.find(file)
}

watch(stacked, () => {
  sel.clear()
  store.applyFilterFromQuery(route.query)
})

// Select mode lasts for one set of results. Esc ends it (see escapeAction),
// and so does showing other pictures. Leaving the gallery turns it off but
// keeps the selection, which a post's editor offers to add ("Add N
// selected"); the gallery starts again with nothing selected.
function onKeyDown (ev) {
  const action = escapeAction(ev, { selecting: sel.isSelectMode, viewerOpen: modal.isOpen })
  if (!action) return
  ev.preventDefault()
  if (action === 'blur') ev.target.blur()
  else sel.exitSelectMode()
}

// The URL query is the single source of truth for filters. Apply it on
// mount and on any query change (filter bar pushes, back button, deep-link).
onMounted(() => {
  sel.clear()
  document.addEventListener('keydown', onKeyDown)
  store.applyFilterFromQuery(route.query)
})
onUnmounted(() => {
  document.removeEventListener('keydown', onKeyDown)
  sel.isSelectMode = false
})

watch(() => route.query, (q) => {
  sel.exitSelectMode()  // other pictures: the selected ids no longer apply
  store.applyFilterFromQuery(q)
})

function openImage(id) {
  // A stack opens its post: every picture, with the post's title and text.
  // A stack holding copies from other posts opens in the viewer instead,
  // stepping through the post's pictures and then the copies.
  const img = store.images.find(i => i.id === id)
  if (img?.variant_ids?.length) {
    modal.open(id, { playlistIds: img.stack_ids })
    return
  }
  if (img?.stack_ids?.length > 1 && img.post_id) {
    router.push({ query: { post_id: img.post_id } })
    return
  }
  // Walk the current gallery filter in the modal — prev/next moves
  // through exactly the filtered set the operator is viewing, not global
  // neighbours. Snapshot of the currently-loaded, filtered, ordered ids.
  modal.open(id, { playlistIds: store.images.map((i) => i.id) })
}
</script>

<style scoped>
.fc-gallery-drop { position: relative; }
.fc-gallery-drop__target {
  position: fixed; inset: 0; z-index: 900; pointer-events: none;
  display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 8px;
  font-family: 'Fraunces', Georgia, serif; font-size: 20px;
  color: rgb(var(--v-theme-on-surface));
  background: rgba(var(--v-theme-background), 0.82);
  outline: 3px dashed rgb(var(--v-theme-accent)); outline-offset: -16px;
}
.fc-describe-wait {
  margin: 0 0 12px;
  font-size: 13px;
  color: rgb(var(--v-theme-on-surface-variant));
}
.fc-gallery-layout {
  display: flex;
  gap: 16px;
  align-items: flex-start;
}
.fc-gallery-layout__main { flex: 1; min-width: 0; }
.fc-gallery-layout__sidebar { flex-shrink: 0; }

@media (max-width: 900px) {
  .fc-gallery-layout { flex-direction: column-reverse; }
  .fc-gallery-layout__sidebar { width: 100%; max-height: 200px; }
}
/* Phones: the year/month timeline strip eats vertical space and reads poorly
   as a horizontal band — drop it; the gallery scroll is the primary nav here. */
@media (max-width: 600px) {
  .fc-gallery-layout__sidebar { display: none; }
}
</style>
