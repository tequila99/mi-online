type AuthAction = 'session' | 'register' | 'confirm' | 'login' | 'refresh' | 'logout' | 'forgot-password' | 'reset-password'

let refreshInFlight: Promise<Response> | undefined

export function authRequest(action: AuthAction, body?: object): Promise<Response> {
  return fetch(`/api/auth/${action}`, {
    method: action === 'session' ? 'GET' : 'POST',
    credentials: 'same-origin',
    ...(body && { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }),
  })
}

/** The server refuses emails outside AUTH_ALLOWED_EMAILS with this 403 detail. */
export async function isEmailNotAllowed(response: Response): Promise<boolean> {
  if (response.status !== 403) return false
  const body: unknown = await response.json().catch(() => null)
  return typeof body === 'object' && body !== null
    && (body as { detail?: unknown }).detail === 'Email is not on the access list'
}

async function withSessionLock(action: () => Promise<Response>): Promise<Response> {
  return navigator.locks?.request('mockint-auth-session', action) ?? action()
}

export function refreshSession(): Promise<Response> {
  refreshInFlight ??= withSessionLock(async () => {
    // A previous request or another tab may already have rotated the cookies.
    const session = await authRequest('session')
    return session.status === 401 ? authRequest('refresh') : session
  }).finally(() => {
    refreshInFlight = undefined
  })
  return refreshInFlight
}

export function revokeSession(): Promise<Response> {
  return withSessionLock(() => authRequest('logout'))
}
