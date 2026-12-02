<template>
  <!-- Settings › People: who has an account, what each can do, the
       groups art can be released to, what viewers can see, and invites for
       new ones. One row per
       account: its role at the end, the rest in its menu. Below them, how many
       reverse proxies are trusted. -->
  <div class="fc-people">
    <v-card>
      <v-card-title>Accounts</v-card-title>
      <v-card-text>
        <v-alert v-if="store.error" type="error" variant="tonal" density="compact">
          {{ store.error }}
        </v-alert>
        <v-progress-linear v-else-if="!store.loaded" indeterminate />
        <v-list v-else density="comfortable" class="fc-people__list">
          <v-list-item
            v-for="a in store.accounts" :key="a.id"
            :class="{ 'fc-people__off': a.disabled }"
          >
            <template #prepend>
              <v-icon :color="a.disabled ? undefined : 'accent'">
                {{ a.disabled ? 'mdi-account-cancel-outline' : 'mdi-account-outline' }}
              </v-icon>
            </template>
            <v-list-item-title>
              {{ a.username }}<span v-if="a.id === auth.account?.id" class="fc-muted"> · you</span>
            </v-list-item-title>
            <v-list-item-subtitle>{{ lineFor(a) }}</v-list-item-subtitle>
            <template #append>
              <v-select
                :model-value="a.role" :items="roleItems" density="compact" variant="outlined"
                hide-details class="fc-people__role" :aria-label="`Role of ${a.username}`"
                :disabled="busy === a.id"
                @update:model-value="(role) => change(a, { role })"
              />
              <KebabMenu :label="`More for ${a.username}`">
                <v-list-subheader>Tagging</v-list-subheader>
                <v-list-item
                  v-for="t in taggingItems" :key="String(t.value)"
                  :title="t.title" :active="a.can_tag === t.value"
                  @click="change(a, { can_tag: t.value })"
                />
                <template v-if="store.groups.length">
                  <v-divider />
                  <v-list-subheader>Groups</v-list-subheader>
                  <v-list-item
                    v-for="grp in store.groups" :key="grp.id" :title="grp.name"
                    :prepend-icon="grp.member_ids.includes(a.id)
                      ? 'mdi-checkbox-marked-outline' : 'mdi-checkbox-blank-outline'"
                    @click="toggleMember(grp, a)"
                  />
                </template>
                <v-divider />
                <v-list-item
                  prepend-icon="mdi-form-textbox-password" title="Set a new password"
                  @click="resetting = a"
                />
                <v-list-item
                  v-if="a.id !== auth.account?.id"
                  :prepend-icon="a.disabled ? 'mdi-account-check-outline' : 'mdi-account-cancel-outline'"
                  :title="a.disabled ? 'Let them sign in again' : 'Stop them signing in'"
                  @click="change(a, { disabled: !a.disabled })"
                />
              </KebabMenu>
            </template>
          </v-list-item>
        </v-list>
      </v-card-text>
    </v-card>

    <v-card class="mt-4">
      <v-card-title class="d-flex align-center">
        Groups
        <v-btn
          class="ml-auto" color="accent" variant="tonal" size="small"
          prepend-icon="mdi-account-multiple-plus-outline" @click="openGroup(null)"
        >New group</v-btn>
      </v-card-title>
      <v-card-text>
        <v-list v-if="store.groups.length" density="comfortable">
          <v-list-item
            v-for="grp in store.groups" :key="grp.id" :title="grp.name"
            :subtitle="membersLine(grp)" prepend-icon="mdi-account-group-outline"
            append-icon="mdi-chevron-right" @click="openGroup(grp)"
          />
        </v-list>
        <p v-else class="fc-muted text-body-2">
          No groups yet. A group is who you release art to ahead of every viewer.
        </p>
      </v-card-text>
    </v-card>

    <v-card class="mt-4">
      <v-card-title>Releases</v-card-title>
      <v-card-text>
        <v-list density="comfortable">
          <v-list-item
            prepend-icon="mdi-eye-outline" title="What viewers can see"
            :subtitle="releasesLine" append-icon="mdi-chevron-right"
            @click="openReleases"
          />
        </v-list>
      </v-card-text>
    </v-card>

    <v-card class="mt-4">
      <v-card-title class="d-flex align-center">
        Invites
        <v-btn
          class="ml-auto" color="accent" variant="tonal" size="small"
          prepend-icon="mdi-account-plus-outline" @click="inviting = true"
        >Invite someone</v-btn>
      </v-card-title>
      <v-card-text>
        <v-list v-if="store.invites.length" density="comfortable">
          <v-list-item v-for="i in store.invites" :key="i.id">
            <template #prepend><v-icon>mdi-email-outline</v-icon></template>
            <v-list-item-title>{{ ROLE_LABELS[i.role] }} invite</v-list-item-title>
            <v-list-item-subtitle>
              {{ inviteLine(i) }}
            </v-list-item-subtitle>
            <template #append>
              <v-btn
                variant="text" size="small" :aria-label="`Withdraw the ${ROLE_LABELS[i.role]} invite`"
                @click="withdraw(i)"
              >Withdraw</v-btn>
            </template>
          </v-list-item>
        </v-list>
        <p v-else class="fc-muted text-body-2">No invites are waiting to be used.</p>
      </v-card-text>
    </v-card>

    <v-card class="mt-4">
      <v-card-title>Sign-in</v-card-title>
      <v-card-text>
        <v-list density="comfortable">
          <v-list-item>
            <template #prepend>
              <v-icon :color="proxyMismatch ? 'warning' : undefined">
                {{ proxyMismatch ? 'mdi-alert-outline' : 'mdi-server-network-outline' }}
              </v-icon>
            </template>
            <v-list-item-title>Reverse proxies in front of Curator</v-list-item-title>
            <v-list-item-subtitle>{{ proxyLine }}</v-list-item-subtitle>
            <template #append>
              <v-select
                :model-value="store.proxies?.trusted_proxy_hops" :items="hopItems"
                density="compact" variant="outlined" hide-details class="fc-people__role"
                aria-label="Reverse proxies in front of Curator"
                :disabled="!store.proxies" :loading="savingHops"
                @update:model-value="setHops"
              />
            </template>
          </v-list-item>
        </v-list>
      </v-card-text>
    </v-card>

    <InviteDialog v-model="inviting" />
    <GroupDialog v-model="groupOpen" :group="editingGroup" />
    <ViewerReleasesDialog v-model="releasesOpen" :summary="releases" />
    <ChangePasswordDialog
      :model-value="!!resetting" :account-id="resetting?.id ?? null"
      :username="resetting?.username || ''"
      @update:model-value="(open) => { if (!open) resetting = null }"
    />
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'

