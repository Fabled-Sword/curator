<template>
  <!-- Find a picture you already have. Opened by dropping a file on the
       gallery or from "Find a picture" in the filter bar. Leads with the
       verdict, then the same file, its near copies, and the closest-looking
       pictures; each opens large. -->
  <v-dialog v-model="store.open" max-width="760" scrollable>
    <v-card>
      <v-card-title class="d-flex align-center">
        <span>Find a picture</span>
        <v-spacer />
        <v-btn icon="mdi-close" variant="text" size="small" aria-label="Close" @click="store.open = false" />
      </v-card-title>
      <v-card-text>
        <div
          class="fc-find__drop" :class="{ 'is-over': over }"
          @dragover.prevent="over = true" @dragleave="over = false" @drop.prevent="onDrop"
        >
          <img v-if="store.preview" :src="store.preview" alt="" class="fc-find__preview" />
          <div class="fc-find__droptext">
            <template v-if="store.fileName">{{ store.fileName }}</template>
            <template v-else>Drop a picture here, or</template>
            <v-btn size="small" variant="tonal" class="ml-2" @click="picker.click()">
              {{ store.fileName ? 'Another…' : 'Choose a file' }}
            </v-btn>
            <input
              ref="picker" type="file" accept="image/*" hidden
              data-testid="find-picture-input" @change="onPick"
            />
          </div>
        </div>

        <div v-if="store.loading" class="fc-find__wait">
          <v-progress-circular indeterminate size="20" color="accent" class="mr-2" />
          Looking through the library… The first look after a quiet spell
          also loads the search model, which can take up to a minute.
        </div>
        <v-alert v-else-if="store.error" type="error" variant="tonal" density="compact" class="mt-3">
          {{ store.error }}
        </v-alert>

        <template v-else-if="r">
          <p class="fc-find__verdict" data-testid="find-verdict">{{ lookupVerdict(r) }}</p>

          <section v-if="r.exact.length" class="fc-find__section">
            <h3 class="fc-find__heading">The same file</h3>
            <div class="fc-find__grid">
              <button
                v-for="p in r.exact" :key="p.id" type="button" class="fc-find__tile"
                :title="`Open picture ${p.id}`" @click="openPicture(p.id, r.exact)"
              ><img :src="p.thumbnail_url" alt="" loading="lazy" /></button>
            </div>
          </section>

          <section v-if="r.near.length" class="fc-find__section">
            <h3 class="fc-find__heading">Near copies</h3>
            <div class="fc-find__grid">
              <button
                v-for="p in r.near" :key="p.id" type="button" class="fc-find__tile"
                :title="`Open picture ${p.id}`" @click="openPicture(p.id, r.near)"
              >
                <img :src="p.thumbnail_url" alt="" loading="lazy" />
                <span class="fc-find__caption">
                  {{ nearness(p.distance) }}<template v-if="p.width"> · {{ p.width }}×{{ p.height }}</template>
                </span>
              </button>
            </div>
            <p v-if="r.file.width" class="fc-find__hint">Yours is {{ r.file.width }}×{{ r.file.height }}.</p>
          </section>

          <section class="fc-find__section">
            <h3 class="fc-find__heading">Looks like</h3>
            <div v-if="r.looks_like?.length" class="fc-find__grid">
              <button
                v-for="p in r.looks_like" :key="p.id" type="button" class="fc-find__tile"
                :title="`Open picture ${p.id}`" @click="openPicture(p.id, r.looks_like)"
              ><img :src="p.thumbnail_url" alt="" loading="lazy" /></button>
            </div>
            <p v-else-if="r.looks_like" class="fc-find__hint">Nothing else looks like it.</p>
            <p v-else class="fc-find__hint">
              Not available: {{ r.looks_like_unavailable }}.
            </p>
          </section>
        </template>
      </v-card-text>
    </v-card>
  </v-dialog>
</template>

<script setup>
import { computed, ref } from 'vue'

import { useModalStore } from '../../stores/modal.js'
import { lookupVerdict, nearness, usePictureLookupStore } from '../../stores/pictureLookup.js'

const store = usePictureLookupStore()
const modal = useModalStore()
const picker = ref(null)
const over = ref(false)
const r = computed(() => store.result)

function onPick (e) {
  const file = e.target.files?.[0]
  if (file) store.find(file)
  e.target.value = ''
}

function onDrop (e) {
  over.value = false
  const file = e.dataTransfer?.files?.[0]
  if (file) store.find(file)
}

// The viewer opens over the gallery; the answer stays for when the dialog
// is opened again.
function openPicture (id, list) {
  store.open = false
  modal.open(id, { playlistIds: list.map((p) => p.id) })
}
</script>

<style scoped>
.fc-find__drop {
  display: flex; align-items: center; gap: 12px; padding: 12px;
  border: 2px dashed rgb(var(--v-theme-surface-light)); border-radius: 8px;
}
.fc-find__drop.is-over { border-color: rgb(var(--v-theme-accent)); }
.fc-find__preview { width: 72px; height: 72px; object-fit: cover; border-radius: 6px; }
.fc-find__droptext { font-size: 14px; color: rgb(var(--v-theme-on-surface-variant)); overflow-wrap: anywhere; }
.fc-find__wait {
  display: flex; align-items: center; margin-top: 16px;
  font-size: 13px; color: rgb(var(--v-theme-on-surface-variant));
}
.fc-find__verdict {
  font-family: 'Fraunces', Georgia, serif; font-size: 18px; font-weight: 600; margin: 16px 0 8px;
}
.fc-find__section { margin-top: 12px; }
.fc-find__heading { font-size: 14px; font-weight: 600; margin: 0 0 6px; }
.fc-find__hint { font-size: 13px; color: rgb(var(--v-theme-on-surface-variant)); margin: 4px 0 0; }
.fc-find__grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(110px, 1fr)); gap: 6px; }
.fc-find__tile {
  position: relative; padding: 0; border: 0; border-radius: 6px; overflow: hidden;
  aspect-ratio: 1; cursor: pointer; background: rgb(var(--v-theme-surface-light));
}
.fc-find__tile:focus-visible { outline: 2px solid rgb(var(--v-theme-accent)); outline-offset: 2px; }
.fc-find__tile img { width: 100%; height: 100%; object-fit: cover; display: block; }
.fc-find__caption {
  position: absolute; left: 0; right: 0; bottom: 0; padding: 1px 4px;
  font-size: 11px; text-align: left;
  background: rgba(var(--v-theme-background), 0.8); color: rgb(var(--v-theme-on-surface));
}
</style>
