<template>
  <!-- Settings → GPU & models: the embedding model, the desktop GPU agent that
       does the heavy lifting, its failure triage, and the CPU fallback. -->
  <div>
    <SettingsSection title="Embeddings" hint="Which model embeds pictures and videos.">
      <VideoEmbeddingCard />
    </SettingsSection>
    <SettingsSection title="GPU agent" hint="The desktop agent, its failures, and catching up on unprocessed pictures.">
      <GpuAgentCard />
      <TextReadingCard />
      <GpuTriageCard />
      <MLBackfillCard />
    </SettingsSection>
  </div>
</template>

<script setup>
import { useQueuePolling } from '../../composables/useQueuePolling.js'
import GpuAgentCard from './GpuAgentCard.vue'
import GpuTriageCard from './GpuTriageCard.vue'
import MLBackfillCard from './MLBackfillCard.vue'
import SettingsSection from './SettingsSection.vue'
import TextReadingCard from './TextReadingCard.vue'
import VideoEmbeddingCard from './VideoEmbeddingCard.vue'

useQueuePolling()
</script>