import { useApi } from '../../composables/useApi.js'
import { useSettingSave } from '../../composables/useSettingSave.js'
import { ROLE_LABELS, useAuthStore } from '../../stores/auth.js'
import { usePeopleStore } from '../../stores/people.js'
import { formatDateTime, formatLocalDate, formatRelative } from '../../utils/date.js'
import { toast } from '../../utils/toast.js'
import ChangePasswordDialog from '../ChangePasswordDialog.vue'
import KebabMenu from '../common/KebabMenu.vue'
import GroupDialog from './GroupDialog.vue'
import InviteDialog from './InviteDialog.vue'
import ViewerReleasesDialog from './ViewerReleasesDialog.vue'

const api = useApi()
const store = usePeopleStore()
const auth = useAuthStore()

const roleItems = Object.entries(ROLE_LABELS).map(([value, title]) => ({ value, title }))
// can_tag: null lets the role decide (editors and admins tag, viewers don't).
const taggingItems = [
  { value: null, title: 'As the role allows' },
  { value: true, title: 'Can tag' },
  { value: false, title: "Can't tag" },
]

const busy = ref(null)
const inviting = ref(false)
const resetting = ref(null)
const groupOpen = ref(false)
const editingGroup = ref(null)

// What viewers can see (GET /api/people/releases), read when the page opens
// and again each time the list is opened, since releases change elsewhere.
const releases = ref(null)
const releasesOpen = ref(false)

async function loadReleases () {
  try {
    releases.value = await api.get('/api/people/releases')
  } catch (e) {
    toast({ text: `Could not read the releases: ${e?.message || e}`, type: 'warning' })
  }
}

function openReleases () {
  releasesOpen.value = true
  loadReleases()
}

function counted (n, one, many) {
  return n ? `${n.toLocaleString()} ${n === 1 ? one : many}` : ''
}

const releasesLine = computed(() => {
  const r = releases.value
  if (!r) return 'Who each artist, collection and post is released to'
  const parts = [
    counted(r.artists.length, 'artist', 'artists'),
    counted(r.collections.length, 'collection', 'collections'),
    counted(r.posts.length, 'post', 'posts'),
  ].filter(Boolean)
  if (!parts.length) return 'Nothing is released yet'
  const kept = counted(r.kept_pictures, 'picture kept', 'pictures kept')
  return `${parts.join(' · ')} released${kept ? ` · ${kept}` : ''}`
})

