<template>
  <!-- What viewers can see (Settings › People): every artist, collection and
       post with a release, by name, with who it is released to and from
       when. A row opens the item. -->
  <v-dialog
    :model-value="modelValue" max-width="560" scrollable
    @update:model-value="emit('update:modelValue', $event)"
  >
    <v-card>
      <v-card-title>What viewers can see</v-card-title>
      <v-card-text class="fc-releases">
        <v-progress-linear v-if="!summary" indeterminate />
        <template v-else>
          <p v-if="!total" class="fc-muted text-body-2">
            Nothing is released yet. Release an artist from its page, a collection from its
            Share menu, or a post from its editor.
          </p>
          <template v-for="s in sections" :key="s.key">
            <template v-if="s.items.length">
              <v-list-subheader class="px-0">{{ s.title }} · {{ s.items.length.toLocaleString() }}</v-list-subheader>
              <v-list density="compact" class="py-0">
                <v-list-item
                  v-for="item in s.items" :key="item.id" :title="item.name"
                  :subtitle="releaseLine(item.releases)" :prepend-icon="s.icon"
                  :to="s.to(item)" @click="emit('update:modelValue', false)"
                >
                  <template v-if="scheduledOnly(item)" #append>
                    <v-chip size="x-small" color="info" variant="tonal">Scheduled</v-chip>
                  </template>
                </v-list-item>
              </v-list>
            </template>
          </template>
          <p v-if="summary.kept_pictures" class="fc-muted text-body-2 mt-3">
            {{ keptLine }}
          </p>
        </template>
      </v-card-text>
      <v-card-actions>
        <v-spacer />
        <v-btn variant="text" @click="emit('update:modelValue', false)">Close</v-btn>
      </v-card-actions>
    </v-card>
  </v-dialog>
</template>

<script setup>
import { computed } from 'vue'

import { releaseLine } from '../../utils/releases.js'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  // GET /api/people/releases, or null while it loads.
  summary: { type: Object, default: null },
})
const emit = defineEmits(['update:modelValue'])

const sections = computed(() => [
  {
    key: 'artists', title: 'Artists', icon: 'mdi-palette-outline',
    items: props.summary?.artists || [],
    to: (a) => ({ name: 'artist', params: { slug: a.slug } }),
  },
  {
    key: 'collections', title: 'Collections', icon: 'mdi-folder-multiple-image',
    items: props.summary?.collections || [],
    to: (c) => ({ name: 'gallery', query: { collection_id: c.id } }),
  },
  {
    key: 'posts', title: 'Posts', icon: 'mdi-post-outline',
    items: props.summary?.posts || [],
    to: (p) => ({ name: 'post-edit', params: { id: p.id } }),
  },
])
const total = computed(() => sections.value.reduce((n, s) => n + s.items.length, 0))

// Every release of it opens later: nobody sees it yet.
function scheduledOnly (item) {
  const now = Date.now()
  return item.releases.every((r) => new Date(r.available_from).getTime() > now)
}

const keptLine = computed(() => {
  const n = props.summary.kept_pictures
  return `${n.toLocaleString()} picture${n === 1 ? ' is' : 's are'} kept from viewers, `
    + 'whatever releases they are in.'
})
</script>

<style scoped>
.fc-releases { max-height: 70vh; }
</style>
