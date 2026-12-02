<template>
  <!-- The artist's profile, as everyone who can see the artist reads it on
       the artist page: a banner, an avatar, a bio and links, and whether the
       artist is your own work (backend services/artist_profile.py). The
       banner and avatar are two of the artist's own pictures. -->
  <section class="fc-artist-mgmt__sec fc-profile">
    <h2 class="fc-h2">Profile</h2>

    <div class="fc-profile__pictures">
      <div class="fc-profile__picture fc-profile__picture--banner">
        <div class="fc-profile__frame fc-profile__frame--banner">
          <img v-if="bannerSrc" :src="bannerSrc" alt="" />
          <v-icon v-else size="32">mdi-image-area</v-icon>
        </div>
        <div class="fc-profile__picture-actions">
          <v-btn size="small" variant="tonal" prepend-icon="mdi-image-edit-outline" @click="picking = 'banner'">
            {{ form.banner ? 'Change banner' : 'Choose banner' }}
          </v-btn>
          <v-btn v-if="form.banner" size="small" variant="text" @click="clear('banner')">Remove</v-btn>
        </div>
      </div>
      <div class="fc-profile__picture">
        <div class="fc-profile__frame fc-profile__frame--avatar">
          <img v-if="avatarSrc" :src="avatarSrc" alt="" />
          <v-icon v-else size="32">mdi-account-circle-outline</v-icon>
        </div>
        <div class="fc-profile__picture-actions">
          <v-btn size="small" variant="tonal" prepend-icon="mdi-account-edit-outline" @click="picking = 'avatar'">
            {{ form.avatar ? 'Change avatar' : 'Choose avatar' }}
          </v-btn>
          <v-btn v-if="form.avatar" size="small" variant="text" @click="clear('avatar')">Remove</v-btn>
        </div>
      </div>
    </div>

    <v-textarea
      v-model="form.bio" label="Bio" variant="outlined" density="compact" auto-grow rows="3"
      :counter="MAX_BIO" :maxlength="MAX_BIO" class="mt-4"
      hint="Blank lines start paragraphs. **bold**, *italic* and links work." persistent-hint
    />

    <div class="fc-profile__links">
      <div class="fc-profile__links-head">
        <span class="text-subtitle-2">Links</span>
        <v-btn
          size="small" variant="text" prepend-icon="mdi-link-plus" :disabled="form.links.length >= MAX_LINKS"
          @click="addLink"
        >Add link</v-btn>
      </div>
      <p v-if="!form.links.length" class="fc-profile__none">No links. Add a shop, a social page or a Patreon.</p>
      <div v-for="(link, i) in form.links" :key="link.key" class="fc-profile__link">
        <v-text-field
          v-model="link.label" label="Name" placeholder="Shop" variant="outlined" density="compact"
          hide-details :maxlength="MAX_LABEL" class="fc-profile__label"
        />
        <v-text-field
          v-model="link.url" label="Address" placeholder="https://…" variant="outlined"
          density="compact" hide-details="auto" :rules="[urlRule]" class="fc-profile__url"
        />
        <div class="fc-profile__link-actions">
          <v-btn
            icon="mdi-arrow-up" size="small" variant="text" :disabled="i === 0"
            :aria-label="`Move ${link.label || 'link'} up`" @click="move(i, -1)"
          />
          <v-btn
            icon="mdi-arrow-down" size="small" variant="text" :disabled="i === form.links.length - 1"
            :aria-label="`Move ${link.label || 'link'} down`" @click="move(i, 1)"
          />
          <v-btn
            icon="mdi-close" size="small" variant="text"
            :aria-label="`Remove ${link.label || 'link'}`" @click="form.links.splice(i, 1)"
          />
        </div>
      </div>
    </div>

    <v-list density="compact" class="py-0 mt-2">
      <v-list-item
        prepend-icon="mdi-palette-outline" title="Your own work"
        subtitle="Badged, and listed first for viewers" @click="form.ownWork = !form.ownWork"
      >
        <template #append>
          <v-switch
            v-model="form.ownWork" color="accent" hide-details density="compact"
            aria-label="Your own work" @click.stop
          />
        </template>
      </v-list-item>
    </v-list>

    <v-alert v-if="error" type="warning" variant="tonal" density="compact" class="mt-3">{{ error }}</v-alert>
    <div class="d-flex justify-end mt-3">
      <v-btn color="accent" variant="tonal" :loading="saving" :disabled="!dirty || !valid" @click="save">
        Save
      </v-btn>
    </div>

    <ArtistPicturePicker
      :model-value="!!picking" :slug="overview.slug"
      :title="picking === 'banner' ? 'Choose a banner' : 'Choose an avatar'"
      :current="picking ? form[picking]?.id : null"
      @update:model-value="(v) => { if (!v) picking = null }"
      @pick="(img) => { form[picking] = { id: img.id, src: img.thumbnail_url } }"
    />
  </section>
</template>

<script setup>
import { computed, reactive, ref, watch } from 'vue'

