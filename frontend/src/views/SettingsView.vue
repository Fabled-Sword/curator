<template>
  <!-- Settings, grouped by what you came to do: check it is running (Status),
       look after the pictures (Library), change how it behaves (Features),
       the GPU and models, backups, and people. A centered, width-capped column
       keeps the long pages readable. -->
  <v-container class="pt-2 pb-6 fc-settings">
    <!-- Sticky tabs: the long pages would otherwise push the tab strip out of
         the viewport, forcing a scroll to the top just to change tab. AppShell's TopNav is 64px sticky, so the
         tab strip lives directly under it. The .fc-chrome-continues fade
         continues the nav's gradient across the strip. -->
    <v-tabs
      v-model="tab" color="accent" class="mb-4 fc-chrome-continues"
      style="position: sticky; top: var(--fc-nav-h, 64px); z-index: 4;"
    >
      <v-tab v-for="t in SETTINGS_TABS" :key="t.value" :value="t.value">{{ t.title }}</v-tab>
    </v-tabs>

    <v-window v-model="tab">
      <!-- Is everything running, and what is it doing. -->
      <v-window-item value="status">
        <StatusPanel @open-models="tab = 'models'" />
      </v-window-item>
      <!-- How art gets in, and keeping what is there tidy and whole. -->
      <v-window-item value="library">
        <LibraryPanel />
      </v-window-item>
      <!-- How Curator behaves: search, tagging, posts, sharing. -->
      <v-window-item value="features">
        <FeaturesPanel />
      </v-window-item>
      <!-- The embedding model and the GPU agent. -->
      <v-window-item value="models">
        <ModelsPanel />
      </v-window-item>
      <v-window-item value="backups">
        <BackupsPanel />
      </v-window-item>
      <!-- Accounts and invites. -->
      <v-window-item value="people">
        <PeoplePanel />
      </v-window-item>
    </v-window>

    <!-- Which build is this? With no version image tags the
         instance's own report is the only answer, so it is shown rather than
         hidden. The instinct to treat it as information disclosure does not
         survive contact: the JS bundle and asset hashes fingerprint the build
         anyway, and "I'm on 2026.08.28.1249" is the single most useful line in
         a bug report.

         Channel sits BESIDE the version, never inside it — a
         `-dev` suffix would read as a 0 segment to a version comparator
         and make every dev build compare equal. -->
    <div v-if="system.buildLoaded" class="text-caption text-medium-emphasis text-center mt-8">
      Fabled Curator {{ system.buildVersion || 'unknown' }}
      <span v-if="system.buildChannel"> · {{ system.buildChannel }}</span>
    </div>
  </v-container>
</template>

<script setup>
import { onMounted, onUnmounted, watch } from 'vue'

import BackupsPanel from '../components/settings/BackupsPanel.vue'
import FeaturesPanel from '../components/settings/FeaturesPanel.vue'
import LibraryPanel from '../components/settings/LibraryPanel.vue'
import ModelsPanel from '../components/settings/ModelsPanel.vue'
import PeoplePanel from '../components/settings/PeoplePanel.vue'
import StatusPanel from '../components/settings/StatusPanel.vue'
import { useTabQuery } from '../composables/useTabQuery.js'
import { SETTINGS_TABS } from '../settingsTabs.js'
import { useMLStore } from '../stores/ml.js'
import { useSystemStore } from '../stores/system.js'

// ?tab= sync (the same composable Browse/Subscriptions use) so a tab can be
// linked to: the health dot beside the brand opens ?tab=status. Links to the
// tabs Settings had before are moved to their new tab by the router.
const { tab } = useTabQuery(SETTINGS_TABS.map((t) => t.value), 'status')
const system = useSystemStore()
const mlStore = useMLStore()

let pollId = null

function startPolling() {
  if (pollId) return
  system.refreshStats()
  pollId = setInterval(() => {
    if (!document.hidden) system.refreshStats()
  }, 5000)
}

function stopPolling() {
  if (pollId) { clearInterval(pollId); pollId = null }
}

onMounted(startPolling)
onUnmounted(stopPolling)

// Features and GPU & models are built from the ML settings.
watch(tab, (t) => {
  if (t === 'features' || t === 'models') mlStore.loadSettings()
}, { immediate: true })
</script>

<style scoped>
/* Centered, capped measure for the whole Settings surface (tabs + panels). */
.fc-settings {
  max-width: 1140px;
}
</style>
