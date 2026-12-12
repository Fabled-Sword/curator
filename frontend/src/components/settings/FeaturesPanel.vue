<template>
  <!-- Settings → Features: how Curator behaves. Each tile switches a feature
       on or off and tunes it. -->
  <div>
    <SettingsSection title="Search" hint="Search by description, and its model.">
      <SearchByDescriptionCard />
    </SettingsSection>

    <SettingsSection title="Tagging" hint="Suggestions, trained heads, sidecar tags and tag aliases.">
      <CropProposersCard />
      <HeadsCard />
      <SidecarTagsCard />
      <AliasTable />
    </SettingsSection>

    <SettingsSection title="Posts" hint="Translation, preferred languages and Discord grouping.">
      <TranslationCard />
      <PreferredLanguagesCard />
      <DiscordGroupingCard />
    </SettingsSection>

    <SettingsSection title="Series" hint="What readers see of pages they haven't been given yet.">
      <SeriesSettingsCard />
    </SettingsSection>

    <SettingsSection title="Sharing" hint="How big a Save for sharing copy may be.">
      <SharingCard />
    </SettingsSection>
  </div>
</template>

<script setup>
import AliasTable from './AliasTable.vue'
import CropProposersCard from './CropProposersCard.vue'
import DiscordGroupingCard from './DiscordGroupingCard.vue'
import HeadsCard from './HeadsCard.vue'
import PreferredLanguagesCard from './PreferredLanguagesCard.vue'
import SearchByDescriptionCard from './SearchByDescriptionCard.vue'
import SeriesSettingsCard from './SeriesSettingsCard.vue'
import SettingsSection from './SettingsSection.vue'
import SharingCard from './SharingCard.vue'
import SidecarTagsCard from './SidecarTagsCard.vue'
import TranslationCard from './TranslationCard.vue'
</script>