function openGroup (grp) {
  editingGroup.value = grp
  groupOpen.value = true
}

const usernames = computed(() => new Map(store.accounts.map((a) => [a.id, a.username])))

function membersLine (grp) {
  const n = grp.member_ids.length
  if (!n) return 'Nobody yet'
  const names = grp.member_ids.map((id) => usernames.value.get(id)).filter(Boolean)
  const shown = names.slice(0, 3).join(', ')
  const more = names.length > 3 ? ` and ${names.length - 3} more` : ''
  return `${n} ${n === 1 ? 'person' : 'people'}: ${shown}${more}`
}

// The names of the groups with these ids, joined, or '' for none.
function groupNames (ids) {
  return store.groups.filter((grp) => ids.includes(grp.id)).map((grp) => grp.name).join(', ')
}

function inviteLine (i) {
  const joins = groupNames(i.group_ids)
  return `Made ${formatLocalDate(i.created_at)} · works until ${formatDateTime(i.expires_at)}`
    + (joins ? ` · joins ${joins}` : '')
}

async function toggleMember (grp, a) {
  const ids = grp.member_ids.includes(a.id)
    ? grp.member_ids.filter((id) => id !== a.id)
    : [...grp.member_ids, a.id]
  try {
    await store.setGroupMembers(grp.id, ids)
  } catch (e) {
    toast({ text: e?.body?.detail || e?.message || 'Could not change the group.', type: 'warning' })
  }
}

// The trusted proxy count picks which X-Forwarded-For entry is the client's
// address (what the failed-sign-in limit counts) and whether X-Forwarded-Proto
// is believed (the Secure cookie and HSTS). 0 believes neither header.
const hopItems = computed(() => {
  const max = store.proxies?.max_proxy_hops ?? 5
  return Array.from({ length: max + 1 }, (_, n) => ({ value: n, title: n === 0 ? 'None' : String(n) }))
})
const proxyMismatch = computed(() => {
  const p = store.proxies
  return !!p && p.this_request.proxies !== p.trusted_proxy_hops
})
const proxyLine = computed(() => {
  const p = store.proxies
  if (!p) return 'Which forwarded address and scheme Curator believes'
  const n = p.this_request.proxies
  const road = n === 0 ? 'This page came straight to Curator'
    : `This page came through ${n} ${n === 1 ? 'proxy' : 'proxies'}`
  return `${road} · Curator sees you at ${p.this_request.address}`
})

const { busy: savingHops, save: saveProxies } = useSettingSave(store.patchProxies)
const setHops = (hops) => saveProxies({ trusted_proxy_hops: hops })

function lineFor (a) {
  const parts = []
  if (a.disabled) parts.push("Can't sign in")
  if (a.can_tag === true && a.role === 'viewer') parts.push('can tag')
  if (a.can_tag === false && a.role !== 'viewer') parts.push("can't tag")
  const inGroups = groupNames(store.groups.filter((grp) => grp.member_ids.includes(a.id))
    .map((grp) => grp.id))
  if (inGroups) parts.push(`in ${inGroups}`)
  parts.push(a.last_signed_in_at
    ? `signed in ${formatRelative(a.last_signed_in_at)}`
    : 'never signed in')
  const line = parts.join(' · ')
  return line.charAt(0).toUpperCase() + line.slice(1)
}

async function change (a, changes) {
  busy.value = a.id
  try {
    await store.update(a.id, changes)
    // Your own role changed: what this page offers follows it.
    if (a.id === auth.account?.id) await auth.load()
  } catch (e) {
    toast({ text: e?.body?.detail || e?.message || 'Could not change the account.', type: 'warning' })
  } finally {
    busy.value = null
  }
}

async function withdraw (i) {
  try {
    await store.revokeInvite(i.id)
  } catch (e) {
    toast({ text: e?.message || 'Could not withdraw the invite.', type: 'warning' })
  }
}

onMounted(() => {
  store.load()
  store.loadProxies().catch(() => {})
  loadReleases()
})
</script>

<style scoped>
.fc-people { max-width: 760px; margin: 0 auto; }
.fc-people__role { width: 130px; margin-right: 4px; }
.fc-people__off { opacity: 0.6; }
</style>
