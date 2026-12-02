<template>
  <!-- A character's page: who it is (name, fandom, how many pictures and who
       tagged them), the pictures character matching compares new ones
       against, and the artists who draw it. -->
  <div v-if="store.loading && !c" class="fc-char__loading">
    <v-progress-circular indeterminate color="accent" size="36" />
  </div>

  <v-container v-else-if="store.notFound" class="pt-2 pb-6">
    <v-alert type="warning" variant="tonal">Character not found.</v-alert>
  </v-container>

  <v-container v-else-if="store.error" class="pt-2 pb-6">
    <v-alert type="error" variant="tonal">{{ store.error }}</v-alert>
  </v-container>

  <v-container v-else-if="c" class="pt-4 pb-8 fc-char">
    <header class="fc-char__head">
      <div>
        <h1 class="fc-char__name">{{ c.name }}</h1>
        <div class="fc-char__meta">
          <span v-if="c.fandom" class="fc-char__fandom">{{ c.fandom.name }}</span>
          <span>
            <strong>{{ c.counts.total }}</strong> {{ c.counts.total === 1 ? 'picture' : 'pictures' }}
          </span>
          <span title="Tagged by hand, accepted from a suggestion, or confirmed">
            {{ c.counts.by_people }} tagged by people
          </span>
          <span
            v-if="c.counts.by_matcher"
            title="Applied by character matching or a concept head, not confirmed yet"
          >{{ c.counts.by_matcher }} by the matcher</span>
        </div>
      </div>
      <v-btn
        color="accent" variant="tonal" prepend-icon="mdi-image-multiple"
        :to="{ name: 'gallery', query: { tag_id: String(c.id) } }"
      >Open in gallery</v-btn>
    </header>

    <section class="fc-char__section">
      <h2 class="fc-char__heading">
        References <span class="fc-char__count">{{ c.references.length }}</span>
      </h2>
      <p class="fc-char__hint">
        What character matching compares new pictures with.
        <template v-if="canTag">A wrong one teaches it the wrong face: take it off with ✕.</template>
      </p>
      <ul v-if="c.references.length" class="fc-char__refs">
        <li v-for="r in c.references" :key="r.id" class="fc-char__ref">
          <button
            type="button" class="fc-char__tile" :style="tileStyle(r)"
            :title="`Open the picture (${r.kind === 'head' ? 'head' : 'figure'})`"
            @click="open(r.image_id)"
          >
            <img
              :src="r.thumbnail_url" alt="" loading="lazy"
              :class="{ 'is-cropped': cropOf(r) }" :style="imgStyle(r)"
            />
          </button>
          <span class="fc-char__kind">{{ r.kind === 'head' ? 'head' : 'figure' }}</span>
          <v-btn
            v-if="canTag"
            class="fc-char__not" icon="mdi-close" size="x-small" variant="flat"
            density="comfortable" :loading="removing === r.image_id"
            :aria-label="`Not ${c.name}: take the tag off this picture`"
            :title="`Not ${c.name}`"
            @click="notThis(r.image_id)"
          />
        </li>
      </ul>
      <p v-else class="fc-char__empty">
        No references yet. They come from pictures a person tagged with
        {{ c.name }} and no other character, once the GPU agent has found the
        figures in them.
      </p>
    </section>

    <section class="fc-char__section">
      <h2 class="fc-char__heading">
        Drawn by <span class="fc-char__count">{{ c.artists.length + c.more_artists }}</span>
      </h2>
      <v-list v-if="c.artists.length" density="compact" class="fc-char__artists">
        <v-list-item
          v-for="a in c.artists" :key="a.id"
          :to="{ name: 'gallery', query: { tag_id: String(c.id), artist_id: String(a.id) } }"
          :title="a.name" prepend-icon="mdi-palette"
        >
          <template #append>
            <span class="fc-char__n">{{ a.count }}</span>
          </template>
        </v-list-item>
      </v-list>
      <p v-if="c.more_artists" class="fc-char__hint">and {{ c.more_artists }} more</p>
      <p v-if="c.unattributed" class="fc-char__hint">
        {{ c.unattributed }} {{ c.unattributed === 1 ? 'picture has' : 'pictures have' }} no artist.
      </p>
      <p v-if="!c.artists.length && !c.unattributed" class="fc-char__empty">No pictures yet.</p>
    </section>
  </v-container>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'

