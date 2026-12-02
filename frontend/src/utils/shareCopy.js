// Share copies ("Save for sharing"): a picture with a readable name, under the
// share size cap, metadata removed. The server renders and names them
// (backend/app/services/share_copy.py); these build the URLs and save them.

// The most pictures one share zip holds (MAX_ZIP_IMAGES on the server).
export const MAX_SHARE_ZIP = 100

export function shareCopyUrl (imageId) {
  return `/api/gallery/image/${imageId}/share`
}

export function shareZipUrl (imageIds) {
  return `/api/gallery/share.zip?ids=${imageIds.join(',')}`
}

// Save a same-origin URL as a file without leaving the page. An empty
// `download` attribute keeps the name the server gives in Content-Disposition.
export function saveUrl (url) {
  const a = document.createElement('a')
  a.href = url
  a.setAttribute('download', '')
  document.body.appendChild(a)
  a.click()
  a.remove()
}
