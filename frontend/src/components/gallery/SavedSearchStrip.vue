<template>
  <!-- Saved searches at the top of the gallery: a chip for each pinned one,
       with how many pictures it matches and how many arrived since it was
       last opened, and a menu listing every saved search to open, pin,
       reorder, rename or delete. Each account sees only its own. Hidden
       until something has been saved; saving is the Save button in the
       filter bar. -->
  <nav v-if="saved.items.length" class="fc-saved-strip" aria-label="Saved searches">
    <v-chip
      v-for="s in saved.pinned" :key="s.id"
      size="small" :variant="isCurrent(s) ? 'flat' : 'tonal'"
      :color="isCurrent(s) ? 'accent' : undefined"
      prepend-icon="mdi-bookmark-outline"
      :aria-label="chipLabel(s)"
      @click="open(s)"
    >
      {{ s.name }}
      <span v-if="s.count != null" class="fc-saved-strip__count">{{ s.count.toLocaleString() }}</span>
      <span v-if="s.new" class="fc-saved-strip__new">+{{ s.new.toLocaleString() }} new</span>
    </v-chip>

    <v-menu location="bottom start">
      <template #activator="{ props: menu }">
        <v-btn
          v-bind="menu" size="small" variant="text"
          prepend-icon="mdi-bookmark-multiple-outline"
        >{{ saved.pinned.length ? 'All saved' : `Saved searches (${saved.items.length})` }}</v-btn>
      </template>
      <v-list density="compact" min-width="340" max-width="480">
        <v-list-item
          v-for="(s, i) in saved.items" :key="s.id"
          :title="s.name" :subtitle="countLine(s)"
          @click="open(s)"
        >
          <template #append>
            <v-btn
              size="x-small" variant="text"
              :icon="s.pinned ? 'mdi-pin' : 'mdi-pin-outline'"
              :aria-label="s.pinned ? `Unpin ${s.name}` : `Pin ${s.name} to the top of the gallery`"
              @click.stop="togglePin(s)"
            />
            <v-btn
              size="x-small" variant="text" icon="mdi-arrow-up"
              :disabled="i === 0" :aria-label="`Move ${s.name} earlier`"
              @click.stop="move(s, -1)"
            />
            <v-btn
              size="x-small" variant="text" icon="mdi-arrow-down"
              :disabled="i === saved.items.length - 1" :aria-label="`Move ${s.name} later`"
              @click.stop="move(s, +1)"
            />
            <v-btn
              size="x-small" variant="text" icon="mdi-pencil-outline"
              :aria-label="`Rename or delete ${s.name}`"
              @click.stop="edit(s)"
            />
          </template>
        </v-list-item>
      </v-list>
    </v-menu>

    <SavedSearchDialog v-model="editing" :search="editTarget" />
  </nav>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'

import { filterToQuery, useGalleryStore } from '../../stores/gallery.js'
import { sameQuery, useSavedSearchesStore } from '../../stores/savedSearches.js'
import { toast } from '../../utils/toast.js'
import SavedSearchDialog from './SavedSearchDialog.vue'

const saved = useSavedSearchesStore()
const gallery = useGalleryStore()
const router = useRouter()
const editing = ref(false)
const editTarget = ref(null)

// Counts are worked out when the gallery opens, so they are current then.
onMounted(async () => {
  try {
    await saved.load()
  } catch (e) {
    toast({ text: `Could not load saved searches: ${e.message}`, type: 'error' })
  }
})

function isCurrent (s) {
  return sameQuery(s.query, filterToQuery(gallery.filter))
}

function countLine (s) {
  if (s.count == null) return 'ranked by match'
  const pics = `${s.count.toLocaleString()} picture${s.count === 1 ? '' : 's'}`
  return s.new ? `${pics}, ${s.new.toLocaleString()} new` : pics
}

function chipLabel (s) {
  return `Open saved search ${s.name}: ${countLine(s)}`
}

async function open (s) {
  router.push({ name: 'gallery', query: s.query })
  try {
    await saved.opened(s.id)
  } catch { /* the new count stays as it was; opening still worked */ }
}

async function togglePin (s) {
  try {
    await saved.update(s.id, { pinned: !s.pinned })
  } catch (e) {
    toast({ text: `Could not change the pin: ${e.message}`, type: 'error' })
  }
}

async function move (s, delta) {
  try {
    await saved.move(s.id, delta)
  } catch (e) {
    toast({ text: `Could not reorder: ${e.message}`, type: 'error' })
  }
}

function edit (s) {
  editTarget.value = s
  editing.value = true
}
</script>

<style scoped>
.fc-saved-strip {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  margin-bottom: 8px;
}
.fc-saved-strip__count {
  margin-left: 6px;
  opacity: 0.7;
  font-variant-numeric: tabular-nums;
}
.fc-saved-strip__new {
  margin-left: 6px;
  font-weight: 600;
  color: rgb(var(--v-theme-accent));
}
</style>
