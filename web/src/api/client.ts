import createClient from 'openapi-fetch'

import type { components, paths } from './schema'

/** Typed API client. Same-origin: the dev server proxies /api (quasar.config.ts). */
export const api = createClient<paths>({ baseUrl: '' })

export interface ApiClientHooks {
  getKey: () => string
  onUnauthorized: () => void
}

let installed = false

/** Adds the owner's key to every request and reports a rejected key. Idempotent (HMR-safe). */
export function setupApiClient(hooks: ApiClientHooks): void {
  if (installed) {
    return
  }
  installed = true
  api.use({
    onRequest({ request }) {
      const key = hooks.getKey()
      if (key) {
        request.headers.set('X-API-Key', key)
      }
      return request
    },
    onResponse({ response }) {
      // 503 means "no key configured on the server": a different problem, not a bad key.
      if (response.status === 401) {
        hooks.onUnauthorized()
      }
      return response
    },
  })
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
