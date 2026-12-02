<template>
  <div class="fc-facets">
    <v-progress-linear
      v-if="store.facetsLoading" indeterminate color="accent"
      class="fc-facets__bar" height="2"
    />

    <div class="fc-facets__group">
      <span class="fc-facets__label">Platform</span>
      <div class="fc-facets__chips">
        <v-chip
          v-for="p in platformOptions" :key="p.key"
          size="small" label
          :variant="p.key === store.filter.platform ? 'flat' : 'tonal'"
          :color="p.key === store.filter.platform ? 'accent' : undefined"
          @click="selectPlatform(p.key)"
        >{{ p.label }}<span class="fc-facets__count">{{ p.count }}</span></v-chip>
        <span v-if="!platformOptions.length" class="fc-facets__empty">none</span>
      </div>
    </div>

    <div class="fc-facets__group">
      <span class="fc-facets__label">Curation</span>
      <div class="fc-facets__chips">
        <v-chip
          size="small" label
          :variant="store.filter.untagged ? 'flat' : 'tonal'"
          :color="store.filter.untagged ? 'accent' : undefined"
          @click="toggleFlag('untagged')"
        >Untagged<span class="fc-facets__count">{{ facetCount('untagged') }}</span></v-chip>
        <v-chip
          size="small" label
          :variant="store.filter.no_artist ? 'flat' : 'tonal'"
          :color="store.filter.no_artist ? 'accent' : undefined"
          @click="toggleFlag('no_artist')"
        >No artist<span class="fc-facets__count">{{ facetCount('no_artist') }}</span></v-chip>
        <!-- Reveal presentation chrome (banner / editor screenshot) the gallery
             hides by default. A browse-mode toggle, not a count. -->
        <v-chip
          size="small" label
          :variant="store.filter.include_hidden ? 'flat' : 'tonal'"
          :color="store.filter.include_hidden ? 'accent' : undefined"
          title="Show hidden — reveal banners / editor screenshots the gallery sets aside by default"
          @click="toggleFlag('include_hidden')"
        >Show hidden</v-chip>
      </div>
    </div>

    <div class="fc-facets__group">
      <span class="fc-facets__label">Date</span>
      <v-text-field
        type="date" density="compact" hide-details variant="outlined"
        :model-value="store.filter.date_from" :min="dateMin" :max="dateMax"
        class="fc-facets__date"
        @update:model-value="setDate('date_from', $event)"
      />
      <span class="fc-facets__dash">–</span>
      <v-text-field
        type="date" density="compact" hide-details variant="outlined"
        :model-value="store.filter.date_to" :min="dateMin" :max="dateMax"
        class="fc-facets__date"
        @update:model-value="setDate('date_to', $event)"
      />
    </div>

    <!-- Tags that turn up in these results far more than across the library.
         Click one to narrow to it; its minus button excludes it instead. -->
    <div v-if="relatedEligible" class="fc-facets__group fc-facets__group--wide">
      <span class="fc-facets__label">Often with this</span>
      <div class="fc-facets__chips">
        <v-chip
          v-for="t in related" :key="t.id"
          size="small" label variant="tonal"
          :color="tagStore.colorFor(t.kind)"
          :prepend-icon="tagStore.iconFor(t.kind)"
          closable close-icon="mdi-minus-circle-outline"
          :close-label="`Exclude ${t.name}`"
          :title="`Show only pictures tagged ${t.name}`"
          @click="includeTag(t)"
          @click:close="excludeTag(t)"
        >{{ t.name }}<span class="fc-facets__count">{{ t.count.toLocaleString() }}</span></v-chip>
        <span v-if="store.relatedTags && !related.length" class="fc-facets__empty">
          no tag stands out in these results
        </span>
        <span v-if="store.relatedTags?.sampled" class="fc-facets__empty">
          counted over the newest {{ store.relatedTags.counted.toLocaleString() }} matches
        </span>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, watch } from 'vue'
import { useRouter } from 'vue-router'
import { cloneFilter, filterToQuery, useGalleryStore } from '../../stores/gallery.js'
import { useTagStore } from '../../stores/tags.js'

// Mirrors backend gallery_service.UNSOURCED_PLATFORM — the sentinel that
// selects filesystem-imported content (the null/"no platform" bucket).
const UNSOURCED = '__unsourced__'

