<template>
  <article class="fc-cprop">
    <header class="fc-cprop__head">
      <h3 class="fc-cprop__title">
        <template v-if="proposal.named">
          More of <span class="fc-cprop__who">{{ proposal.named.name }}</span>?
        </template>
        <template v-else-if="nearIsClose">
          Is this <span class="fc-cprop__who">{{ proposal.near.name }}</span>?
        </template>
        <template v-else>Who is this?</template>
      </h3>
      <span class="fc-cprop__counts">
        {{ kept.length }} of {{ proposal.batch.length }} kept
        <template v-if="later"> · {{ later }} more after these</template>
        · {{ proposal.n_artists }} {{ proposal.n_artists === 1 ? 'artist' : 'artists' }}
      </span>
    </header>

    <ul class="fc-cprop__grid">
      <li
        v-for="p in proposal.batch" :key="p.image_id"
        class="fc-cprop__pic" :class="{ 'is-out': out.has(p.image_id) }"
      >
        <button
          type="button" class="fc-cprop__tile" :style="tileStyle(p)"
          :aria-pressed="!out.has(p.image_id)"
          :title="out.has(p.image_id) ? 'Put this picture back' : 'Not this character: leave it out'"
          @click="toggle(p.image_id)"
        >
          <img
            :src="p.thumbnail_url" alt="" loading="lazy"
            :class="{ 'is-cropped': cropOf(p) }" :style="imgStyle(p)"
          />
          <v-icon v-if="out.has(p.image_id)" class="fc-cprop__x" size="large">mdi-close</v-icon>
        </button>
        <v-btn
          class="fc-cprop__zoom" icon="mdi-magnify-plus-outline" size="x-small"
          variant="flat" density="comfortable" aria-label="Open the picture"
          @click="$emit('open', p.image_id)"
        />
      </li>
    </ul>

    <footer class="fc-cprop__foot">
      <div v-if="offers.length" class="fc-cprop__offers">
        <!-- Offers are the image modal's own tag chip: character colour and
             icon, the name, then "→ fandom". The chosen one turns accent. -->
        <TagChip
          v-for="o in offers" :key="o.key"
          :tag="chipTag(o)" :actions="false" :selected="isChosen(o)"
          :icon="o.tagId != null ? null : 'mdi-account-plus'"
          :hint="o.tagId != null ? `Tag them ${o.name}` : `Create the character ${o.name}`"
          @navigate="choose(o)"
        ><span v-if="o.note" class="fc-cprop__note">{{ o.note }}</span></TagChip>
      </div>

      <div class="fc-cprop__name">
        <TagAutocomplete
          class="fc-cprop__picker" kind="character"
          placeholder="Search for the character, or type a new name…"
          :autofocus="false" :image-suggestions="false"
          @pick-existing="onPickExisting" @pick-new="onPickNew"
        />
        <v-btn
          color="accent" variant="flat" size="small" prepend-icon="mdi-account-check"
          :disabled="!choice || !kept.length" :loading="busy"
          @click="submit"
        >{{ submitLabel }}</v-btn>
        <!-- Closes the group: it is offered no more, and a later group of
             mostly the same pictures isn't either. -->
        <v-btn
          size="small" variant="text" prepend-icon="mdi-account-multiple-remove" :disabled="busy"
          title="These aren't one character, or not one to name: close the group and don't offer it again"
          @click="$emit('dismiss')"
        >Not one character</v-btn>
      </div>
    </footer>

    <v-dialog v-model="fandomOpen" max-width="480" @after-enter="fandomRef?.focusSearch?.()">
      <FandomPicker ref="fandomRef" @confirm="onFandom" @cancel="onFandomCancel" />
    </v-dialog>
  </article>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { tagDisplayName, useTagStore } from '../../stores/tags.js'
import { cropOf, imgStyle, tileStyle } from '../../utils/figureCrop.js'
import FandomPicker from '../modal/FandomPicker.vue'
import TagAutocomplete from '../modal/TagAutocomplete.vue'
import TagChip from '../modal/TagChip.vue'

