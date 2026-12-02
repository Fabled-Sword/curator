<template>
  <v-container fluid class="pt-2 pb-6">
    <div class="fc-unnamed__head">
      <h2 class="fc-unnamed__heading">
        Unnamed characters
        <span class="fc-unnamed__count">{{ store.total }}</span>
      </h2>
      <span class="fc-unnamed__hint">
        Untick a picture that isn't this character, then name the rest.
        {{ store.batchSize }} at a time.
      </span>
    </div>

    <v-alert v-if="store.error" type="error" variant="tonal" closable class="my-2">
      {{ store.error }}
    </v-alert>
    <div
      v-else-if="!store.loading && store.proposals.length === 0"
      class="fc-unnamed__empty"
    >
      No groups to name. Curator gathers untagged pictures that look like
      one character every night.
    </div>

    <div class="fc-unnamed__list">
      <CharacterProposalCard
        v-for="p in store.proposals" :key="p.id"
        :proposal="p" :busy="busyId === p.id"
        @name="onName(p, $event)"
        @dismiss="store.dismiss(p.id)"
        @open="(id) => openPicture(p, id)"
      />
    </div>

    <div v-if="store.loading" class="fc-unnamed__sentinel">
      <v-progress-circular indeterminate color="accent" size="28" />
    </div>
    <div v-else-if="store.hasMore" ref="moreEl" class="fc-unnamed__sentinel" />
  </v-container>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { useCharacterProposalsStore } from '../stores/characterProposals.js'
import { useModalStore } from '../stores/modal.js'
import { useInfiniteScroll } from '../composables/useInfiniteScroll.js'
import CharacterProposalCard from '../components/characters/CharacterProposalCard.vue'

const store = useCharacterProposalsStore()
const modal = useModalStore()
const busyId = ref(null)
const moreEl = ref(null)

useInfiniteScroll(moreEl, () => store.loadMore())

async function onName(p, payload) {
  busyId.value = p.id
  try {
    await store.name(p.id, payload)
  } finally {
    busyId.value = null
  }
}

// Opens the picture full size; next and previous walk the group's batch.
function openPicture(p, id) {
  modal.open(id, { playlistIds: p.batch.map(b => b.image_id) })
}

onMounted(() => store.load())
</script>

<style scoped>
.fc-unnamed__head {
  display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 16px; margin-bottom: 12px;
}
.fc-unnamed__heading {
  font-family: 'Fraunces', Georgia, serif; font-size: 17px; font-weight: 600; margin: 0;
  color: rgb(var(--v-theme-on-surface));
}
.fc-unnamed__count {
  font-family: 'JetBrains Mono', monospace; font-size: 13px; font-weight: 600;
  margin-left: 6px; color: rgb(var(--v-theme-accent));
}
.fc-unnamed__hint { font-size: 13px; color: rgb(var(--v-theme-on-surface-variant)); }
.fc-unnamed__empty {
  padding: 48px; text-align: center;
  color: rgb(var(--v-theme-on-surface-variant));
}
.fc-unnamed__list { display: flex; flex-direction: column; gap: 12px; }
.fc-unnamed__sentinel {
  display: flex; justify-content: center; padding: 32px 0; min-height: 60px;
}
</style>
