// Releases: who an artist or a collection is shown to, and from when
// (backend models/item_release.py). Shared by every Share or Release control
// and by the lines that summarise one.

import { formatLocalDate } from './date.js'

// A release's audience as words: the account or group's name, or everyone.
export function audienceName (r) {
  if (r.everyone || r.audience === 'everyone') return 'everyone signed in'
  return r.username || r.name || ''
}

function opensLater (iso) {
  return !!iso && new Date(iso).getTime() > Date.now()
}

// "Patrons from Dec 1, 2026 · everyone signed in from Dec 15, 2026", or the
// names alone for releases that are already open. Empty for none.
export function releaseLine (releases) {
  return (releases || []).map((r) => {
    const who = audienceName(r)
    return opensLater(r.available_from) ? `${who} from ${formatLocalDate(r.available_from)}` : who
  }).join(' · ')
}

// The value an <input type="date"> shows for a release: its local date when it
// opens later, or '' when it is open already ("now").
export function toDateInput (iso) {
  if (!opensLater(iso)) return ''
  const d = new Date(iso)
  const pad = (n) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
}

// A date input's 'YYYY-MM-DD' as the ISO instant of that local midnight, or
// null for an empty one.
export function fromDateInput (value) {
  if (!value) return null
  const d = new Date(`${value}T00:00`)
  return Number.isNaN(d.getTime()) ? null : d.toISOString()
}

// Today as a date input's value, the earliest a release can be scheduled for.
export function todayInput () {
  const d = new Date()
  const pad = (n) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
}

// One row of a Share or Release list, from a server release or editor entry:
// {key, kind, id, name, date, iso}. `date` is the date input's value, and
// `iso` the instant it was saved with, kept so an untouched row keeps it.
export function rowFromServer (r) {
  let row
  if (r.everyone) row = { key: 'everyone', kind: 'everyone', id: null, name: 'Everyone signed in' }
  else if (r.group_id != null) row = { key: `g${r.group_id}`, kind: 'group', id: r.group_id, name: r.name }
  else row = { key: `a${r.user_id}`, kind: 'account', id: r.user_id, name: r.username }
  return { ...row, date: toDateInput(r.available_from), iso: r.available_from || null }
}

// The audience half of a row as the server takes it.
export function audienceBody (row) {
  if (row.kind === 'everyone') return { everyone: true }
  if (row.kind === 'group') return { group_id: row.id }
  if (row.kind === 'username') return { username: row.name }
  return { user_id: row.id }
}

// A release row as the server takes it. An emptied date means now; an
// untouched past date is sent as it was, so an open release keeps its date.
export function releaseBody (row) {
  const unchanged = row.iso && toDateInput(row.iso) === row.date
  return { ...audienceBody(row), available_from: unchanged ? row.iso : fromDateInput(row.date) }
}

// A collection's sharing in one line. For its owner: who it is released to
// and from when, and how many may change it ("Patrons from Dec 1, 2026 ·
// 2 can change it"), or '' while it is private. For anyone else: whose it is.
export function sharingLine (c) {
  if (c.access !== 'owner') {
    const whose = c.owner?.username ? `${c.owner.username}'s` : 'Shared with you'
    return c.access === 'edit' ? `${whose} · you can change it` : whose
  }
  const parts = []
  const released = releaseLine(c.shared?.releases)
  if (released) parts.push(`Shared with ${released}`)
  const n = c.shared?.editors || 0
  if (n) parts.push(`${n} ${n === 1 ? 'editor' : 'editors'}`)
  return parts.join(' · ')
}
