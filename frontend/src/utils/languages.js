// Language codes ('ja', 'zh-TW') as names in the browser's own language
// ('Japanese', 'Chinese (Taiwan)'). The code itself where the browser has no
// name for it, or no Intl.DisplayNames at all.
let names = null
try { names = new Intl.DisplayNames(undefined, { type: 'language' }) } catch { /* codes only */ }

export function languageName (code) {
  try { return names?.of(code) || code } catch { return code }
}
