<template>
  <!-- Home, where an account that doesn't curate lands. The posts
       released to it, newest release first, loading more as the list
       scrolls; beside them, the artists and collections that opened to it
       most recently. On a narrow screen those come first, as rows that
       scroll sideways. -->
  <v-container fluid class="fc-home pt-2 pb-8">
    <div v-if="nothingYet" class="fc-home__empty">
      <v-icon size="40">mdi-gift-outline</v-icon>
      <p class="fc-home__empty-title">Nothing has been released to you yet</p>
      <p>Posts, artists and collections show up here as they are released to you.</p>
    </div>

    <div v-else class="fc-home__layout">
      <aside v-if="news.artists.length || news.collections.length" class="fc-home__side">
        <section v-if="news.artists.length" aria-labelledby="fc-home-artists">
          <h2 id="fc-home-artists" class="fc-h2">New artists</h2>
          <div class="fc-home__tiles">
            <RouterLink
              v-for="a in news.artists" :key="a.id" class="fc-home__tile"
              :to="{ name: 'artist', params: { slug: a.slug } }"
            >
              <!-- The artist's avatar when its profile has one, else a picture. -->
              <img
                :src="a.avatar_url || a.cover.thumbnail_url" alt="" loading="lazy"
                class="fc-home__thumb" :class="{ 'fc-home__thumb--avatar': a.avatar_url }"
              />
              <span class="fc-home__tile-text">
                <span class="fc-home__tile-name">{{ a.name }}</span>
                <OwnWorkBadge v-if="a.own_work" class="fc-home__badge" />
                <span class="fc-home__tile-line">{{ openedLine(a) }}</span>
              </span>
            </RouterLink>
          </div>
        </section>
        <section v-if="news.collections.length" aria-labelledby="fc-home-collections">
          <h2 id="fc-home-collections" class="fc-h2">New collections</h2>
          <div class="fc-home__tiles">
            <RouterLink
              v-for="c in news.collections" :key="c.id" class="fc-home__tile"
              :to="{ name: 'gallery', query: { collection_id: c.id } }"
            >
              <img :src="c.cover.thumbnail_url" alt="" loading="lazy" class="fc-home__thumb" />
              <span class="fc-home__tile-text">
                <span class="fc-home__tile-name">{{ c.name }}</span>
                <span class="fc-home__tile-line">{{ openedLine(c) }}</span>
              </span>
            </RouterLink>
          </div>
        </section>
      </aside>

      <section class="fc-home__feed" aria-labelledby="fc-home-posts">
        <h2 id="fc-home-posts" class="fc-h2">Posts</h2>
        <v-alert v-if="posts.error" type="error" variant="tonal" class="mb-4">
          Could not load posts: {{ posts.error }}
          <template #append>
            <v-btn variant="text" size="small" @click="posts.load(null)">Try again</v-btn>
          </template>
        </v-alert>
        <p v-else-if="posts.loaded && !posts.items.length" class="fc-home__none">
          No posts have been released to you yet.
        </p>
        <div class="fc-home__posts">
          <PostFeedCard
            v-for="p in posts.items" :key="p.id" :post="p"
            :to="{ name: 'post', params: { id: p.id } }"
          />
        </div>
        <div ref="moreEl" class="fc-home__more">
          <v-progress-circular v-if="posts.loading" indeterminate color="accent" size="28" />
        </div>
      </section>
    </div>
  </v-container>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'

import OwnWorkBadge from '../components/artist/OwnWorkBadge.vue'
import PostFeedCard from '../components/posts/PostFeedCard.vue'
import { useApi } from '../composables/useApi.js'
import { useInfiniteScroll } from '../composables/useInfiniteScroll.js'
import { useReleasePostsStore } from '../stores/releasePosts.js'
import { formatLocalDate } from '../utils/date.js'
import { toast } from '../utils/toast.js'

const api = useApi()
const posts = useReleasePostsStore()
const news = ref({ artists: [], collections: [] })
const newsLoaded = ref(false)
const moreEl = ref(null)

// Nothing at all to show: no post, artist or collection is open to the account.
const nothingYet = computed(() => newsLoaded.value && posts.loaded && !posts.error
  && !posts.items.length && !news.value.artists.length && !news.value.collections.length)

function openedLine (item) {
  const n = item.count
  return `${n.toLocaleString()} picture${n === 1 ? '' : 's'} · since ${formatLocalDate(item.opened_at)}`
}

async function loadNews () {
  try {
    news.value = await api.get('/api/home')
  } catch (e) {
    toast({ text: `Could not load what's new: ${e.message}`, type: 'error' })
  } finally {
    newsLoaded.value = true
  }
}

useInfiniteScroll(moreEl, () => { if (posts.loaded) posts.loadMore() })
onMounted(() => {
  posts.load(null)
  loadNews()
})
</script>

<style scoped>
.fc-home { max-width: 1200px; }
.fc-home__layout {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 300px;
  grid-template-areas: "feed side";
  gap: 24px;
  align-items: start;
}
.fc-home__feed { grid-area: feed; min-width: 0; }
.fc-home__side {
  grid-area: side;
  position: sticky;
  top: calc(var(--fc-nav-h, 64px) + 8px);
  display: flex; flex-direction: column; gap: 20px;
}
.fc-h2 { margin: 0 0 8px; font-size: 1rem; font-weight: 600; }
.fc-home__posts { display: flex; flex-direction: column; gap: 12px; }
.fc-home__more { display: flex; justify-content: center; padding: 24px; min-height: 24px; }
.fc-home__none { color: rgb(var(--v-theme-on-surface-variant)); }
.fc-home__tiles { display: flex; flex-direction: column; gap: 4px; }
.fc-home__tile {
  display: flex; align-items: center; gap: 10px;
  padding: 6px;
  border-radius: 6px;
  color: inherit;
  text-decoration: none;
}
.fc-home__tile:hover { background: rgba(var(--v-theme-on-surface), 0.06); }
.fc-home__tile:focus-visible { outline: 2px solid rgb(var(--v-theme-accent)); outline-offset: 1px; }
.fc-home__thumb {
  flex: 0 0 auto;
  width: 48px; height: 48px;
  object-fit: cover;
  border-radius: 4px;
  background: rgb(var(--v-theme-surface-light));
}
.fc-home__thumb--avatar { border-radius: 50%; }
.fc-home__tile-text { min-width: 0; display: flex; flex-direction: column; align-items: flex-start; }
.fc-home__badge { margin: 2px 0; }
.fc-home__tile-name { max-width: 100%; font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.fc-home__tile-line { font-size: 0.8rem; color: rgb(var(--v-theme-on-surface-variant)); }
.fc-home__empty {
  max-width: 520px;
  margin: 48px auto;
  text-align: center;
  color: rgb(var(--v-theme-on-surface-variant));
}
.fc-home__empty-title {
  margin: 8px 0 4px;
  font-weight: 600;
  color: rgb(var(--v-theme-on-surface));
}
@media (max-width: 960px) {
  .fc-home__layout { grid-template-columns: minmax(0, 1fr); grid-template-areas: "side" "feed"; }
  .fc-home__side { position: static; }
  .fc-home__tiles { flex-direction: row; overflow-x: auto; gap: 8px; padding-bottom: 4px; }
  .fc-home__tile { flex: 0 0 200px; background: rgb(var(--v-theme-surface)); }
}
</style>
