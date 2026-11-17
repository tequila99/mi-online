import { describe, expect, expectTypeOf, it } from 'vitest'

import type { SessionEvent } from './client'

/**
 * Guards that the generated union narrows on `type` (ADR-001 R5/R6).
 * The type-level assertions are enforced by `vue-tsc` (make check), not at runtime.
 */
expectTypeOf<SessionEvent>().not.toBeAny()
expectTypeOf<SessionEvent['type']>().toEqualTypeOf<
  | 'session_started'
  | 'stage_changed'
  | 'user_turn'
  | 'agent_turn'
  | 'user_request'
  | 'metrics'
  | 'error'
  | 'connection'
  | 'session_ended'
>()
expectTypeOf<Extract<SessionEvent, { type: 'user_turn' }>['payload']['text']>().toBeString()

function describeEvent(event: SessionEvent): string {
  switch (event.type) {
    case 'user_turn':
    case 'agent_turn':
      return `${event.type}: ${event.payload.text}`
    case 'session_ended':
      // @ts-expect-error session_ended has no text: narrowing must reject it
      return `ended: ${event.payload.reason} ${event.payload.text}`
    case 'session_started':
    case 'stage_changed':
    case 'user_request':
    case 'metrics':
    case 'error':
    case 'connection':
      return event.type
    default: {
      const exhaustive: never = event
      return exhaustive
    }
  }
}

describe('generated API contract', () => {
  it('narrows SessionEvent by its type discriminator', () => {
    const envelope = {
      id: '1',
      session_id: '2',
      seq: 0,
      ts: '2026-11-16T10:00:00Z',
      offset_ms: 0,
      schema_version: 1,
    }
    const ended = { ...envelope, type: 'session_ended', payload: { reason: 'timer' } } as const
    const turn = {
      ...envelope,
      type: 'agent_turn',
      payload: { text: 'Hi', interrupted: false },
    } as const satisfies SessionEvent
    expect(describeEvent(ended)).toBe('ended: timer undefined')
    expect(describeEvent(turn)).toBe('agent_turn: Hi')
  })
})
