import { ref } from 'vue'

// Canonical sync preview→commit flow for a maintenance tile: the operator
// previews (dry-run) → sees the projection → commits (apply), where the apply
// returns its result inline (no long Celery task). Owns the shared lifecycle —
// the two loading flags, the preview payload, and the apply result — so each
// tile stops hand-rolling its own `preview`/`loading`/`committing` refs +
// onPreview/onCommit handlers (this was duplicated across 6 maintenance flows).
//
// The tile supplies the `preview`/`commit` thunks (which call the right store
// action with dryRun true/false) and, optionally, `emptyPreview`: the shape to
// collapse the preview to after a successful apply — the apply uses the SAME
// backend predicate as the preview, so afterward there's nothing left. Pass a
// function to derive it from the apply result; omit it entirely for a commit
// that dispatches a background task and should leave the preview in place.
//
// Errors surface via the store's own lastError (shown in the tile's alert), so
// they're intentionally NOT captured here. For an apply that runs as a LONG
// Celery task the operator can navigate away from, use useMaintenanceTask.
export function usePreviewCommit ({ preview, commit, emptyPreview = null }) {
  const previewData = ref(null)
  const previewing = ref(false)
  const committing = ref(false)
  const result = ref(null)

  async function runPreview () {
    previewing.value = true
    result.value = null  // clear any prior apply badge when re-previewing
    try {
      previewData.value = await preview()
    } finally {
      previewing.value = false
    }
  }

  async function runCommit () {
    committing.value = true
    try {
      result.value = await commit()
      if (emptyPreview !== null) {
        previewData.value = typeof emptyPreview === 'function'
          ? emptyPreview(result.value)
          : emptyPreview
      }
    } finally {
      committing.value = false
    }
  }

  return { previewData, previewing, committing, result, runPreview, runCommit }
}
