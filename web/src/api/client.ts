import createClient from 'openapi-fetch'

import type { components, paths } from './schema'

import { refreshSession } from './auth'

let onUnauthorized: () => void = () => undefined

export const api = createClient<paths>({
  baseUrl: '',
  credentials: 'same-origin',
  async fetch(request) {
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