const props = defineProps({
  proposal: { type: Object, required: true },
  busy: { type: Boolean, default: false }
})
const emit = defineEmits(['name', 'dismiss', 'open'])
const tags = useTagStore()

// A near character this close is asked about by name, and pre-chosen.
const NEAR_ASK = 0.85

const out = ref(new Set())
const kept = computed(() => props.proposal.batch.filter(p => !out.value.has(p.image_id)))
const later = computed(() => props.proposal.remaining - props.proposal.batch.length)
const nearIsClose = computed(() => (props.proposal.near?.score || 0) >= NEAR_ASK)

function toggle(id) {
  const next = new Set(out.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  out.value = next
}


// ---- choosing the name ----------------------------------------------------
// An offer is a tag the operator already has, or a new character to create.
const choice = ref(null)

// A character found or created through the search box. It joins the offers
// as a chip, already chosen.
const searched = ref(null)

const offers = computed(() => {
  const list = []
  const seen = new Set()
  const add = (o) => {
    const k = o.tagId != null ? `t${o.tagId}` : `n${o.name.toLowerCase()}`
    if (seen.has(k)) return
    seen.add(k)
    list.push({ ...o, key: k })
  }
  const tag = (t, extra) => ({ tagId: t.id, name: t.name, fandomName: t.fandom_name || null, ...extra })
  const pr = props.proposal
  if (searched.value) add({ ...searched.value, note: 'searched' })
  if (pr.named) add(tag(pr.named, { from: 'named' }))
  for (const v of pr.name_votes || []) {
    if (v.tag) {
      add(tag(v.tag, { from: 'vote', note: `tagger · ${v.pictures}` }))
    } else {
      add({
        name: tagDisplayName(v.name), from: 'vote', fandomName: v.series_hint || null,
        note: `tagger · ${v.pictures}`
      })
    }
  }
  if (pr.near) {
    add(tag(pr.near, { from: 'near', note: `looks ${Math.round(pr.near.score * 100)}%` }))
  }
  return list
})

// The offer as the tag a TagChip draws.
function chipTag(o) {
  return {
    id: o.tagId ?? -1, kind: 'character', fandom_name: o.fandomName || null,
    name: o.tagId != null ? o.name : `New: ${o.name}`
  }
}

function firstOffer() {
  const pr = props.proposal
  if (pr.named) return offers.value.find(o => o.from === 'named')
  const vote = offers.value.find(o => o.from === 'vote' && o.tagId != null)
  if (vote) return vote
  if (nearIsClose.value) return offers.value.find(o => o.tagId === pr.near.id)
  return null
}

function isChosen(o) {
  const c = choice.value
  if (!c) return false
  return o.tagId != null ? c.tagId === o.tagId : (c.tagId == null && c.name === o.name)
}

const pendingNew = ref(null)
const fandomOpen = ref(false)
const fandomRef = ref(null)

function choose(o) {
  if (o.tagId != null || o.fandomId !== undefined) {
    choice.value = { tagId: o.tagId ?? null, name: o.name, fandomId: o.fandomId ?? null, fandomName: o.fandomName ?? null }
    return
  }
  pendingNew.value = o.name
  fandomOpen.value = true
}

function onFandom(fandom) {
  fandomOpen.value = false
  choice.value = {
    tagId: null, name: pendingNew.value, fandomId: fandom ? fandom.id : null,
    fandomName: fandom ? fandom.name : null
  }
  pendingNew.value = null
}

function onFandomCancel() {
  fandomOpen.value = false
  pendingNew.value = null
}

function onPickExisting(hit) {
  searched.value = { tagId: hit.id, name: hit.name, fandomName: hit.fandom_name || null }
  choice.value = { ...searched.value }
}

function onPickNew({ name, fandom_id: fandomId }) {
  const fandom = fandomId != null ? tags.fandomCache.find(f => f.id === fandomId) : null
  // A new character is saved under the capitalised name, so the chip and
  // the Tag button show that name.
  searched.value = { tagId: null, name: tagDisplayName(name), fandomId: fandomId ?? null, fandomName: fandom ? fandom.name : null }
  choice.value = { ...searched.value }
}

const submitLabel = computed(() => {
  if (!choice.value) return `Tag ${kept.value.length}`
  return `Tag ${kept.value.length} as ${choice.value.name}`
})

function submit() {
  const c = choice.value
  if (!c || !kept.value.length) return
  emit('name', {
    tagId: c.tagId, name: c.tagId == null ? c.name : null, fandomId: c.fandomId ?? null,
    imageIds: kept.value.map(p => p.image_id),
    leftOut: [...out.value]
  })
}

// A new batch starts with every picture kept. A group already named offers
// that name for its next batch.
watch(() => props.proposal, (next, prev) => {
  out.value = new Set()
  if (!prev || next.id !== prev.id) searched.value = null
  if (next.named) {
    choice.value = { tagId: next.named.id, name: next.named.name }
  } else if (!prev || next.id !== prev.id || !choice.value) {
    const o = firstOffer()
    choice.value = o ? { tagId: o.tagId, name: o.name } : null
  }
}, { immediate: true })
</script>

<style scoped>
.fc-cprop {
  border: 1px solid rgb(var(--v-theme-surface-light));
  border-radius: 8px;
  background: rgb(var(--v-theme-surface));
  padding: 10px 12px;
  display: flex; flex-direction: column; gap: 10px;
}
.fc-cprop__head { display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 12px; }
.fc-cprop__title {
  font-family: 'Fraunces', Georgia, serif; font-size: 16px; font-weight: 600;
  margin: 0; color: rgb(var(--v-theme-on-surface));
}
.fc-cprop__who { color: rgb(var(--v-theme-accent)); }
.fc-cprop__counts {
  font-size: 12px; font-variant-numeric: tabular-nums;
  color: rgb(var(--v-theme-on-surface-variant));
}
/* The batch as one wrapping row of figure-shaped tiles of one height. */
.fc-cprop__grid {
  list-style: none; margin: 0; padding: 0;
  display: flex; flex-wrap: wrap; gap: 6px;
}
.fc-cprop__pic { position: relative; height: 150px; }
.fc-cprop__tile {
  position: relative; display: block; height: 100%;
  overflow: hidden; padding: 0; border: 0; cursor: pointer; border-radius: 6px;
  background: rgb(var(--v-theme-surface-light));
}
.fc-cprop__tile:focus-visible { outline: 2px solid rgb(var(--v-theme-accent)); outline-offset: 2px; }
.fc-cprop__tile img { width: 100%; height: 100%; object-fit: cover; display: block; }
.fc-cprop__tile img.is-cropped {
  position: absolute; left: 0; top: 0; height: auto; max-width: none; object-fit: fill;
}
.fc-cprop__x {
  position: absolute; inset: 0; margin: auto;
  color: rgb(var(--v-theme-on-surface));
}
.fc-cprop__pic.is-out .fc-cprop__tile img { opacity: 0.25; filter: grayscale(1); }
.fc-cprop__zoom {
  position: absolute; right: 4px; bottom: 4px;
  background: rgba(var(--v-theme-background), 0.7) !important;
  opacity: 0; transition: opacity 120ms ease;
}
.fc-cprop__pic:hover .fc-cprop__zoom, .fc-cprop__zoom:focus-visible { opacity: 1; }
@media (hover: none) { .fc-cprop__zoom { opacity: 1; } }
.fc-cprop__foot { display: flex; flex-direction: column; gap: 8px; }
.fc-cprop__offers { display: flex; flex-wrap: wrap; gap: 6px; }
.fc-cprop__note {
  margin-left: 6px; font-size: 11px; font-family: 'JetBrains Mono', monospace;
  opacity: 0.75;
}
.fc-cprop__name { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.fc-cprop__picker { flex: 1 1 260px; max-width: 420px; }
</style>