const store = useGalleryStore()
const router = useRouter()

const platformOptions = computed(() =>
  (store.facets?.platforms || []).map((p) => ({
    key: p.value === null ? UNSOURCED : p.value,
    label: p.value === null ? 'No platform' : p.value,
    count: p.count,
  }))
)

function facetCount(flag) {
  const v = store.facets?.[flag]
  return v == null ? '–' : v
}

const dateMin = computed(() => (store.facets?.date_min || '').slice(0, 10) || undefined)
const dateMax = computed(() => (store.facets?.date_max || '').slice(0, 10) || undefined)

// Single write path, shared format with the bar: clone → patch → URL. The
// route watcher in GalleryView reloads the store (and our filter-watch below
// refetches the facet counts for the new scope).
function pushPatch(patch) {
  const n = cloneFilter(store.filter)
  Object.assign(n, patch)
  router.push({ name: 'gallery', query: filterToQuery(n) })
}

function selectPlatform(key) {
  // Single-select, click-active-to-clear (the platform param is one value).
  pushPatch({ platform: store.filter.platform === key ? null : key })
}
function toggleFlag(name) {
  pushPatch({ [name]: !store.filter[name] })
}
function setDate(field, val) {
  pushPatch({ [field]: val || null })
}

// Related tags need a filter to compare against the library, and a set of
// results rather than a ranking: none for the whole library, a description
// or similar-pictures search, or the untagged view.
const tagStore = useTagStore()
const relatedEligible = computed(() => {
  const f = store.filter
  if (f.describe || f.similar_to || f.untagged) return false
  return !!(f.tag_ids.length || f.tag_or.length || f.tag_exclude.length || f.artist_id
    || f.media_type || f.platform || f.no_artist || f.date_from || f.date_to || f.collection_id)
})
const related = computed(() => store.relatedTags?.tags || [])

function includeTag(t) {
  store.noteTagLabel(t.id, t.name)
  pushPatch({ tag_ids: [...store.filter.tag_ids, t.id] })
}
function excludeTag(t) {
  store.noteTagLabel(t.id, t.name)
  pushPatch({ tag_exclude: [...store.filter.tag_exclude, t.id] })
}

function refresh() {
  store.loadFacets()
  if (relatedEligible.value) store.loadRelatedTags()
}

// Fetch when the panel opens; refetch (debounced) whenever the active filter
// changes so the live counts track the current scope. Never fires on scroll —
// the panel is the only caller of loadFacets and loadRelatedTags.
onMounted(refresh)

let debounce = null
watch(() => store.filter, () => {
  if (debounce) clearTimeout(debounce)
  debounce = setTimeout(refresh, 250)
})
onBeforeUnmount(() => { if (debounce) clearTimeout(debounce) })
</script>

<style scoped>
.fc-facets {
  position: relative;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 16px;
  padding: 4px 12px 12px;
}
.fc-facets__bar { position: absolute; top: 0; left: 0; right: 0; }
.fc-facets__group { display: flex; align-items: center; gap: 8px; }
/* The related-tags row can hold twenty chips; it takes its own full line. */
.fc-facets__group--wide { flex-basis: 100%; align-items: flex-start; }
.fc-facets__group--wide .fc-facets__label { padding-top: 5px; white-space: nowrap; }
.fc-facets__label {
  font-size: 0.7rem; text-transform: uppercase; letter-spacing: 0.06em;
  color: rgb(var(--v-theme-on-surface-variant));
}
.fc-facets__chips { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
/* The count rides inside the chip as a dimmer trailing number. */
.fc-facets__count {
  margin-left: 6px;
  opacity: 0.7;
  font-variant-numeric: tabular-nums;
  font-size: 0.78em;
}
.fc-facets__empty { color: rgb(var(--v-theme-on-surface-variant)); font-size: 0.8rem; }
.fc-facets__date { max-width: 160px; }
.fc-facets__dash { color: rgb(var(--v-theme-on-surface-variant)); }

/* Phones: let each facet group wrap and the side-by-side date inputs grow to
   full width so they don't overflow a ~360px viewport. */
@media (max-width: 480px) {
  .fc-facets__group { flex-wrap: wrap; }
  .fc-facets__date { max-width: none; flex: 1 1 9rem; }
}
</style>
