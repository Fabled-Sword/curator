<template>
  <!-- The guided setup an admin sees after the first account is made.
       Each step is the Settings card that does the job, so what is set here
       is the same setting found later in Settings. Any step can be skipped;
       finishing or skipping the rest ends the guide for good. -->
  <v-container class="fc-welcome">
    <h1 class="fc-welcome__title">Set up Fabled Curator</h1>
    <p class="fc-muted mb-4">
      A few things to set before your library fills up. Skip anything; it's all in Settings later.
    </p>

    <ol class="fc-welcome__steps" aria-label="Setup steps">
      <li
        v-for="(s, i) in STEPS" :key="s.key"
        :class="{ 'fc-welcome__step--on': i === step, 'fc-welcome__step--past': i < step }"
      >
        <button type="button" class="fc-welcome__step" @click="step = i">
          <span class="fc-welcome__num">{{ i + 1 }}</span>{{ s.title }}
        </button>
      </li>
    </ol>

    <v-window v-model="step" class="mt-4">
      <v-window-item :value="0">
        <p class="text-body-2 mb-3">
          Curator imports the files that land in this folder. Point it where your
          downloader or other tools save art, and switch on watching to import new
          files as they arrive. The link check says whether imports share disk
          space with the folder (hard links) or need a second copy.
        </p>
        <ImportFolderCard />
      </v-window-item>

      <v-window-item :value="1">
        <p class="text-body-2 mb-3">
          Tag suggestions and similar-picture search need each picture embedded.
          Without a GPU agent, Curator does it on this server's CPU. With one, the
          agent does it faster and also finds characters.
        </p>
        <div class="fc-welcome__stack">
          <MLBackfillCard :open="true" />
          <GpuAgentCard :open="true" />
        </div>
      </v-window-item>

      <v-window-item :value="2">
        <p class="text-body-2 mb-3">
          Backups go to an S3 bucket you choose. Until one is set, the database
          is only backed up on this server.
        </p>
        <BackupDestinationCard :open="true" />
      </v-window-item>

      <v-window-item :value="3">
        <v-card>
          <v-card-text>
            <p class="text-body-1 mb-3">You're set.</p>
            <v-list density="comfortable">
              <v-list-item
                prepend-icon="mdi-account-plus-outline" title="Invite people"
                subtitle="Settings › People makes invite links for viewers and editors"
                :to="{ name: 'settings', query: { tab: 'people' } }" @click="finish(false)"
              />
              <v-list-item
                prepend-icon="mdi-cog-outline" title="Everything else"
                subtitle="Import filters, maintenance, workers and more are in Settings"
                :to="{ name: 'settings' }" @click="finish(false)"
              />
            </v-list>
          </v-card-text>
        </v-card>
      </v-window-item>
    </v-window>

    <div class="fc-welcome__actions">
      <v-btn v-if="step > 0" variant="text" @click="step -= 1">Back</v-btn>
      <v-btn v-if="!last" variant="text" class="fc-muted" :loading="busy" @click="finish()">
        Skip the rest
      </v-btn>
      <v-spacer />
      <v-btn v-if="!last" color="accent" variant="flat" @click="step += 1">Next</v-btn>
      <v-btn v-else color="accent" variant="flat" :loading="busy" @click="finish()">
        Go to the gallery
      </v-btn>
    </div>
  </v-container>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'

import BackupDestinationCard from '../components/settings/BackupDestinationCard.vue'
import GpuAgentCard from '../components/settings/GpuAgentCard.vue'
import ImportFolderCard from '../components/settings/ImportFolderCard.vue'
import MLBackfillCard from '../components/settings/MLBackfillCard.vue'
import { FRONT_DOOR } from '../router.js'
import { useAuthStore } from '../stores/auth.js'
import { toast } from '../utils/toast.js'

const STEPS = [
  { key: 'import', title: 'Import folder' },
  { key: 'ml', title: 'Machine learning' },
  { key: 'backup', title: 'Backups' },
  { key: 'done', title: 'Done' },
]

const auth = useAuthStore()
const router = useRouter()
const step = ref(0)
const busy = ref(false)
const last = computed(() => step.value === STEPS.length - 1)

onMounted(() => { document.title = 'Set up — Fabled Curator' })

// End the guide. `go`: leave for the gallery; false when a link already
// navigates elsewhere.
async function finish (go = true) {
  busy.value = true
  try {
    await auth.finishGuide()
    if (go) router.replace(FRONT_DOOR)
  } catch (e) {
    toast({ text: e?.message || 'Could not save that the setup is done.', type: 'warning' })
  } finally {
    busy.value = false
  }
}
</script>

<style scoped>
.fc-welcome { max-width: 860px; }
.fc-welcome__title {
  font-family: 'Fraunces', Georgia, serif;
  font-size: 26px; font-weight: 500; margin: 8px 0 4px;
}
.fc-welcome__steps {
  list-style: none; padding: 0; margin: 0;
  display: flex; flex-wrap: wrap; gap: 8px;
}
.fc-welcome__step {
  display: inline-flex; align-items: center; gap: 8px;
  padding: 6px 12px; border-radius: 999px;
  border: 1px solid rgba(var(--v-theme-on-surface), 0.16);
  color: rgb(var(--v-theme-on-surface-variant));
  font-size: 14px;
}
.fc-welcome__step:focus-visible { outline: 2px solid rgb(var(--v-theme-accent)); outline-offset: 2px; }
.fc-welcome__num {
  display: inline-grid; place-items: center;
  width: 20px; height: 20px; border-radius: 50%;
  background: rgba(var(--v-theme-on-surface), 0.08);
  font-size: 12px;
}
.fc-welcome__step--on .fc-welcome__step {
  border-color: rgb(var(--v-theme-accent));
  color: rgb(var(--v-theme-on-surface));
}
.fc-welcome__step--on .fc-welcome__num,
.fc-welcome__step--past .fc-welcome__num {
  background: rgb(var(--v-theme-accent));
  color: rgb(var(--v-theme-on-accent));
}
.fc-welcome__stack { display: grid; gap: 16px; }
.fc-welcome__actions {
  display: flex; align-items: center; gap: 8px; margin-top: 20px;
}
</style>
