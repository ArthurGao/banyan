// The one place requests are made. Same origin by default (the API serves the build, design §11; the
// dev server proxies /v1 and /health); VITE_BANYAN_API_ORIGIN points a build hosted elsewhere (Vercel)
// at the API, which then allows that origin (BANYAN_CORS_ORIGINS). Errors are RFC 7807 problems (design §9).

/** Read per call, so tests can stub it. */
function url(path: string): string {
  const origin = (import.meta.env.VITE_BANYAN_API_ORIGIN as string | undefined)?.replace(/\/+$/, '') ?? ''
  return origin + path
}

const TOKEN_KEY = 'banyan.token'
export const TOKEN_CLEARED = 'banyan:token-cleared'

export function getToken(): string | null {
  try {
    return localStorage.getItem(TOKEN_KEY)
  } catch {
    return null
  }
}

export function setToken(token: string | null): void {
  try {
    if (token) localStorage.setItem(TOKEN_KEY, token)
    else localStorage.removeItem(TOKEN_KEY)
  } catch {
    // blocked storage: the token lasts for this page only
  }
  if (!token) window.dispatchEvent(new Event(TOKEN_CLEARED))
}

/** `banyan start` opens the app at `#token=…` (client edition, design §14): sign in with it and take
 * it out of the address bar at once, so it is not left in the page's URL. */
export function adoptLinkToken(): void {
  const token = /^#token=([^&]+)$/.exec(window.location.hash)?.[1]
  if (!token) return
  setToken(decodeURIComponent(token))
  window.history.replaceState(window.history.state, '', window.location.pathname + window.location.search)
}

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly title: string,
    readonly detail: string | null,
  ) {
    super(detail ?? title)
    this.name = 'ApiError'
  }

  /** The problem's code (design §9): Banyan puts it in `title`. */
  get code(): string {
    return this.title
  }
}

async function problem(response: Response): Promise<ApiError> {
  let title = response.statusText || `HTTP ${response.status}`
  let detail: string | null = null
  try {
    const body = (await response.json()) as { title?: unknown; detail?: unknown }
    if (typeof body.title === 'string') title = body.title
    if (typeof body.detail === 'string') detail = body.detail
    else if (Array.isArray(body.detail)) detail = JSON.stringify(body.detail)
  } catch {
    // not JSON: keep the status text
  }
  // 401/403 are never retried: the token is wrong, so it is dropped and asked for again.
  if (response.status === 401) setToken(null)
  return new ApiError(response.status, title, detail)
}

function headers(json: boolean, accept = 'application/json'): Headers {
  const h = new Headers({ Accept: accept })
  if (json) h.set('Content-Type', 'application/json')
  const token = getToken()
  if (token) h.set('Authorization', `Bearer ${token}`)
  return h
}

/** `keepalive`: the request is finished even if the page goes away right after sending it. */
export async function request<T>(method: string, path: string, body?: unknown, { keepalive = false } = {}): Promise<T> {
  const init: RequestInit = { method, headers: headers(body !== undefined), keepalive }
  if (body !== undefined) init.body = JSON.stringify(body)
  const response = await fetch(url(path), init)
  if (!response.ok) throw await problem(response)
  if (response.status === 204) return undefined as T
  return (await response.json()) as T
}

/** Send a file: a multipart form (the browser sets its type and boundary), or the file itself as
 * the body with `contentType` (a chat export, design §15), streamed so a large zip is never read
 * into the page. */
export async function requestUpload<T>(method: string, path: string, body: FormData | Blob, contentType?: string): Promise<T> {
  const h = headers(false)
  if (contentType) h.set('Content-Type', contentType)
  const response = await fetch(url(path), { method, headers: h, body })
  if (!response.ok) throw await problem(response)
  return (await response.json()) as T
}

/** Fetch a text body (the export HTML). */
export async function requestText(path: string): Promise<string> {
  const response = await fetch(url(path), { headers: headers(false, 'text/html') })
  if (!response.ok) throw await problem(response)
  return response.text()
}

export async function openStream(path: string, body: unknown, signal: AbortSignal): Promise<Response> {
  const init: RequestInit = { method: 'POST', headers: headers(body !== undefined, 'text/event-stream'), signal }
  if (body !== undefined) init.body = JSON.stringify(body)
  const response = await fetch(url(path), init)
  if (!response.ok) throw await problem(response)
  return response
}
