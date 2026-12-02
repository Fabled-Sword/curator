// The Settings tabs, in the order the strip shows them, each named for what
// someone opens Settings to do.
export const SETTINGS_TABS = [
  { value: 'status', title: 'Status' },
  { value: 'library', title: 'Library' },
  { value: 'features', title: 'Features' },
  { value: 'models', title: 'GPU & models' },
  { value: 'backups', title: 'Backups' },
  { value: 'people', title: 'People' },
]

// Tabs Settings used to have, and the tab that now holds what they held.
// Links and bookmarks to an old tab land on its new one instead of the first
// tab. Maintenance was split four ways; most of what people opened it for
// (search, tagging, translation) is under Features.
export const MOVED_SETTINGS_TABS = {
  overview: 'status',
  system: 'status',
  activity: 'status',
  import: 'library',
  cleanup: 'library',
  maintenance: 'features',
}

// The route location for a /settings visit whose ?tab= names a moved tab, or
// undefined when it doesn't (so a router guard lets the visit through).
export function movedSettingsTab (to) {
  const moved = MOVED_SETTINGS_TABS[to.query.tab]
  if (!moved) return undefined
  return { ...to, query: { ...to.query, tab: moved } }
}
