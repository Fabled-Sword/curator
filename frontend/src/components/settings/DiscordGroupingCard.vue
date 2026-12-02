<template>
  <MaintenanceTile
    icon="mdi-image-multiple"
    title="Discord drop grouping"
    blurb="Group a creator's variant drop into one post FC writes itself."
  >
    <div v-if="store.settings">
      <div class="text-caption fc-muted mb-3">
        Discord is a delivery channel, not a publisher — one message isn't one
        post. When this is on, FC groups a creator's variant drop (same piece,
        different hair colour or outfit) into a single post it authors, with the
        messages' text as the body. Grouped posts are always marked as FC's own,
        and deleting one returns its messages to the feed unchanged.
      </div>

      <v-switch
        v-model="local.discord_grouping_enabled" color="accent" hide-details
        density="compact" label="Group Discord drops into posts"
        @update:model-value="onSave"
      />

      <v-row class="mt-2">
        <v-col cols="12" sm="6">
          <SettingNumberField
            v-model="local.discord_group_max_distance"
            label="Max visual distance" :min="0" :max="1" :step="0.01"
            density="comfortable" max-width="none"
            :disabled="!local.discord_grouping_enabled" @change="onSave"
          />
          <div class="text-caption fc-muted mt-1">
            0 is identical, 1 is unrelated. Lower groups less. Raising this is
            the fix when a drop comes out scattered across several posts —
            but raise it slowly: too high merges pieces that only look alike.
          </div>
        </v-col>
        <v-col cols="12" sm="6">
          <SettingNumberField
            v-model="local.discord_group_window_minutes"
            label="Drop window (minutes)" :min="1" :step="5"
            density="comfortable" max-width="none"
            :disabled="!local.discord_grouping_enabled" @change="onSave"
          />
          <div class="text-caption fc-muted mt-1">
            The quiet gap that ends a drop, measured between consecutive
            messages — so variants trickling out over an evening stay one post.
            This is the setting doing most of the work: without it, everything
            an artist ever drew of one character would collapse into one post.
          </div>
        </v-col>
      </v-row>

      <!-- E3: a grouping stays open, and these decide for how long and how
           loudly it announces that it grew. -->
      <div class="text-caption fc-muted mt-4 mb-2">
        A grouped post stays <strong>open</strong>: variants the creator adds
        later join the existing post instead of starting a new one, and its
        text grows with them.
      </div>
      <v-row>
        <v-col cols="12" sm="4">
          <SettingNumberField
            v-model="local.discord_group_close_after_hours"
            label="Stays open for (hours)" :min="1" :step="24"
            density="comfortable" max-width="none"
            :disabled="!local.discord_grouping_enabled" @change="onSave"
          />
          <div class="text-caption fc-muted mt-1">
            How long after its last addition a post still accepts new variants.
            Not the drop window above — that cuts one session into drops; this
            decides how late a follow-up can still join. Too long and the same
            character coming round again months later gets absorbed by mistake.
          </div>
        </v-col>
        <v-col cols="12" sm="4">
          <SettingNumberField
            v-model="local.discord_group_resurface_min_images"
            label="New images before it resurfaces" :min="1" :step="1"
            density="comfortable" max-width="none"
            :disabled="!local.discord_grouping_enabled" @change="onSave"
          />
          <div class="text-caption fc-muted mt-1">
            Growth smaller than this updates the post where it sits instead of
            moving it back to the top of the feed.
          </div>
        </v-col>
        <v-col cols="12" sm="4">
          <SettingNumberField
            v-model="local.discord_group_resurface_cooldown_hours"
            label="Resurface at most every (hours)" :min="0" :step="1"
            density="comfortable" max-width="none"
            :disabled="!local.discord_grouping_enabled" @change="onSave"
          />
          <div class="text-caption fc-muted mt-1">
            Together with the count above, this is what stops a post that gains
            an image a day from living permanently at the top of the feed.
          </div>
        </v-col>
      </v-row>
    </div>
    <div v-else><v-skeleton-loader type="paragraph" /></div>
  </MaintenanceTile>
</template>

<script setup>
// Every value here is operator-tunable because the quality bar is a
// judgement no test can settle: grouping too greedy merges distinct pieces,
// too shy leaves a drop scattered. The two failure modes are not symmetric —
// scattered is visible and fixable, a wrong merge is a post asserting that
// unrelated art belongs together — so the shipped default sits on the tight
// side and this card is how it gets loosened.
import { reactive, watch } from 'vue'

import { useSettingSave } from '../../composables/useSettingSave.js'
import { useMLStore } from '../../stores/ml.js'
import MaintenanceTile from '../common/MaintenanceTile.vue'
import SettingNumberField from '../common/SettingNumberField.vue'

const store = useMLStore()
const { save } = useSettingSave(store.patchSettings)
const local = reactive({})
watch(() => store.settings, (s) => { if (s) Object.assign(local, s) }, { immediate: true })

function onSave() {
  save({
    discord_grouping_enabled: Boolean(local.discord_grouping_enabled),
    discord_group_max_distance: Number(local.discord_group_max_distance),
    discord_group_window_minutes: Number(local.discord_group_window_minutes),
    discord_group_close_after_hours: Number(local.discord_group_close_after_hours),
    discord_group_resurface_min_images: Number(local.discord_group_resurface_min_images),
    discord_group_resurface_cooldown_hours:
      Number(local.discord_group_resurface_cooldown_hours),
  })
}
</script>
