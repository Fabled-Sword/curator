// Thin fetch wrapper. Centralized so every call has consistent error handling
// and json parsing. Errors throw an ApiError with the response status + body.

export class ApiError extends Error {
  constructor(message, status, body) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.body = body
  }
}

const OPTIONS = new Set(['body', 'params', 'signal'])

async function request(method, url, opts = {}) {
  // Refuse an option this wrapper does not know. `api.post(url, { id: 1 })`
  // reads naturally and sends NO body — the payload lands in the options bag
  // and is dropped — so the server answers `invalid_body` and the caller
  // looks broken server-side. It shipped exactly that way in the Subscriptions
  // "Add subscription" button (2026-09-24). Failing here names the mistake.
  const unknown = Object.keys(opts).filter((k) => !OPTIONS.has(k))
  if (unknown.length) {
    throw new TypeError(
      `useApi ${method} ${url}: unknown option(s) ${unknown.join(', ')} — ` +
      'a request payload goes under `body`, a query under `params`'
    )
  }
  const { body, params, signal } = opts
  let fullUrl = url
  if (params) {
    const search = new URLSearchParams()
    for (const [k, v] of Object.entries(params)) {
      if (v === undefined || v === null) continue
      // Array values serialize as a REPEATED key (k=a&k=b) — e.g. the
      // gallery's tag_or OR-groups, read server-side via request.args.getlist.
      if (Array.isArray(v)) {
        for (const item of v) {
          if (item !== undefined && item !== null) search.append(k, String(item))
        }
      } else {
        search.set(k, String(v))
      }
    }
    const qs = search.toString()
    if (qs) fullUrl += (url.includes('?') ? '&' : '?') + qs
  }

  const headers = {}
  const init = { method, headers, signal }
  if (body !== undefined) {
    if (body instanceof FormData) {
      // Let the browser set Content-Type with the multipart boundary.
      // JSON-stringifying FormData produces "{}" and the backend sees
      // an empty multipart payload (this once broke
      // uploads from the UI for several releases).
      init.body = body
    } else {
      headers['Content-Type'] = 'application/json'
      init.body = JSON.stringify(body)
    }
  }

  const r = await fetch(fullUrl, init)
  const text = await r.text()
  let parsed
  try { parsed = text ? JSON.parse(text) : null } catch { parsed = text }

  if (!r.ok) {
    if (r.status === 401) signedOut(url)
    if (r.status === 403 && parsed?.error === 'not_allowed') notAllowed()
    const msg = (parsed && parsed.error) || `${r.status} ${r.statusText}`
    throw new ApiError(msg, r.status, parsed)
  }
  return parsed
}

// A 401 from anything but the sign-in routes means the session has ended
// (signed out elsewhere, expired, or the account was disabled): go to the
// sign-in page, and come back here afterwards. A full page load rather than a
// router push, so no store keeps the previous account's data.
let leaving = false
function signedOut (url) {
  if (leaving || typeof window === 'undefined' || url.startsWith('/api/auth/')) return
  const { pathname, search } = window.location
  // A share link's page (/s/<token>) is for anyone, with no account to end.
  if (['/signin', '/setup', '/join'].includes(pathname) || pathname.startsWith('/s/')) return
  // A page refuses many requests at once (every thumbnail); leave only once.
  leaving = true
  window.location.assign(`/signin?next=${encodeURIComponent(pathname + search)}`)
}

// The server refused an action this account isn't allowed (the page offered
// it anyway, or the account changed since it loaded). Say so once, briefly,
// rather than leaving a control that seems to do nothing.
function notAllowed () {
  if (typeof window === 'undefined') return
  window.__fcToast?.({ text: "Your account can't do that.", type: 'info' })
}

export function useApi() {
  return {
    get:    (url, opts) => request('GET',    url, opts),
    post:   (url, opts) => request('POST',   url, opts),
    patch:  (url, opts) => request('PATCH',  url, opts),
    put:    (url, opts) => request('PUT',    url, opts),
    delete: (url, opts) => request('DELETE', url, opts)
  }
}
