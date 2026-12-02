<template>
  <!-- Posts. An editor sees every post they and the other editors wrote,
       newest change first, filtered by Drafts / Scheduled / Released, and
       starts a new one here. Anyone else sees the posts released to them,
       newest first. More load as the list scrolls. -->
  <v-container fluid class="fc-posts pt-2 pb-6">
    <div class="fc-posts__bar">
      <v-chip-group
        v-if="curates" v-model="filter" mandatory selected-class="text-accent"
        aria-label="Show posts"
      >
        <v-chip v-for="f in FILTERS" :key="f.value" :value="f.value" filter variant="outlined">
          {{ f.title }}
        </v-chip>
      </v-chip-group>
      <v-spacer />
      <v-btn
        v-if="curates" color="accent" variant="flat" prepend-icon="mdi-plus"
        :loading="creating" @click="newPost"
      >New post</v-btn>
    </div>

    <v-alert v-if="store.error" type="error" variant="tonal" class="my-4">
      Could not load posts: {{ store.error }}
      <template #append>
        <v-btn variant="text" size="small" @click="load()">Try again</v-btn>
      </template>
    </v-alert>

    <div v-else-if="store.loaded && !store.items.length" class="fc-posts__empty">
      <v-icon size="40">mdi-post-outline</v-icon>
      <p class="fc-posts__empty-title">{{ emptyTitle }}</p>
      <p v-if="curates && filter === 'all'">
        A post is a title, some words and a set of pictures. Write one with New
        post, or select pictures in the gallery and start a post from the
        selection panel. Release it to a group or to everyone signed in, now or
        from a date; until then it is a draft only editors see.
      </p>
      <p v-else-if="!curates">Posts released to you show up here.</p>
    </div>

    <div class="fc-posts__list">
      <PostCard
        v-for="p in store.items" :key="p.id" :post="p" :curates="curates"
        :to="curates ? { name: 'post-edit', params: { id: p.id } } : { name: 'post', params: { id: p.id } }"
      />
    </div>
    <div ref="moreEl" class="fc-posts__more">
      <v-progress-circular v-if="store.loading" indeterminate color="accent" size="28" />
    </div>
  </v-container>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'

import PostCard from '../components/posts/PostCard.vue'
import { useInfiniteScroll } from '../composables/useInfiniteScroll.js'
import { useAuthStore } from '../stores/auth.js'
import { useReleasePostsStore } from '../stores/releasePosts.js'
import { toast } from '../utils/toast.js'

const FILTERS = [
  { value: 'all', title: 'All' },
  { value: 'draft', title: 'Drafts' },
  { value: 'scheduled', title: 'Scheduled' },
  { value: 'released', title: 'Released' },
]

const auth = useAuthStore()
const store = useReleasePostsStore()
const router = useRouter()
const curates = computed(() => auth.can('curate'))
// 'all' or a status; the server takes no status for all.
const filter = ref('all')
const creating = ref(false)
const moreEl = ref(null)

const emptyTitle = computed(() => {
  if (!curates.value) return 'Nothing released to you yet'
  return { draft: 'No drafts', scheduled: 'Nothing scheduled', released: 'Nothing released yet' }[
    filter.value] || 'No posts yet'
})

const load = () => store.load(curates.value && filter.value !== 'all' ? filter.value : null)

useInfiniteScroll(moreEl, () => { if (store.loaded) store.loadMore() })
onMounted(load)
watch(filter, load)

async function newPost () {
  creating.value = true
  try {
    const post = await store.create({ title: 'Untitled post' })
    router.push({ name: 'post-edit', params: { id: post.id } })
  } catch (e) {
    toast({ text: `Could not start a post: ${e.message}`, type: 'error' })
  } finally {
    creating.value = false
  }
}
</script>

<style scoped>
.fc-posts { max-width: 960px; }
.fc-posts__bar { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-bottom: 12px; }
.fc-posts__list { display: flex; flex-direction: column; gap: 12px; }
.fc-posts__more { display: flex; justify-content: center; padding: 24px; min-height: 24px; }
.fc-posts__empty {
  max-width: 520px;
  margin: 48px auto;
  text-align: center;
  color: rgb(var(--v-theme-on-surface-variant));
}
.fc-posts__empty-title {
  margin: 8px 0 4px;
  font-weight: 600;
  color: rgb(var(--v-theme-on-surface));
}
</style>
