<template>
  <!-- Pick a post by title, or type a title and pick "New post" to start one.
       Emits the chosen post (made first when it is new). Lists the posts
       changed most recently, narrowed by what is typed. -->
  <v-autocomplete
    v-model="model" v-model:search="search"
    :items="items" item-title="title" item-value="key"
    :loading="loading || making"
    :placeholder="placeholder" :aria-label="placeholder"
    density="compact" variant="outlined" hide-details no-filter
    prepend-inner-icon="mdi-post-outline"
    @update:model-value="onPick" @update:focused="(f) => f && !found.length && find()"
  >
    <template #item="{ props: itemProps, item }">
      <v-list-item v-bind="itemProps" :title="item.raw.title">
        <template #prepend>
          <v-icon size="small">{{ item.raw.isNew ? 'mdi-plus' : 'mdi-post-outline' }}</v-icon>
        </template>
        <template #subtitle>{{ item.raw.subtitle }}</template>
      </v-list-item>
    </template>
    <template #no-data>
      <div class="px-4 py-2 text-caption">Type a title to start a post.</div>
    </template>
  </v-autocomplete>
</template>

<script setup>
import { computed, ref, watch } from 'vue'

import { useApi } from '../../composables/useApi.js'
import { postStatusLine, useReleasePostsStore } from '../../stores/releasePosts.js'
import { formatLocalDate } from '../../utils/date.js'
import { toast } from '../../utils/toast.js'

const MAX_TITLE = 200

defineProps({ placeholder: { type: String, default: 'Add to a post…' } })
const emit = defineEmits(['pick'])

const api = useApi()
const store = useReleasePostsStore()
const model = ref(null)
const search = ref('')
const found = ref([])
const loading = ref(false)
const making = ref(false)
let asked = 0
let timer = null

async function find () {
  const ticket = ++asked
  loading.value = true
  try {
    const q = (search.value || '').trim()
    const body = await api.get('/api/posts', { params: q ? { q } : {} })
    if (ticket === asked) found.value = body.posts
  } catch (e) {
    if (ticket === asked) found.value = []
  } finally {
    if (ticket === asked) loading.value = false
  }
}

// Typing waits a moment before asking, so each key doesn't send a request.
watch(search, () => {
  clearTimeout(timer)
  timer = setTimeout(find, 250)
})

const items = computed(() => {
  const typed = (search.value || '').trim().replace(/\s+/g, ' ').slice(0, MAX_TITLE)
  const list = found.value.map((p) => ({
    key: `p${p.id}`, id: p.id, title: p.title,
    subtitle: `${postStatusLine(p, formatLocalDate)} · ${p.image_count.toLocaleString()} pictures`,
  }))
  if (typed && !found.value.some((p) => p.title.toLowerCase() === typed.toLowerCase())) {
    list.push({ key: 'new', title: typed, isNew: true, subtitle: 'new post' })
  }
  return list
})

async function onPick (key) {
  const item = items.value.find((i) => i.key === key)
  model.value = null
  search.value = ''
  if (!item) return
  if (!item.isNew) {
    emit('pick', found.value.find((p) => p.id === item.id))
    return
  }
  making.value = true
  try {
    emit('pick', await store.create({ title: item.title }))
  } catch (e) {
    toast({ text: `Could not start the post: ${e.message}`, type: 'error' })
  } finally {
    making.value = false
  }
}
</script>