import { useAuthStore } from '../stores/auth.js'
import { useCharacterPageStore } from '../stores/characterPage.js'
import { useModalStore } from '../stores/modal.js'
import { cropOf, imgStyle, tileStyle } from '../utils/figureCrop.js'
import { toast } from '../utils/toast.js'

const route = useRoute()
const store = useCharacterPageStore()
const auth = useAuthStore()
const modal = useModalStore()

const c = computed(() => store.character)
const canTag = computed(() => auth.can('tag'))
const removing = ref(null)

watch(() => route.params.id, (id) => {
  if (id) store.load(id)
}, { immediate: true })

watch(c, (char) => {
  if (char) document.title = `${char.name} · FabledCurator`
})

// Opens the picture large; next and previous walk the references.
function open (imageId) {
  modal.open(imageId, { playlistIds: c.value.references.map((r) => r.image_id) })
}

async function notThis (imageId) {
  removing.value = imageId
  try {
    await store.notThis(imageId)
    toast({ text: `Took ${c.value.name} off that picture`, type: 'success' })
  } catch (e) {
    toast({ text: `Could not take the tag off: ${e.message}`, type: 'error' })
  } finally {
    removing.value = null
  }
}
</script>

<style scoped>
.fc-char__loading { display: flex; justify-content: center; padding: 64px; }
.fc-char__head {
  display: flex; flex-wrap: wrap; align-items: flex-end; justify-content: space-between;
  gap: 12px 24px; margin-bottom: 24px;
}
.fc-char__name {
  font-family: 'Fraunces', Georgia, serif; font-size: 28px; font-weight: 600; margin: 0;
}
.fc-char__meta {
  display: flex; flex-wrap: wrap; gap: 4px 16px; margin-top: 4px;
  font-size: 14px; color: rgb(var(--v-theme-on-surface-variant));
}
.fc-char__fandom { color: rgb(var(--v-theme-accent)); }
.fc-char__section { margin-bottom: 32px; }
.fc-char__heading {
  font-family: 'Fraunces', Georgia, serif; font-size: 17px; font-weight: 600; margin: 0 0 4px;
}
.fc-char__count {
  font-family: 'JetBrains Mono', monospace; font-size: 13px; font-weight: 600;
  margin-left: 6px; color: rgb(var(--v-theme-accent));
}
.fc-char__hint, .fc-char__empty {
  font-size: 13px; color: rgb(var(--v-theme-on-surface-variant)); margin: 0 0 12px;
}
/* The references as one wrapping row of figure-shaped tiles of one height. */
.fc-char__refs {
  list-style: none; margin: 0; padding: 0;
  display: flex; flex-wrap: wrap; gap: 6px;
}
.fc-char__ref { position: relative; height: 150px; }
.fc-char__tile {
  position: relative; display: block; height: 100%;
  overflow: hidden; padding: 0; border: 0; cursor: pointer; border-radius: 6px;
  background: rgb(var(--v-theme-surface-light));
}
.fc-char__tile:focus-visible { outline: 2px solid rgb(var(--v-theme-accent)); outline-offset: 2px; }
.fc-char__tile img { width: 100%; height: 100%; object-fit: cover; display: block; }
.fc-char__tile img.is-cropped {
  position: absolute; left: 0; top: 0; height: auto; max-width: none; object-fit: fill;
}
.fc-char__kind {
  position: absolute; left: 4px; bottom: 4px; pointer-events: none;
  padding: 0 5px; border-radius: 4px; font-size: 11px;
  background: rgba(var(--v-theme-background), 0.75);
  color: rgb(var(--v-theme-on-surface-variant));
}
.fc-char__not {
  position: absolute; right: 4px; top: 4px;
  background: rgba(var(--v-theme-background), 0.75) !important;
}
.fc-char__artists { max-width: 520px; background: transparent; }
.fc-char__n {
  font-family: 'JetBrains Mono', monospace; font-size: 13px;
  color: rgb(var(--v-theme-on-surface-variant));
}
</style>
