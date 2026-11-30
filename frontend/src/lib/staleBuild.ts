// A page open since before a deploy asks for a chunk of the old build, which the server no longer
// has (it answers 404). Vite reports that as `vite:preloadError`: reload once to get the new build.
// A chunk still missing right after a reload is a real failure and surfaces as an error.
const KEY = 'banyan.staleBuildReloadAt'
const QUIET_MS = 60_000

function lastReload(): number {
  try {
    return Number(sessionStorage.getItem(KEY) ?? 0)
  } catch {
    return 0
  }
}

export function reloadOnStaleBuild(reload: () => void = () => { window.location.reload() }): () => void {
  const onMissing = (event: Event) => {
    if (Date.now() - lastReload() < QUIET_MS) return
    try {
      sessionStorage.setItem(KEY, String(Date.now()))
    } catch {
      return // without the marker a reload could loop: let the error show
    }
    event.preventDefault()
    reload()
  }
  window.addEventListener('vite:preloadError', onMissing)
  return () => { window.removeEventListener('vite:preloadError', onMissing) }
}
