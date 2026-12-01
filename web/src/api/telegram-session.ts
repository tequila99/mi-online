import { platform } from '@/platform'

let token: string | null = null
let expiresAt = 0
let inFlight: Promise<void> | undefined
export let telegramFailure: 'denied' | 'restart' | 'unavailable' | 'rateLimit' = 'restart'

export class TelegramLoginError extends Error {}

async function exchange(): Promise<void> {
  const initData = platform.initData()
  if (!initData) throw new TelegramLoginError('Missing launch data')
  const request = async () => {
    try {
      return await fetch('/api/auth/telegram', {
        method: 'POST', credentials: 'omit',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ init_data: initData }),
      })
    } catch (error) {
      // A network failure is not a rejected launch: keep the error type so requests are not logged out.
      telegramFailure = 'unavailable'
      throw error
    }
  }
  let response = await request()
  if (response.status === 429) {
    const retry = response.headers.get('Retry-After')
    const seconds = retry ? Number(retry) : NaN
    if (Number.isFinite(seconds) && seconds >= 0 && seconds <= 60) {
      await new Promise((resolve) => setTimeout(resolve, seconds * 1000))
      response = await request()
    }
  }
  if (!response.ok) {
    token = null
    telegramFailure = response.status === 403 ? 'denied' : response.status === 401 ? 'restart'
      : response.status === 429 ? 'rateLimit' : 'unavailable'
    throw new TelegramLoginError('Telegram authentication failed')
  }
  const body: unknown = await response.json().catch(() => null)
  if (typeof body !== 'object' || body === null
    || typeof (body as { access_token?: unknown }).access_token !== 'string'
    || typeof (body as { expires_in?: unknown }).expires_in !== 'number') {
    token = null
    telegramFailure = 'unavailable'
    throw new TelegramLoginError('Invalid authentication response')
  }
  const result = body as { access_token: string; expires_in: number }
  token = result.access_token
  expiresAt = Date.now() + result.expires_in * 1000
}

export async function telegramToken(rejectedToken?: string): Promise<string> {
  if (token && token !== rejectedToken && Date.now() < expiresAt - 60000) return token
  inFlight ??= exchange().finally(() => { inFlight = undefined })
  await inFlight
  if (!token) throw new TelegramLoginError('Missing access token')
  return token
}
