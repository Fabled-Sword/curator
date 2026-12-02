<template>
  <article class="fc-sprop">
    <header class="fc-sprop__head">
      <v-text-field
        v-model="name"
        class="fc-sprop__name"
        density="compact" variant="underlined" hide-details
        :aria-label="`Name for the series from ${proposal.artist_name}`"
      />
      <span class="fc-sprop__artist">{{ proposal.artist_name }}</span>
      <span class="fc-sprop__counts">
        {{ chosen.length }} of {{ order.length }} posts · {{ pageCount }} pages
      </span>
    </header>

    <ol class="fc-sprop__strip">
      <li
        v-for="(p, i) in order" :key="p.post_id"
        class="fc-sprop__post" :class="{ 'is-out': !included.has(p.post_id) }"
      >
        <button
          type="button" class="fc-sprop__thumb"
          :aria-pressed="included.has(p.post_id)"
          :title="included.has(p.post_id) ? 'Leave this post out' : 'Put this post back'"
          @click="toggle(p.post_id)"
        >
          <img v-if="p.thumbnail_url" :src="p.thumbnail_url" alt="" loading="lazy" />
          <span class="fc-sprop__place">{{ placeLabel(p) }}</span>
          <span v-if="p.image_count > 1" class="fc-sprop__n">{{ p.image_count }}</span>
          <v-icon v-if="!included.has(p.post_id)" class="fc-sprop__out" size="large">
            mdi-close
          </v-icon>
        </button>
        <div class="fc-sprop__title" :title="p.title">{{ p.title }}</div>
        <div class="fc-sprop__move">
          <v-btn
            icon="mdi-chevron-left" size="x-small" variant="text" density="comfortable"
            :disabled="i === 0" aria-label="Move earlier" @click="move(i, -1)"
          />
          <v-btn
            icon="mdi-chevron-right" size="x-small" variant="text" density="comfortable"
            :disabled="i === order.length - 1" aria-label="Move later" @click="move(i, 1)"
          />
        </div>
      </li>
    </ol>

    <footer class="fc-sprop__actions">
      <v-btn
        color="accent" variant="flat" size="small" prepend-icon="mdi-book-plus"
        :disabled="!chosen.length || !name.trim()" :loading="busy"
        @click="accept"
      >Make series</v-btn>
      <v-btn size="small" variant="text" :disabled="busy" @click="$emit('dismiss')">
        Not a series
      </v-btn>
    </footer>
  </article>
</template>

<script setup>
import { computed, ref } from 'vue'

const props = defineProps({
  proposal: { type: Object, required: true },
  busy: { type: Boolean, default: false }
})
const emit = defineEmits(['accept', 'dismiss'])

const name = ref(props.proposal.name)
const order = ref([...props.proposal.posts])
const included = ref(new Set(props.proposal.posts.map(p => p.post_id)))

const chosen = computed(() => order.value.filter(p => included.value.has(p.post_id)))
const pageCount = computed(() => chosen.value.reduce((n, p) => n + p.image_count, 0))

function toggle(id) {
  const next = new Set(included.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  included.value = next
}

function move(i, step) {
  const next = [...order.value]
  const [p] = next.splice(i, 1)
  next.splice(i + step, 0, p)
  order.value = next
}

function placeLabel(p) {
  if (p.chapter != null && p.number != null) return `Ch ${p.chapter} · ${p.number}`
  if (p.chapter != null) return `Ch ${p.chapter}`
  if (p.number != null) return `#${p.number}`
  return '—'
}

function accept() {
  emit('accept', { name: name.value.trim(), postIds: chosen.value.map(p => p.post_id) })
}
</script>

<style scoped>
.fc-sprop {
  border: 1px solid rgb(var(--v-theme-surface-light));
  border-radius: 8px;
  background: rgb(var(--v-theme-surface));
  padding: 10px 12px;
  display: flex; flex-direction: column; gap: 8px;
}
.fc-sprop__head {
  display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 12px;
}
.fc-sprop__name {
  flex: 1 1 240px; min-width: 0;
  font-family: 'Fraunces', Georgia, serif; font-weight: 600;
}
.fc-sprop__artist { font-size: 13px; color: rgb(var(--v-theme-accent)); }
.fc-sprop__counts {
  font-size: 12px; font-variant-numeric: tabular-nums;
  color: rgb(var(--v-theme-on-surface-variant));
}
/* One row of the posts in reading order; scrolls sideways for a long run. */
.fc-sprop__strip {
  list-style: none; margin: 0; padding: 0 0 4px;
  display: flex; gap: 8px; overflow-x: auto;
}
.fc-sprop__post { flex: 0 0 112px; display: flex; flex-direction: column; gap: 2px; }
.fc-sprop__thumb {
  position: relative; width: 112px; aspect-ratio: 3 / 4;
  border-radius: 6px; overflow: hidden; padding: 0; border: 0; cursor: pointer;
  background: rgb(var(--v-theme-surface-light));
}
.fc-sprop__thumb:focus-visible { outline: 2px solid rgb(var(--v-theme-accent)); outline-offset: 2px; }
.fc-sprop__thumb img { width: 100%; height: 100%; object-fit: cover; display: block; }
.fc-sprop__place, .fc-sprop__n {
  position: absolute; padding: 0 6px; border-radius: 999px; font-size: 11px;
  background: rgba(var(--v-theme-background), 0.8);
  color: rgb(var(--v-theme-on-surface));
}
.fc-sprop__place { left: 4px; top: 4px; font-weight: 600; }
.fc-sprop__n { right: 4px; bottom: 4px; }
.fc-sprop__out {
  position: absolute; inset: 0; margin: auto;
  color: rgb(var(--v-theme-on-surface));
}
.fc-sprop__post.is-out .fc-sprop__thumb img { opacity: 0.25; filter: grayscale(1); }
.fc-sprop__post.is-out .fc-sprop__title { text-decoration: line-through; }
.fc-sprop__title {
  font-size: 11px; line-height: 1.3; color: rgb(var(--v-theme-on-surface-variant));
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.fc-sprop__move { display: flex; justify-content: center; }
.fc-sprop__actions { display: flex; gap: 6px; }
</style>
