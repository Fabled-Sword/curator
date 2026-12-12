<template>
  <!-- Settings → Library: how art gets in, and keeping what is already there
       tidy and whole. Every tool previews before it acts; destructive ones
       need a typed confirmation. -->
  <div>
    <SettingsSection title="Import" hint="Where new art arrives, and what is let in.">
      <ImportFolderCard />
      <ImportFiltersForm />
    </SettingsSection>

    <SettingsSection title="Repair" hint="Missing files, thumbnails, archives and database upkeep." grid>
      <MissingFileRepairCard />
      <ThumbnailBackfillCard />
      <DbMaintenanceCard />
      <ArchiveReextractCard />
    </SettingsSection>

    <SettingsSection title="Import-filter audits" hint="Find pictures the current import filters would now keep out." grid>
      <MinDimensionCard />
      <TransparencyAuditCard />
      <SingleColorAuditCard />
    </SettingsSection>

    <SettingsSection title="Duplicates & leftovers" hint="Smaller copies, duplicate videos, stray post records, orphaned attachments and unimported downloads." grid>
      <PostMaintenanceCard />
      <SmallerCopiesCard />
      <VideoDedupCard />
      <AttachmentReclaimCard />
      <LibraryImportCard />
    </SettingsSection>

    <SettingsSection title="Tags" hint="Remove unused tags and standardize the rest." grid>
      <TagMaintenanceCard />
    </SettingsSection>

    <SettingsSection title="Danger zone" hint="Whole-library resets. Each needs a fresh preview and a typed code." grid danger>
      <DangerZoneCard />
    </SettingsSection>
  </div>
</template>

<script setup>
import { useQueuePolling } from '../../composables/useQueuePolling.js'
import MinDimensionCard from '../cleanup/MinDimensionCard.vue'
import SingleColorAuditCard from '../cleanup/SingleColorAuditCard.vue'
import SmallerCopiesCard from '../cleanup/SmallerCopiesCard.vue'
import TransparencyAuditCard from '../cleanup/TransparencyAuditCard.vue'
import ArchiveReextractCard from './ArchiveReextractCard.vue'
import AttachmentReclaimCard from './AttachmentReclaimCard.vue'
import DangerZoneCard from './DangerZoneCard.vue'
import DbMaintenanceCard from './DbMaintenanceCard.vue'
import ImportFiltersForm from './ImportFiltersForm.vue'
import ImportFolderCard from './ImportFolderCard.vue'
import LibraryImportCard from './LibraryImportCard.vue'
import MissingFileRepairCard from './MissingFileRepairCard.vue'
import PostMaintenanceCard from './PostMaintenanceCard.vue'
import SettingsSection from './SettingsSection.vue'
import TagMaintenanceCard from './TagMaintenanceCard.vue'
import ThumbnailBackfillCard from './ThumbnailBackfillCard.vue'
import VideoDedupCard from './VideoDedupCard.vue'

useQueuePolling()
</script>
