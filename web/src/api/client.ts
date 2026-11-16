import createClient from 'openapi-fetch'

import type { components, paths } from './schema'

/** Typed API client. Same-origin: Vite proxies /api in dev. */
export const api = createClient<paths>({ baseUrl: '' })

export type Schemas = components['schemas']
export type SessionEvent = NonNullable<
  paths['/api/sessions/{session_id}/events']['get']['responses'][200]['content']['application/json']
>[number]
export type Report = Schemas['Report']
export type SessionConfig = Schemas['SessionConfig']
