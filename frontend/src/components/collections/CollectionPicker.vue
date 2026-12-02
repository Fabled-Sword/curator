<template>
  <!-- Pick a collection by name, or type a new name and pick "New collection"
       to make it. Emits the chosen collection (made first when it is new). -->
  <v-autocomplete
    v-model="model" v-model:search="search"
    :items="items" item-title="name" item-value="key"
    :loading="store.loading || making"
    :placeholder="placeholder" :aria-label="placeholder"
    density="compact" variant="outlined" hide-details no-filter
    prepend-inner-icon="mdi-folder-heart-outline"
    @update:model-value="onPick"
  >
    <template #item="{ props: itemProps, item }">
      <v-list-item v-bind="itemProps" :title="item.raw.name" :disabled="item.raw.disabled">
        <template #prepend>
          <v-icon size="small">{{ item.raw.isNew ? 'mdi-plus' : 'mdi-folder-heart-outline' }}</v-icon>
        </template>
        <template #subtitle>{{ item.raw.subtitle }}</template>
      </v-list-item>
    </template>
    <template #no-data>
      <div class="px-4 py-2 text-caption">Type a name to make a collection.</div>
    </template>
  </v-autocomplete>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'

import { MAX_COLLECTION_NAME, useCollectionsStore } from '../../stores/collections.js'
import { toast } from '../../utils/toast.js'

const props = defineProps({
  placeholder: { type: String, default: 'Add to a collection…' },
  // Collections already holding the picture(s); shown, but not offered again.
  excludeIds: { type: Array, default: () => [] },
})
const emit = defineEmits(['pick'])

const store = useCollectionsStore()
const model = ref(null)
const search = ref('')
const making = ref(false)

onMounted(() => store.ensureLoaded())

const items = computed(() => {
  const typed = (search.value || '').trim().replace(/\s+/g, ' ').slice(0, MAX_COLLECTION_NAME)
  const needle = typed.toLowerCase()
  // Only collections the account may put pictures in: its own and those
  // shared with it to change.
  const list = store.editable
    .filter((c) => !needle || c.name.toLowerCase().includes(needle))
    .slice(0, 20)
    .map((c) => {
      const already = props.excludeIds.includes(c.id)
      return {
        key: `c${c.id}`, id: c.id, name: c.name, disabled: already,
        subtitle: already ? 'already in it' : `${c.count.toLocaleString()} pictures`,
      }
    })
  // Names are unique per owner, so only the account's own block a new one.
  const exact = store.items.some((c) => c.access === 'owner' && c.name.toLowerCase() === needle)
  if (typed && !exact) {
    list.push({ key: 'new', name: typed, isNew: true, subtitle: 'new collection' })
  }
  return list
})

async function onPick (key) {
  const item = items.value.find((i) => i.key === key)
  model.value = null
  search.value = ''
  if (!item) return
  if (!item.isNew) {
    emit('pick', store.byId[item.id])
    return
  }
  making.value = true
  try {
    emit('pick', await store.create(item.name))
  } catch (e) {
    toast({ text: `Could not make the collection: ${e.message}`, type: 'error' })
  } finally {
    making.value = false
  }
}
</script>
