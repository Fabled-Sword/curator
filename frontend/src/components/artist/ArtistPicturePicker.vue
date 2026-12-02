<template>
  <!-- Pick one of an artist's pictures for its profile (the banner or the
       avatar). Newest first, loading more as the list scrolls. Videos aren't
       offered, and a picture kept from viewers is shown but can't be picked:
       a profile never shows one to a viewer. -->
  <v-dialog
    :model-value="modelValue" max-width="760" scrollable
    @update:model-value="emit('update:modelValue', $event)"
  >
    <v-card>
      <v-card-title>{{ title }}</v-card-title>
      <v-card-text class="fc-picker__body">
        <v-alert v-if="error" type="warning" variant="tonal" density="compact" class="mb-3">
          {{ error }}
        </v-alert>
        <div class="fc-picker__grid">
          <button
            v-for="img in stills" :key="img.id" type="button" class="fc-picker__pic"
            :class="{
              'fc-picker__pic--on': img.id === current,
              'fc-picker__pic--kept': img.kept_from_viewers,
            }"
            :disabled="img.kept_from_viewers"
            :title="img.kept_from_viewers ? 'Kept from viewers' : ''"
            :aria-label="img.kept_from_viewers ? 'Kept from viewers' : `Use picture ${img.id}`"
            @click="pick(img)"
          >
            <img :src="img.thumbnail_url" alt="" loading="lazy" />
            <v-icon v-if="img.kept_from_viewers" class="fc-picker__badge" size="18">mdi-eye-off-outline</v-icon>
          </button>
        </div>
        <p v-if="empty" class="fc-picker__none">No pictures to choose from.</p>
        <div ref="moreEl" class="fc-picker__more">
          <v-progress-circular v-if="loading" indeterminate color="accent" size="24" />
        </div>
      </v-card-text>
      <v-card-actions>
        <v-spacer />
        <v-btn variant="text" @click="emit('update:modelValue', false)">Cancel</v-btn>
      </v-card-actions>
    </v-card>
  </v-dialog>
</template>

<script setup>
import { computed, ref, watch } from 'vue'

import { useCursorList } from '../../composables/useCursorList.js'
import { useInfiniteScroll } from '../../composables/useInfiniteScroll.js'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  slug: { type: String, required: true },
  title: { type: String, default: 'Choose a picture' },
  // The picture chosen now, outlined in the grid.
  current: { type: Number, default: null },
})
const emit = defineEmits(['update:modelValue', 'pick'])

const list = useCursorList(`/api/artist/${encodeURIComponent(props.slug)}/images`, {
  itemsKey: 'images',
})
const moreEl = ref(null)

const stills = computed(() => list.items.value.filter((img) => (img.mime || '').startsWith('image/')))
const loading = computed(() => list.loading.value)
const error = computed(() => list.error.value)
// Every page read and none of them a still picture (an artist of videos).
const empty = computed(() => !list.loading.value && !list.hasMore.value
  && !list.error.value && !stills.value.length)

function loadMore () {
  if (props.modelValue && list.hasMore.value) list.loadMore()
}

function pick (img) {
  if (img.kept_from_viewers) return
  emit('pick', img)
  emit('update:modelValue', false)
}

// Each opening starts from the newest pictures.
watch(() => props.modelValue, (open) => { if (open) list.reset() })

useInfiniteScroll(moreEl, loadMore)
</script>

<style scoped>
.fc-picker__body { min-height: 240px; }
.fc-picker__grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(120px, 1fr));
  gap: 6px;
}
.fc-picker__pic {
  position: relative;
  padding: 0; border: 2px solid transparent; border-radius: 6px; overflow: hidden;
  aspect-ratio: 1;
  background: rgb(var(--v-theme-surface-light));
  cursor: pointer;
}
.fc-picker__pic img { display: block; width: 100%; height: 100%; object-fit: cover; }
.fc-picker__pic:focus-visible { outline: 2px solid rgb(var(--v-theme-accent)); outline-offset: 1px; }
.fc-picker__pic--on { border-color: rgb(var(--v-theme-accent)); }
.fc-picker__pic--kept { cursor: not-allowed; }
.fc-picker__pic--kept img { opacity: 0.35; }
.fc-picker__badge { position: absolute; top: 6px; right: 6px; }
.fc-picker__none { color: rgb(var(--v-theme-on-surface-variant)); }
.fc-picker__more { display: flex; justify-content: center; padding: 16px; min-height: 24px; }
</style>