import { useApi } from '../../composables/useApi.js'
import { useArtistStore } from '../../stores/artist.js'
import { toast } from '../../utils/toast.js'
import ArtistPicturePicker from './ArtistPicturePicker.vue'

// backend services/artist_profile.py
const MAX_BIO = 4000
const MAX_LINKS = 10
const MAX_LABEL = 40
const MAX_URL = 500

// Server error codes, said for a person.
const ERRORS = {
  bad_link_url: 'Each link needs an address starting with http:// or https://.',
  too_many_links: `A profile has up to ${MAX_LINKS} links.`,
  link_label_too_long: `A link's name is up to ${MAX_LABEL} characters.`,
  bio_too_long: `The bio is up to ${MAX_BIO.toLocaleString()} characters.`,
  not_this_artists_picture: 'That picture belongs to another artist now. Choose again.',
  not_a_still_picture: 'Choose a picture, not a video.',
  kept_from_viewers: 'That picture is kept from viewers, so it can’t be on the profile.',
}

const props = defineProps({ overview: { type: Object, required: true } })

const api = useApi()
const artistStore = useArtistStore()
const form = reactive({ bio: '', links: [], banner: null, avatar: null, ownWork: false })
const saved = ref(null)
const saving = ref(false)
const error = ref('')
// 'banner' or 'avatar' while the picker is open for it.
const picking = ref(null)
let nextKey = 0

const bannerSrc = computed(() => form.banner?.src || null)
const avatarSrc = computed(() => form.avatar?.src || null)

function isUrl (value) {
  const url = (value || '').trim()
  return url.length <= MAX_URL && /^https?:\/\/[^\s/]+\S*$/i.test(url)
}
const urlRule = (value) => isUrl(value) || 'An address starting with http:// or https://'
const valid = computed(() => form.links.every((link) => isUrl(link.url)))

const body = () => ({
  bio: form.bio,
  links: form.links.map(({ label, url }) => ({ label, url: url.trim() })),
  banner_image_id: form.banner?.id ?? null,
  avatar_image_id: form.avatar?.id ?? null,
  own_work: form.ownWork,
})
const dirty = computed(() => saved.value !== null && JSON.stringify(body()) !== saved.value)

// The profile as the server has it, with each chosen picture shown through
// its profile address until another one is picked.
function take (profile) {
  form.bio = profile.bio || ''
  form.links = (profile.links || []).map((link) => ({ ...link, key: nextKey++ }))
  form.banner = profile.banner_image_id ? { id: profile.banner_image_id, src: profile.banner_url } : null
  form.avatar = profile.avatar_image_id ? { id: profile.avatar_image_id, src: profile.avatar_url } : null
  form.ownWork = !!profile.own_work
  saved.value = JSON.stringify(body())
}

watch(() => props.overview.profile, (profile) => { if (profile) take(profile) }, { immediate: true })

function addLink () {
  form.links.push({ label: '', url: '', key: nextKey++ })
}

function move (i, by) {
  const [link] = form.links.splice(i, 1)
  form.links.splice(i + by, 0, link)
}

function clear (which) {
  form[which] = null
}

async function save () {
  saving.value = true
  error.value = ''
  try {
    const profile = await api.put(`/api/artists/${props.overview.id}/profile`, { body: body() })
    if (artistStore.overview?.id === props.overview.id) artistStore.overview.profile = profile
    take(profile)
    toast({ text: 'Profile saved', type: 'success' })
  } catch (e) {
    const code = e?.body?.error
    error.value = ERRORS[code] || code || e.message
  } finally {
    saving.value = false
  }
}
</script>

<style scoped>
.fc-profile__pictures { display: flex; flex-wrap: wrap; gap: 16px; align-items: flex-start; }
.fc-profile__picture { display: flex; flex-direction: column; gap: 8px; }
.fc-profile__picture--banner { flex: 1 1 320px; }
.fc-profile__picture-actions { display: flex; gap: 4px; flex-wrap: wrap; }
.fc-profile__frame {
  display: flex; align-items: center; justify-content: center;
  overflow: hidden;
  background: rgb(var(--v-theme-surface-light));
  color: rgb(var(--v-theme-on-surface-variant));
}
.fc-profile__frame img { width: 100%; height: 100%; object-fit: cover; display: block; }
.fc-profile__frame--banner { aspect-ratio: 4 / 1; border-radius: 6px; }
.fc-profile__frame--avatar { width: 96px; height: 96px; border-radius: 50%; }
.fc-profile__links { margin-top: 16px; }
.fc-profile__links-head { display: flex; align-items: center; justify-content: space-between; }
.fc-profile__none { margin: 4px 0 0; font-size: 0.85rem; color: rgb(var(--v-theme-on-surface-variant)); }
.fc-profile__link { display: flex; flex-wrap: wrap; gap: 8px; align-items: flex-start; margin-top: 8px; }
.fc-profile__label { flex: 0 1 160px; }
.fc-profile__url { flex: 1 1 240px; }
.fc-profile__link-actions { display: flex; }
</style>
