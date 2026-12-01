import createClient from 'openapi-fetch'

import type { components, paths } from './schema'

import { refreshSession } from './auth'
import { TelegramLoginError, telegramToken } from './telegram-session'
import { platform } from '@/platform'

let onUnauthorized: () => void = () => undefined

export const api = createClient<paths>({
  baseUrl: '',
  credentials: 'same-origin',
  async fetch(request) {
    if (platform.kind === 'telegram') {
      try {
        const token = await telegramToken()
        const send = (access: string) => {
          const headers = new Headers(request.headers)
          headers.set('X-Mockint-Token', access)
          return fetch(new Request(request.clone(), { headers, credentials: 'omit' }))
        }
        const response = await send(token)
        if (response.status !== 401) return response
        const retried = await send(await telegramToken(token))
        if (retried.status === 401) onUnauthorized()
        return retried
      } catch (error) {
        if (error instanceof TelegramLoginError) onUnauthorized()
        throw error
      }
    }
    const response = await fetch(request.clone())
    if (response.status !== 401) return response

    const refresh = await refreshSession()
    if (!refresh.ok) {
      if (refresh.status === 401) onUnauthorized()
      return response
    }
    const retried = await fetch(request)
    if (retried.status === 401) onUnauthorized()
    return retried
  },
})

export function setupApiClient(handler: () => void): void {
  onUnauthorized = handler
}

export type Schemas = components['schemas']
export type SessionEvent = NonNullable<
  paths['/api/sessions/{session_id}/events']['get']['responses'][200]['content']['application/json']
>[number]
export type Report = Schemas['Report']
export type SessionConfig = Schemas['SessionConfig']
export type SessionSummary = Schemas['SessionSummary']
export type ReportSummary = Schemas['ReportSummary']
export type CVUploaded = Schemas['CVUploaded']
export type CVProfile = Schemas['CVProfile']
